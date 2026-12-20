"""Summarize a completed pilot without inference or writes to the originals."""
import argparse
from collections import Counter
import json
from pathlib import Path


def summarize(folder):
    if not (folder/'complete.json').is_file():
        raise ValueError('incomplete pilot')
    counts = {}
    reviews = []
    for line in (folder/'rows.jsonl').read_text().splitlines():
        row = json.loads(line)
        model = row['model']
        c = counts.setdefault(model, Counter())
        if response := row['response']:
            c['calls'] += 1
            c['seconds'] += response['inference']
            c['invalid'] += row['raw'] is None
        if 'variant' in row:
            arm = row['variant']
            c[arm+'_miss'] += row['expected']=='reply' and row['final']!='reply'
            c[arm+'_unwanted'] += row['expected']=='skip' and row['final'] in ('reply','ask')
            c[arm+'_questions'] += bool(row['question'])
        else:
            reviews.append(dict(model=model,case=row['case'],raw=row['raw']))
            for arm in ('old','new'):
                for field in ('tp','fp','fn','asked'):
                    c[arm+'_'+field] += row[arm]['score'][field]
    low, peak, growth = float('inf'), 0, 0
    starts = {r['model']:r['initial']['swap'] for r in map(json.loads,(folder/'starts.jsonl').read_text().splitlines())}
    tags = json.loads((folder/'manifest.json').read_text())['models']
    keys = {tag['name']:key for key,tag in tags.items()}
    for line in (folder/'resources.jsonl').read_text().splitlines():
        record = json.loads(line)
        for row in record['samples']:
            low = min(low,row['available'])
            peak = max(peak,row['temp'])
            growth = max(growth,row['swap']-starts[keys[record['model']]])
    return dict(counts=counts, min_available_mib=low, max_celsius=peak,
                max_swap_growth_mib=growth, review=reviews)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    print(json.dumps(summarize(parser.parse_args().folder), ensure_ascii=False, indent=2))
