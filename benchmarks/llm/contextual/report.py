"""Offline scores and timings for a completed contextual pilot."""
import argparse
import json
from pathlib import Path
from collections import Counter, defaultdict
from statistics import median


def lines(path):
    return list(map(json.loads,path.read_text().splitlines()))


def summarize(folder):
    if not (folder/'complete.json').exists():
        raise ValueError('incomplete run')
    manifest = json.loads((folder/'manifest.json').read_text())
    folders = ([Path(manifest['partial'])] if manifest.get('partial') else []) + [folder]
    rows = [r for f in folders for r in lines(f/'rows.jsonl')]
    counts = defaultdict(Counter)
    times = defaultdict(list)
    for row in rows:
        label = row.get('variant','body')
        key = row['model'] + '/' + label
        if r := row['response']:
            times[key].append(r['inference'])
        if row['task']=='gate':
            c = counts[key]
            c['miss'] += row['expected']=='reply' and row['final']!='reply'
            c['unwanted'] += row['expected']=='skip' and row['final'] in ('reply','ask')
            c['question'] += bool(row['question'])
            c['invalid'] += row['response'] is not None and row['raw'] is None
    samples = []
    growth = []
    missing_time = None
    for f in folders:
        starts = {r['model']:r['initial']['swap'] for r in lines(f/'starts.jsonl')}
        tags = json.loads((f/'manifest.json').read_text())['models']
        resources = lines(f/'resources.jsonl')
        for r in resources:
            key = next(k for k,t in tags.items() if t['name']==r['model'])
            samples.extend(r['samples'])
            growth.extend(x['swap']-starts[key] for x in r['samples'])
        if f != folder:
            lost = resources[-1]['samples']
            missing_time = lost[-1]['t']-lost[0]['t']
    return dict(counts=counts,time_seconds={k:dict(n=len(v),median=median(v),total=sum(v))
                for k,v in times.items()}, missing_body_guard_seconds=missing_time,
                available_min=min(x['available'] for x in samples),
                temp_max=max(x['temp'] for x in samples),swap_growth=max(growth))



if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    print(json.dumps(summarize(parser.parse_args().folder),ensure_ascii=False,indent=2))
