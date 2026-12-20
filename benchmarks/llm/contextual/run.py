"""Bounded contextual-only experiment. Execute from benchmarks/llm."""
import argparse
import json
from datetime import datetime
import hashlib
from pathlib import Path
import tarfile
import time
from unittest.mock import patch

from pilot import run as pilot
from v03 import run as engine
from v03.policy import routing
from offline2.policy import participation

BASE = Path('results/pilot/20261220-101912-918660')
PLAN = pilot.read('contextual/plan.json')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--continue-104335', action='store_true')
    resume = parser.parse_args().continue_104335
    partial = Path('results/contextual/20261220-104335-788012')
    prior = []
    if resume:
        prior = [json.loads(s) for s in (partial/'rows.jsonl').read_text().splitlines()]
        resources = [json.loads(s) for s in (partial/'resources.jsonl').read_text().splitlines()]
        if (len(prior)!=10 or any(r['model']!='lfm' or r['task']!='gate' for r in prior)
                or [r['task'] for r in resources] != ['gate']*8 + ['chat']
                or pilot.read(partial/'manifest.json')['plan'] != PLAN):
            raise ValueError('unexpected partial run')

    manifest = pilot.read(BASE/'manifest.json')
    out = Path('results/contextual')/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    out.mkdir(parents=True)
    paths = ['offline/policy.py','offline2/policy.py','v03/policy.py','harness.py',
             'adapter.py','pilot/run.py','pilot/plan.json','v03/run.py','v03/baseline.json',
             'compare.py','evaluate.py','offline/evaluate.py','v03/scoring.py']
    hashes = {}
    with tarfile.open(out/'sources.tar','x') as archive:
        for name in paths + ['contextual/plan.json','contextual/run.py']:
            hashes[name] = hashlib.sha256(Path(name).read_bytes()).hexdigest()
            if name in paths and hashes[name] != manifest['hashes'][name]:
                raise ValueError(f'changed source: {name}')
            archive.add(name)
    prompts = dict(reference=pilot.PLAN['new_prompt'],candidate=PLAN['candidate'])
    tags = engine.api('tags')['models']
    models = {}
    for key in ('lfm','jp','gemma'):
        pin = manifest['models'][key]
        models[key] = next(t for t in tags if (t['name'],t['digest'])==(pin['name'],pin['digest']))
    engine.save(out,'manifest.json',dict(partial=str(partial) if resume else None,plan=PLAN,prompts=prompts,config=engine.CONFIG,
                hashes=hashes,models=models,version=engine.api('version'),limits=engine.LIMITS))
    print(out,flush=True)
    for n,(key,tag) in enumerate(models.items()):
        if n:
            for _ in range(45):
                if not engine.api('ps')['models']:
                    break
                time.sleep(1)
        initial = engine.sample()
        if initial['available'] < 5000 or engine.api('ps')['models']:
            raise RuntimeError('start precondition')
        engine.check(initial,initial,None)
        engine.save(out,'starts.jsonl',dict(model=key,initial=initial))
        adapter = pilot.ModelAdapter(tag['name'],key!='gemma')
        calls = 0
        false_positives = []
        texts = {}
        for i,(case,text,expected) in enumerate(PLAN['cases']):
            texts[case] = text
            if prior and key=='lfm':
                if any(r['case']==case and expected=='skip' and r['final'] in ('reply','ask') for r in prior):
                    false_positives.append(case)
                continue
            route = routing(text,{},True)
            for variant in (list(prompts) if (n+i)%2==0 else reversed(prompts)):
                data = dict(raw=None,response=None)
                if route['decision'] is None:
                    if calls >= 8:
                        raise RuntimeError('gate budget')
                    calls += 1
                    original = engine.CONFIG['prompts']['gate']
                    try:
                        engine.CONFIG['prompts']['gate'] = prompts[variant]
                        data = pilot.inference(out,initial,adapter,tag['name'],'gate',text,variant)
                    finally:
                        engine.CONFIG['prompts']['gate'] = original
                raw = (data['raw'] or {}).get('decision')
                final,question = participation(text,{},15,raw)
                engine.save(out,'rows.jsonl',dict(model=key,case=case,task='gate',variant=variant,
                            expected=expected,route=route,final=final,question=question,**data))
                if expected=='skip' and final in ('reply','ask'):
                    false_positives.append(case)
        selected = ['boxes_need',next(iter(false_positives),'visit_need')]
        for case in (selected[1:] if prior and key=='lfm' else selected):
            # Free text has no format constraint. The older helper indexes this map
            # when decoding, while the transport sends a format only if non-null.
            with patch.dict(engine.CONFIG['schemas'], chat=None):
                data = pilot.inference(out,initial,adapter,tag['name'],'chat',texts[case],'shared')
            engine.save(out,'rows.jsonl',dict(model=key,case=case,task='chat',**data))
        print(key,'complete',flush=True)
    engine.save(out,'complete.json',dict(complete=True))


if __name__=='__main__':
    main()
