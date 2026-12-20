"""Recount the paired pilot from archived rows and raw responses, without inference."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import median


def lines(path):
    return [json.loads(s) for s in path.read_text().splitlines()]


def report(folder):
    complete = json.loads((folder/'complete.json').read_text())
    plan = json.loads((folder/'manifest.json').read_text())['plan']
    rows = lines(folder/'rows.jsonl')
    responses = lines(folder/'responses.jsonl')
    resources = lines(folder/'resources.jsonl')
    called = {r['uid'] for r in rows if r['route']['decision'] is None}
    if (len(rows)!=6*len(plan['cases']) or len({r['uid'] for r in rows})!=len(rows)
            or len(called)!=complete['calls'] or any(len(records)!=len(called)
            or {r['uid'] for r in records}!=called for records in (resources,responses))):
        raise ValueError('incomplete or duplicate trial')
    response = {r['uid']:r for r in responses}
    by_model = defaultdict(Counter)
    matrix = defaultdict(Counter)
    state_by_case = defaultdict(Counter)
    seconds = defaultdict(list)
    for row in rows:
        arm = row['arm']
        c = by_model[row['model']]
        if row['uid'] in called:
            seconds[(row['model'],arm)].append(response[row['uid']]['inference'])
            c[arm+'_invalid'] += row['raw'] is None
            if arm=='state':
                actual = (row['raw'] or {}).get('state','invalid')
                matrix[row['gold']][actual] += 1
                c['classification_correct'] += actual==row['gold']
                state_by_case[row['case']][actual] += 1
        c[arm+'_final_correct'] += row['final']==row['target']
        c[arm+'_miss'] += row['target']=='reply' and row['final']!='reply'
        c[arm+'_unwanted'] += row['target']=='skip' and row['final'] in ('reply','ask')
        if row['case'] in ('explicit','implicit'):
            c[arm+'_'+row['case']] += row['final']=='reply'
    starts = {r['model']:r['initial']['swap'] for r in lines(folder/'starts.jsonl')}
    samples = [(r['uid'].split(':')[0],s) for r in resources for s in r['samples']]
    return dict(by_model=by_model,matrix=matrix,state_by_case=state_by_case,
                seconds={f'{m}/{a}':dict(median=median(v),total=sum(v)) for (m,a),v in seconds.items()},
                min_ram=min(s['available'] for _,s in samples),peak_temp=max(s['temp'] for _,s in samples),
                swap_growth=max(s['swap']-starts[m] for m,s in samples))


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    print(json.dumps(report(parser.parse_args().folder),ensure_ascii=False,indent=2))
