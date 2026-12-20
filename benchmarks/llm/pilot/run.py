"""Fixed local pilot. One fresh run directory, at most 18 model calls."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import signal
import tarfile
import time

from adapter import MODELS, ModelAdapter
from offline import policy as previous
from offline.evaluate import RUNS, compare_items, read
from offline2.policy import extract, participation
from v03 import run as engine
from v03.policy import routing

PLAN = read('pilot/plan.json')
REPORT = Path('results/offline/20261220-100914-span/report.json')


def inference(out, initial, adapter, model, task, text, variant):
    prompt = engine.CONFIG['prompts'][task]
    start = engine.now()
    samples = []

    def guard(*_):
        row = engine.sample()
        samples.append(row)
        engine.check(row, initial, start)

    signal.signal(signal.SIGALRM, guard)
    try:
        guard()
        signal.setitimer(signal.ITIMER_REAL, .5, .5)
        if variant == 'new':
            engine.CONFIG['prompts'][task] = PLAN['new_prompt']
        response = engine.infer(adapter, model, task, text, {}, start)
        guard()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        engine.CONFIG['prompts'][task] = prompt
        engine.save(out,'resources.jsonl',dict(samples=samples,variant=variant,model=model,task=task))
    raw = engine.decode(task,response['text'],engine.CONFIG['schemas'][task])
    return dict(raw=raw,response=response)


def main():
    out = Path('results/pilot')/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    out.mkdir(parents=True)
    files = set(read(REPORT)['inputs'])
    for run in RUNS:
        m = read(Path('results/v03')/run/'manifest.json')
        for name, digest in m['hashes'].items():
            if name == 'v03/holdout.json' or hashlib.sha256(Path(name).read_bytes()).hexdigest()!=digest:
                raise ValueError('baseline mismatch')
            files.add(name)
    files.update(('offline/policy.py','offline/evaluate.py','pilot/run.py','pilot/plan.json',str(REPORT)))
    hashes = {name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in sorted(files)}
    pins = read('results/offline/20261220-002619-replay/inputs.json')
    for name, digest in (read(REPORT)['inputs'] | {'offline/policy.py':pins['offline/policy.py']}).items():
        if hashes[name]!=digest:
            raise ValueError('offline source mismatch')
    with tarfile.open(out/'sources.tar','x') as archive:
        for name in hashes:
            archive.add(name)
    tags = engine.api('tags')['models']
    models = {}
    for run in RUNS:
        tag = read(Path('results/v03')/run/'manifest.json')['model']
        key = run.split('-')[-1]
        models[key] = next(t for t in tags if t['digest']==tag['digest'] and
                           t['name'].lower()==MODELS[key].lower())
    engine.save(out,'manifest.json',dict(plan=PLAN,hashes=hashes,models=models,
                config=engine.CONFIG,version=engine.api('version'),limits=engine.LIMITS))
    print(out,flush=True)
    for n,(key,tag) in enumerate(models.items()):
        if n:
            for _ in range(45):
                if not engine.api('ps')['models']:
                    break
                time.sleep(1)
        initial = engine.sample()
        if engine.api('ps')['models'] or initial['available']<5000:
            raise RuntimeError('model start precondition')
        engine.check(initial,initial,None)
        engine.save(out,'starts.jsonl',dict(model=key,initial=initial))
        adapter = ModelAdapter(tag['name'],key!='gemma')
        for case,text,gold in PLAN['extract']:
            data = inference(out, initial, adapter, tag['name'],'extract',text,'shared')
            items = data['raw']['items'] if data['raw'] is not None else []
            results = {}
            for label,func in [('old',previous.extract),('new',extract)]:
                final = func(text,items)
                results[label] = dict(final=final,score=compare_items(final,gold,{}))
            engine.save(out,'rows.jsonl',dict(model=key,case=case,**data,**results))
        for i,(case,text,expected) in enumerate(PLAN['gate']):
            route = routing(text,{},True)
            for variant in (('old','new') if (i+n)%2==0 else ('new','old')):
                data = dict(raw=None,response=None)
                if route['decision'] is None:
                    data = inference(out,initial,adapter,tag['name'],'gate',text,variant)
                raw = (data['raw'] or {}).get('decision')
                final,question = participation(text,{},15,raw)
                engine.save(out,'rows.jsonl',dict(model=key,case=case,variant=variant,
                            expected=expected,route=route,final=final,question=question,**data))
        print(key,'complete',flush=True)
    engine.save(out,'complete.json',dict(complete=True))


if __name__=='__main__':
    main()
