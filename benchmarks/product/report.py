"""Summarize a completed (or safely stopped) product evaluation without model calls."""
import argparse
import json
from pathlib import Path
from statistics import median


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def times(values):
    return dict(n=len(values),median=round(median(values),3),max=round(max(values),3)) if values else None


def summarize(path):
    steps = rows(path/'rows.jsonl')
    info = json.loads((path/'manifest.json').read_text())
    limits = info['plan']['threshold_seconds']
    resources = {r['model']:r for r in rows(path/'resources.jsonl')}
    result = {}
    for model in info['plan']['order']:
        data = [r for r in steps if r['model']==model]
        if not data:
            continue
        samples = resources.get(model,{}).get('samples',[])
        calls = [r for r in data if 'infer_start' in r]
        normal = [r['visible'] for r in data if r['case']!='multiple' and r['visible'] is not None]
        multiple = [r['visible'] for r in data if r['case']=='multiple' and r['visible'] is not None]
        save = [r['save'] for r in data]
        sync = [r['sync'] for r in data]
        values = {'normal':normal,'multiple':multiple,'save':save,'sync':sync}
        outcomes = [json.loads(r['job']['outcome']) for r in data if r['job']['outcome']]
        summary = dict(cases=len({r['case'] for r in data}),checks=len(data),calls=len(calls),
                       quality={name:sum(r[name] for r in data) for name in ('tp','fp','fn')},
                       timing={k:dict(within=sum(t<=limits[k] for t in v),distribution=times(v)) for k,v in values.items()},
                       ready=times([r['ready'] for r in data]),queue=times([r['queue'] for r in data]),
                       first_call=round(calls[0]['infer_end']-calls[0]['infer_start'],3) if calls else None,
                       cold_load=round(calls[0].get('metrics',{}).get('load_duration',0)/1e9,3) if calls else None,
                       warm_calls=times([r['infer_end']-r['infer_start'] for r in calls[1:]]),
                       operations=[action for r in data for action,elapsed in r['operations']],
                       held_reasons=[p['reason'] for o in outcomes for p in o['pending'] if 'reason' in p],
                       excluded=[p.get('title') for o in outcomes for p in o['rejected']],
                       failures=[r['job']['last_error'] for r in data if r['job']['finished']!=1],
                       probe=next((r['probe'] for r in data if r.get('probe')),None))
        if samples:
            baseline=resources[model]['initial']
            summary['resources']=dict(min_available_mib=round(min(r['mem'] for r in samples),1),
                max_available_drop_mib=round(baseline['mem']-min(r['mem'] for r in samples),1),
                max_swap_growth_mib=round(max(0,max(r['swap'] for r in samples)-baseline['swap']),1),
                max_temperature=max(r['temp'] for r in samples))
            total=idle=0
            for start,end in zip(samples,samples[1:]):
                if any(c['infer_start']<=start['t']<end['t']<=c['infer_end'] for c in calls):
                    total+=end['total']-start['total']
                    idle+=end['idle']-start['idle']
            summary['resources']['inference_cpu_pct']=round(100*(1-idle/total),1) if total else None
        result[model]=summary
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('directory',type=Path)
    print(json.dumps(summarize(parser.parse_args().directory),ensure_ascii=False,indent=2))
