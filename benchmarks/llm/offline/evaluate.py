"""Read-only paired replay. Run from benchmarks/llm with python -B -m offline.evaluate."""
import hashlib
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from v03 import policy as old
from .policy import extract, participation

RUNS = ('20261219-235542-601199-lfm', '20261219-235755-467454-jp',
        '20261219-235959-613424-gemma')
FIELDS = ('title', 'kind', 'date', 'time', 'owner', 'source_ids')


def read(path):
    return json.loads(Path(path).read_bytes())


def compare_items(result, gold, labels):
    # Align to independent gold concepts before checking slots; duplicates cost FP.
    if any(len(row) != len(FIELDS) for row in gold):
        raise ValueError('incomplete gold fields')
    remaining = list(gold)
    hits = 0
    wrong = []
    for item in result['items']:
        row = [item.get(k) for k in FIELDS]
        row[0] = labels.get(row[0], row[0])
        if row in remaining:
            hits += 1
            remaining.remove(row)
        else:
            wrong.append(row)
    return dict(tp=hits, fp=len(wrong), fn=len(remaining), wrong=wrong,
                missing=remaining, pending=len(result['pending']), rejected=len(result['rejected']),
                asked=bool(result['question']))


def saved():
    cases = {row[0]:row for row in read('cases.json') + read('v03/dev.json')}
    records, timings = [], []
    for run in RUNS:
        path = Path('results/v03') / run
        manifest = read(path/'manifest.json')
        if manifest['args']['full'] or 'v03/holdout.json' in manifest['hashes']:
            raise ValueError('smoke runs only')
        for name, digest in manifest['hashes'].items():
            if hashlib.sha256(Path(name).read_bytes()).hexdigest() != digest:
                raise ValueError(f'changed baseline: {name}')
        for line in (path/'rows.jsonl').read_bytes().splitlines():
            row = json.loads(line)
            if not row['rep']:
                continue
            key, task, text, expected, *options = cases[row['key']]
            meta = options[0] if options else {}
            router = old.routing(text, meta, row['arm']=='C2') if task=='gate' else None
            original, _ = old.finish(task, text, row['raw'], router, row['arm']=='C2')
            if original != row['final']:
                raise ValueError(f'baseline mismatch: {run} {key}')
            rec = dict(run=run, key=key, arm=row['arm'])
            if task == 'extract':
                items = row['raw']['items']
                gold = [[title,kind,*rest] for kind,title,*rest in expected]
                # Evaluation-only annotations of observed paraphrases in d4/d5.
                labels = {'封筒購入':'封筒を買う','切手購入':'切手を買う','明日の健診':'健診'}
                for name, func in [('before',old.extract), ('after',extract)]:
                    result = func(text, items)
                    rec[name] = compare_items(result, gold, labels)
                    rec[name]['exact_title_tp'] = compare_items(result,gold,{})['tp']
                    rec[name]['absent_from_raw'] = sum(not any(labels.get(i['title'],i['title']) == g[0]
                                                             for i in items) for g in gold)
                timings.append((text, items))
            if task == 'gate':
                decision = (row['raw'] or {}).get('decision')
                route = old.routing(text, meta, True)
                rec.update(expected=expected, before=route['decision'] or decision,
                           after=participation(text, meta, old.WAIT, decision)[0], stage=route['reason'])
            records.append(rec)
    # Paired per-call cost on the identical 12 inputs. No JSON I/O or scoring in timing.
    costs = {}
    for name, func in [('C2',old.extract),('offline',extract)]:
        batches = []
        for _ in range(21):
            start = perf_counter_ns()
            for text, items in timings:
                func(text,items)
            batches.append((perf_counter_ns()-start)/len(timings)/1000)
        costs[name] = round(median(batches),2)
    return records,costs


def structured():
    data = read('offline/cases.json')
    rows = []
    for key,text,titles,gold,held in data['extract']:
        items = [dict(title=t,kind='event',date=None,time=None,owner=None) for t in titles]
        rec = dict(key=key, task='extract')
        for name, func in [('before',old.extract), ('after',extract)]:
            m = compare_items(func(text,items), gold, {})
            m['exact'] = not (m['fp'] or m['fn']) and m['pending']==held and not m['asked']
            rec[name] = m
        rows.append(rec)
    for case in data['gate']:
        key, turns = case['key'], case['turns']
        for n,(decision,target,idle) in enumerate(zip(case['raw'],case['gold'],case['idle'],strict=True),1):
            text = ' '.join(turns[:n])
            # Each arrival before the last is observed immediately; final checkpoint at 15s.
            # No future turn is passed to either policy. Observations are specified by fixture.
            meta = dict(name='Nagi')
            route = old.routing(text,meta,True)
            before = route['decision'] or ('wait' if idle<route['wait'] else decision)
            after, question = participation(text,meta,idle,decision)
            rows.append(dict(key=key, prefix=n, task='gate', expected=target, before=before,
                             after=after, question=question, stage=route['reason']))
    return rows


def main():
    records,costs = saved()
    print(json.dumps(dict(saved=records, extract_us=costs, structured=structured()),
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
