"""Labels are used only after the timed path has completed."""
from collections import Counter
from statistics import median
from compare import judge, factual_date, EXPIRY
from .policy import FIELDS, sources


def match(expected, items):
    # Exact title one-to-one alignment over the small gold sets; never reward
    # duplicate predictions or depend on model order. One dummy per target.
    choices = [[i for i, item in enumerate(items) if item['title'].strip() == e[1]]
               for e in expected]
    used = set()
    for indices in choices:
        index = next((i for i in indices if i not in used), None)
        used.add(index)
        yield items[index] if index is not None else {}


def score(key, task, text, expected, meta, raw, final, holds):
    if task == 'chat':
        return dict(review='pending', rubric=expected)
    result = dict(valid=raw is not None)
    if key.startswith(('p','e','a','h','m')):
        result['legacy'] = judge(task, expected, final, True, holds)
    if task != 'extract':
        result.update(judge(task, expected, final, True))
        if task == 'gate':
            result.update(unwanted=expected == 'skip' and (final or {}).get('decision') == 'reply',
                          missed=expected == 'reply' and (final or {}).get('decision') != 'reply')
        if task == 'ambiguity':
            result['ask_ok'] = bool((final or {}).get('question')) == meta.get('ask', True)
        expiry = meta.get('expiry', EXPIRY.get(key))
        if expiry:
            result['expiry_ok'] = (final or {}).get('expires_exclusive') == expiry
        return result
    items = (final or {}).get('items', [])
    initial = (raw or {}).get('items', [])
    counts = Counter(predicted=len(items), expected=len(expected),
                     held=len((final or {}).get('pending', [])),
                     rejected=len((final or {}).get('rejected', [])))
    fields = {}
    for i, (gold, before, after) in enumerate(zip(expected, match(expected, initial), match(expected, items))):
        target_ids = gold[5] if len(gold)>5 else [f's{i+1}']
        ids = after.get('source_ids', [s for s, (_, line) in sources(text).items()
                                       if line == after.get('source')])
        counts['source_ok'] += bool(after and ids == target_ids)
        counts['matched'] += bool(after)
        exact = bool(after)
        for field, target in zip(FIELDS, gold):
            old, new = before.get(field), after.get(field)
            if field == 'date':
                old = factual_date(old)
            def state(value):
                if value is None:
                    return 'absent' if target is None else 'missing'
                return 'unsupported' if target is None else 'right' if target == value else 'wrong'
            a, b = state(old), state(new)
            fields[f'{i}.{field}'] = [a,b]
            exact &= b in ('absent','right')
            counts['required'] += target is not None
            counts[b] += 1
            counts['original_right'] += a == 'right'
            counts['lost'] += a == 'right' and b != 'right'
            counts['corrected'] += a == 'wrong' and b == 'right'
            counts['filled'] += a == 'missing' and b == 'right'
            counts['withdrawn'] += a == 'unsupported' and b == 'absent'
        counts['tp'] += exact and ids == target_ids
    counts['fp'] = len(items)-counts['tp']
    counts['fn'] = len(expected)-counts['tp']
    result.update(counts=dict(counts), fields=fields,
                  correct=final is not None and not counts['fp'] and not counts['fn'])
    return result


def summarize(rows):
    calls = [r for r in rows if r['calls']]
    counts = Counter()
    for r in rows:
        counts.update(r['score'].get('counts', {}))
    def ratio(a,b):
        return a/b if b else None
    def med(key):
        return median([r[key] for r in calls if r[key] is not None] or [None])
    def tokens(key):
        return sum(r[key] for r in calls) if all(r[key] is not None for r in calls) else None
    return dict(cases=len(rows), calls=len(calls), input_tokens=tokens('input_tokens'),
                output_tokens=tokens('output_tokens'), ttft=med('ttft'), cpu=med('cpu'),
                seconds=sum(r['elapsed'] for r in rows), waited=sum(r['waited'] for r in rows),
                inference=sum(r['inference'] for r in rows), min_ram=min(r['ram'] for r in rows),
                peak=max(r['temp'] for r in rows), counts=dict(counts),
                precision=ratio(counts['tp'],counts['predicted']),
                recall=ratio(counts['tp'],counts['expected']),
                f1=ratio(2*counts['tp'],counts['expected']+counts['predicted']),
                correct=sum(r['score'].get('correct',False) for r in rows),
                scored=sum('correct' in r['score'] for r in rows))
