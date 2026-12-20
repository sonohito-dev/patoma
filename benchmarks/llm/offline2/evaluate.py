"""Replay from benchmarks/llm. Only the three archived smoke runs are accepted."""
import hashlib
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from offline import evaluate as baseline
from offline.policy import extract as before
from .policy import extract as after, participation

PREVIOUS = Path('results/offline/20261220-002619-replay')
VERSIONS = {'previous': before, 'revised': after}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def comparison(text, items, gold, held=None):
    scores = {}
    for version, extract in VERSIONS.items():
        result = extract(text, items)
        score = baseline.compare_items(result, gold, {})
        score['exact'] = not (score['fp'] or score['fn'] or score['asked'])
        if held is not None:
            score['exact'] &= score['pending'] == held
        scores[version] = score
    return scores


def timing(samples):
    batches = {version: [] for version in VERSIONS}
    for iteration in range(32):
        order = list(VERSIONS.items())
        if iteration % 2:
            order.reverse()
        for version, extract in order:
            start = perf_counter_ns()
            for text, items in samples:
                extract(text, items)
            elapsed = perf_counter_ns() - start
            if iteration >= 2:
                batches[version].append(elapsed / (1000 * len(samples)))
    return {version: round(median(times), 2) for version, times in batches.items()}


def evaluate():
    for name, expected in baseline.read(PREVIOUS/'inputs.json').items():
        if digest(name) != expected:
            raise ValueError(f'previous input mismatch: {name}')
    recorded = baseline.read(PREVIOUS/'report.json')
    saved, _ = baseline.saved()
    structured = baseline.structured()
    if saved != recorded['saved'] or structured != recorded['structured']:
        raise ValueError('previous replay mismatch')

    data = baseline.read('offline/cases.json')
    controls = baseline.read('offline2/controls.json')
    rows, samples = [], {}
    for group, cases in [('development', data['extract']), ('controls', controls)]:
        samples[group] = []
        for key, text, titles, gold, held in cases:
            items = [dict(title=t, kind='event', date=None, time=None, owner=None) for t in titles]
            rows.append(dict(group=group, key=key, **comparison(text, items, gold, held)))
            samples[group].append((text, items))

    cases = {case[0]: case for case in baseline.read('v03/dev.json')}
    samples['saved'] = []
    for run in baseline.RUNS:
        path = Path('results/v03')/run/'rows.jsonl'
        for line in path.read_bytes().splitlines():
            row = json.loads(line)
            if row['task'] != 'extract' or not row['rep']:
                continue
            key, _, text, expected = cases[row['key']]
            gold = [[title, kind, *rest] for kind, title, *rest in expected]
            items = row['raw']['items']
            rows.append(dict(group=row['arm'], run=run, key=key, **comparison(text, items, gold)))
            samples['saved'].append((text, items))

    previous_saved = {(r['run'],r['key'],r['arm']):r for r in saved if 'expected' in r}
    gate_cases = {case[0]:case for case in baseline.read('cases.json')}
    gates = []
    for run in baseline.RUNS:
        for line in (Path('results/v03')/run/'rows.jsonl').read_bytes().splitlines():
            row = json.loads(line)
            if not row['rep'] or row['task'] != 'gate':
                continue
            key, _, text, expected, *options = gate_cases[row['key']]
            old = previous_saved[run,key,row['arm']]
            raw = (row['raw'] or {}).get('decision')
            decision, _ = participation(text, options[0] if options else {}, 15, raw)
            gates.append(dict(group=row['arm'], run=run, key=key, expected=expected,
                              previous=old['after'], revised=decision, stage=old['stage'], raw=raw))
    previous_gates = {(r['key'],r['prefix']):r for r in structured if r['task']=='gate'}
    for case in data['gate']:
        for n,(raw,idle,target) in enumerate(zip(case['raw'],case['idle'],case['gold'],strict=True),1):
            prefix = ' '.join(case['turns'][:n])
            decision, _ = participation(prefix,dict(name='Nagi'),idle,raw)
            old = previous_gates[case['key'],n]
            gates.append(dict(group='development', key=case['key'], prefix=n, expected=target,
                              previous=old['after'], revised=decision, raw=raw, stage=old['stage']))
    return dict(rows=rows, gates=gates, microseconds={k:timing(v) for k,v in samples.items()},
                inputs={str(p): digest(p) for p in sorted(Path('offline2').iterdir()) if p.is_file()},
                previous_report_sha256=digest(PREVIOUS/'report.json'))


if __name__ == '__main__':
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
