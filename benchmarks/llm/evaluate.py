"""Evaluate completed pilot runs using only the schema subset used by v0.1."""
import datetime as dt
import json
import statistics
import sys
from pathlib import Path

def valid(value, schema):
    if 'enum' in schema:
        return value in schema['enum']
    kind = schema['type']
    if kind == 'object':
        props = schema['properties']
        return isinstance(value,dict) and value.keys()==props.keys() and all(
            valid(value[k],v) for k,v in props.items())
    if kind == 'array':
        return isinstance(value,list) and all(valid(x,schema['items']) for x in value)
    if kind == ['string','null'] and value is None:
        return True
    return isinstance(value,str)

def resolve(raw):
    # Scope limited to the expressions in this pilot.
    today = dt.date(2026,4,6)
    if raw in (None,'来週のどこか','来週','来週のどこかで'):
        return None
    raw = raw.removesuffix('までに').removesuffix('まで')
    days = {'明日':1,'金曜日':4,'今週の金曜日':4,'今週の土曜日':5,'土曜日':5}
    if raw not in days:
        return 'unresolved'
    return (today+dt.timedelta(days=days[raw])).isoformat()

def score(task, text, expected, schemas):
    if task=='chat':
        return {'review':text}
    try:
        data=json.loads(text)
    except ValueError:
        return {'valid':False}
    if not valid(data,schemas[task]):
        return {'valid':False}
    if task=='extract':
        rows=[[i['kind'],i['title'],resolve(i['date']),i['time'],i['owner']] for i in data['items']]
        return dict(valid=True,normalized=rows,expected=expected,exact=rows==expected,
                    fields_except_title=[r[:1]+r[2:] for r in rows] ==
                                        [r[:1]+r[2:] for r in expected])
    field={'gate':'decision','ambiguity':'status','memory':'category'}[task]
    return dict(valid=True,correct=data[field]==expected)

def evaluate(path):
    def read(name):
        return [json.loads(line) for line in (path/name).read_text().splitlines()]
    cases=json.loads(Path('cases.json').read_text())
    manifest=read('manifest.json')[0]
    responses={}
    if (path/'responses.jsonl').exists():
        responses={r['id']:r for r in read('responses.jsonl')}
    samples=read('resources.jsonl')
    rows=[]
    for key,task,_,expected in cases:
        if key not in responses:
            continue
        r=responses[key]
        subset=[s for s in samples if s['id']==key]
        ticks=subset[-1]['total']-subset[0]['total']
        idle=subset[-1]['idle']-subset[0]['idle']
        rows.append(dict(id=key,ttft=r['ttft'],seconds=r['seconds'],
             cpu=100*(1-idle/ticks) if ticks else None,
             tps=r['eval_count']*1e9/r['eval_duration'] if r.get('eval_duration') else None,
             **score(task,r['text'],expected,manifest['schemas'])))
    cold=responses.get('cold',{})
    summary=dict(completed=len(rows),errors=read('errors.jsonl') if (path/'errors.jsonl').exists() else [],
        elapsed=samples[-1]['t']-samples[0]['t'],
        cold_seconds=cold.get('seconds'),cold_ttft=cold.get('ttft'),
        min_available_mib=min(s['available'] for s in samples),
        max_swap_mib=max(s['swap'] for s in samples),peak_c=max(s['temp'] for s in samples),
        valid=sum(r.get('valid',False) for r in rows),
        medians={k:statistics.median(r[k] for r in rows if r[k] is not None)
                 for k in ['ttft','seconds','cpu','tps'] if any(r[k] is not None for r in rows)})
    print(path,summary)
    (path/'summary.json').write_text(json.dumps(dict(summary=summary,cases=rows),ensure_ascii=False,indent=2)+'\n')

if __name__ == '__main__':
    for name in sys.argv[1:]:
        evaluate(Path(name))
