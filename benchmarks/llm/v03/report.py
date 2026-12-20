"""Read-only analysis of completed runs. Redirect stdout to a NEW file if needed."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import random
from .scoring import summarize


def signature(row):
    value = row['final']
    if row['task'] == 'extract' and value:
        # Ignore model order and diagnostic indices, compare accepted facts only.
        value = sorted(json.dumps([i.get(k) for k in ('kind','title','date','time','owner','source_ids')])
                       for i in value['items'])
    return json.dumps(value,sort_keys=True)


def analyze(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r['key']].append(r)
    repeated = [g for g in groups.values() if len(g)>1]
    return dict(**summarize(rows),repeated=len(repeated),
                stable=sum(len(set(map(signature,g)))==1 for g in repeated),
                unwanted=sum(r['score'].get('unwanted',False) for r in rows),
                missed=sum(r['score'].get('missed',False) for r in rows),
                invalid=sum(r['score'].get('valid') is False for r in rows),
                ask_match=sum(r['score'].get('ask_ok',False) for r in rows),
                ambiguity=sum(r['task']=='ambiguity' for r in rows),
                legacy=sum(r['score'].get('legacy',{}).get('correct',False) for r in rows),
                legacy_n=sum('legacy' in r['score'] for r in rows),
                planned=sum(r['planned'] for r in rows),
                max_swap_growth=max(r['swap_growth'] for r in rows))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folders',type=Path,nargs='+')
    parser.add_argument('--review',choices=['blind','key'])
    args = parser.parse_args()
    review = []
    for folder in sorted(args.folders):
        if not (folder/'summary.json').is_file():
            raise ValueError('Incomplete run')
        rows = [r for r in map(json.loads,(folder/'rows.jsonl').read_text().splitlines()) if r['rep']]
        for row in rows:
            if row['task']=='chat':
                review.append((folder.name,row))
        for arm in ('C1','C2'):
            group = [r for r in rows if r['arm']==arm]
            if not args.review:
                for split,selected in [('all',group),('known',[r for r in group if r['key'][0] not in 'dx']),
                                       ('dev',[r for r in group if r['key'].startswith('d')]),
                                       ('holdout',[r for r in group if r['key'].startswith('x')])]:
                    if selected:
                        print(json.dumps(dict(run=folder.name, arm=arm, split=split, **analyze(selected))))
    if args.review:
        random.Random(42).shuffle(review)
        for i,(run,row) in enumerate(review,1):
            data = dict(run=run,case=row['id']) if args.review=='key' else dict(
                conversation=row['sources'],rubric=row['score']['rubric'],response=row['final'])
            print(json.dumps(dict(number=i,**data),ensure_ascii=False))


if __name__=='__main__':
    main()
