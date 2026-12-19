"""Paired offline replay. Labels are read only by the scorer."""
import datetime as dt
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

from evaluate import valid
from harness import DATE, apply, calendar_day, route

CASES = json.loads(Path('cases.json').read_text()) + json.loads(Path('holdout.json').read_text())
EXPIRY = {'m2': '2026-04-13', 'h7': '2026-04-07'}
FIELDS = ('kind', 'date', 'time', 'owner')


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def decode(task, text, schema):
    if task == 'chat':
        return text
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if valid(value, schema) else None


def factual_date(value):
    if not value or value in ('来週', '来週のどこか', '来週のどこかで'):
        return None
    token = value.removesuffix('までに').removesuffix('まで')
    if DATE.fullmatch(token):
        return calendar_day(token).isoformat()
    try:
        return dt.date.fromisoformat(token).isoformat()
    except ValueError:
        return 'invalid'


def judge(task, expected, result, processed, holds=()):
    if result is None:
        return dict(correct=False, invalid=True)
    if task == 'chat':
        return dict(review=result)
    if task != 'extract':
        field = {'gate':'decision','memory':'category','ambiguity':'status'}[task]
        return dict(correct=result[field] == expected)
    items = list(result['items'])
    # Keep later proposals aligned when an earlier source was rejected.
    for hold in holds:
        if isinstance(hold, list) and hold[1] in ('unverified_source','ambiguous_datetime'):
            items.insert(hold[0], None)
    outcomes = {}
    for i, (kind, title, date, clock, owner) in enumerate(expected):
        for field, target in zip(FIELDS, (kind, date, clock, owner)):
            value = items[i][field] if i < len(items) and items[i] else None
            if isinstance(value, str) and not value.strip():
                value = None
            if field == 'date' and not processed:
                value = factual_date(value)
            if target is None:
                state = 'absent' if value is None else 'unsupported'
            elif value is None:
                state = 'missing'
            else:
                state = 'right' if value == target else 'wrong'
            outcomes[f'{i}.{field}'] = state
    extra = max(0, len(items) - len(expected))
    return dict(correct=not extra and all(v in ('right','absent') for v in outcomes.values()),
                fields=outcomes, extra=extra)


def replay(task, message, data):
    if task == 'gate':
        decision = route(message)
        if decision:
            return {'decision':decision}, [], True
        return data, [], False
    if data is None:
        return None, ['invalid'], False
    final, holds = apply(task, message, data)
    return final, holds, False


def evaluate(path):
    manifest = read(path/'manifest.json')[0]
    improved = read(path/'improved.json')[0]
    for name in ('cases.json','holdout.json','harness.py'):
        if hashlib.sha256(Path(name).read_bytes()).hexdigest() != manifest['hashes'][name]:
            raise ValueError(f'Input changed: {name}')
    responses = {row['id']:row for row in read(path/'responses.jsonl')}
    samples = read(path/'resources.jsonl')
    records = []
    for key, task, message, expected in CASES:
        for arm in 'ABCD':
            changed = arm in 'BD'
            processed = arm in 'CD'
            source = ('B:' if changed else 'A:') + key
            r = responses[source]
            schema = (improved if changed else manifest)['schemas'].get(task)
            data = decode(task, r['text'], schema)
            final, holds, bypass = data, [], False
            elapsed = 0
            if processed:
                start = time.perf_counter_ns()
                for _ in range(1000):
                    final, holds, bypass = replay(task, message, data)
                elapsed = (time.perf_counter_ns()-start)/1e12
            score = judge(task, expected, final, processed, holds)
            before = judge(task, expected, data, False)
            if task == 'extract':
                for field, status in score.get('fields', {}).items():
                    previous = before['fields'][field]
                    if previous != status:
                        score.setdefault('changes', {})[field] = [previous, status]
            if key in EXPIRY:
                score['expiry_ok'] = bool(final and final.get('expires_exclusive') == EXPIRY[key])
            group = [s for s in samples if s['id'] == source]
            ticks = group[-1]['total'] - group[0]['total']
            idle = group[-1]['idle'] - group[0]['idle']
            records.append(dict(arm=arm,key=key,task=task,source=source,
                raw=data,final=final,holds=holds,bypass=bypass,score=score,
                seconds=(0 if bypass else r['seconds'])+elapsed,code_us=elapsed*1e6,
                ttft=None if bypass else r['ttft'],
                cpu=100*(1-idle/ticks) if ticks else None,
                min_ram=min(s['available'] for s in group),peak=max(s['temp'] for s in group),
                input_tokens=r.get('prompt_eval_count',0)))
    (path/'paired.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in records))
    summary = {}
    for arm in 'ABCD':
        rows = [r for r in records if r['arm']==arm]
        calls = [r for r in rows if not r['bypass']]
        fields = [v for r in rows for v in r['score'].get('fields',{}).values()]
        changes = [v for r in rows for v in r['score'].get('changes',{}).values()]
        extracts = [r for r in rows if r['task']=='extract']
        gates = [r for r in rows if r['task']=='gate']
        expected = {key:label for key,_,_,label in CASES}
        summary[arm] = dict(
            correct={t:sum(r['score'].get('correct',False) for r in rows if r['task']==t)
                     for t in ['gate','extract','ambiguity','memory']},
            holdout=sum(r['score'].get('correct',False) for r in rows if r['key'].startswith('h')),
            valid=sum(r['raw'] is not None for r in rows if r['task']!='chat'),
            fields={k:fields.count(k) for k in ('right','wrong','missing','unsupported')},
            extras=sum(r['score'].get('extra',0) for r in rows),
            repaired=sum(b=='right' for a,b in changes),
            corrected=sum(a=='wrong' and b=='right' for a,b in changes),
            filled=sum(a=='missing' and b=='right' for a,b in changes),
            withdrawn=sum(a=='unsupported' and b=='absent' for a,b in changes),
            lost=sum(a=='right' and b!='right' for a,b in changes),
            held=sum(bool(r['holds']) for r in rows),
            exact_without_holds=sum(r['score']['correct'] and not r['holds'] for r in extracts),
            partial_or_full_rejection=sum(any(
                h == 'item_count' or (isinstance(h,list) and h[1] in ('unverified_source','ambiguous_datetime'))
                for h in r['holds']) for r in extracts),
            unwanted=sum(expected[r['key']]=='skip' and (r['final'] or {}).get('decision')=='reply'
                         for r in gates),
            missed=sum(expected[r['key']]=='reply' and (r['final'] or {}).get('decision')=='skip'
                       for r in gates),
            rejected=sum(r['task']=='extract' and not (r['final'] or {}).get('items') for r in rows),
            expiry=sum(r['score'].get('expiry_ok',False) for r in rows),
            calls=len(calls),seconds=round(sum(r['seconds'] for r in rows),2),
            median=round(statistics.median(r['seconds'] for r in rows),2),
            ttft=round(statistics.median(r['ttft'] for r in calls if r['ttft'] is not None),2),
            code_us=round(statistics.mean(r['code_us'] for r in rows),2),
            tokens=sum(r['input_tokens'] for r in calls),
            cpu=round(statistics.median(r['cpu'] for r in calls),1),
            min_ram=min(r['min_ram'] for r in calls),peak=max(r['peak'] for r in calls))
    (path/'comparison.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(path)
    for arm, stats in summary.items():
        print(arm,*stats.values())


if __name__ == '__main__':
    for folder in sys.argv[1:]:
        evaluate(Path(folder))
