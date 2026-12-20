"""Run from benchmarks/llm with python3 -B -m v03.run MODEL."""
import argparse
import contextlib
import datetime as dt
import hashlib
import http.client
import json
import platform
import signal
import subprocess
import time
from pathlib import Path
from adapter import ModelAdapter, MODELS
from compare import CASES, decode
from .policy import routing, finish, sources
from .scoring import score, summarize

CONFIG = json.loads(Path('v03/baseline.json').read_text())
SMOKE = ('p2','p4','d4','d5','a1','m2','c1')
LIMITS = dict(chat=256, extract=512, memory=128, ambiguity=64, gate=64)
now = time.monotonic


def save(out, name, data):
    with (out/name).open('a' if name.endswith('.jsonl') else 'x') as stream:
        print(json.dumps(data, ensure_ascii=False), file=stream)


def connection(timeout=5):
    return contextlib.closing(http.client.HTTPConnection('127.0.0.1',11434,timeout=timeout))


def api(path, body=None):
    with connection() as client:
        client.request('GET' if body is None else 'POST', '/api/'+path,
                       None if body is None else json.dumps(body))
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError(f'Ollama {path} HTTP {response.status}')
        return json.load(response)


def sample():
    mem = {k:int(v.split()[0])//1024 for k,v in
           (s.split(':') for s in Path('/proc/meminfo').read_text().splitlines())}
    ticks = list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    return dict(t=now(), available=mem['MemAvailable'], swap=mem['SwapTotal']-mem['SwapFree'],
                temp=int(Path('/sys/class/thermal/thermal_zone0/temp').read_text())/1000,
                total=sum(ticks), idle=ticks[3]+ticks[4])


def check(row, initial, start):
    if row['available'] < 1024 or row['swap']-initial['swap'] >= 128 or row['temp'] >= 78:
        raise RuntimeError('resource limit')
    if start is not None and row['t']-start > 120:
        raise TimeoutError('120s inference deadline')


def infer(adapter, model, task, message, meta, start):
    system = (CONFIG['system'] + CONFIG['prompts'][task]).replace('Sora', meta.get('name','Sora'))
    payload = dict(model=model, stream=True, keep_alive='30s', **adapter.request(system,message),
                   options=dict(CONFIG['options'],num_predict=LIMITS[task]))
    schema = CONFIG['schemas'].get(task)
    if schema:
        payload['format'] = schema
    text, first = '', None
    with connection(120) as client:
        client.request('POST',adapter.endpoint,json.dumps(payload,ensure_ascii=False).encode(),
                       {'Content-Type':'application/json'})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError(f'Ollama inference HTTP {response.status}')
        for line in response:
            data = json.loads(line)
            part = adapter.content(data)
            if part and first is None:
                first = now()-start
            text += part
            if data['done']:
                return dict(text=text, ttft=first, inference=now()-start,
                            input_tokens=data.get('prompt_eval_count'), output_tokens=data.get('eval_count'),
                            metrics={k:v for k,v in data.items() if k.endswith(('_duration','_reason'))})
    raise RuntimeError('incomplete stream')


def trial(out, initial, adapter, model, case, arm, rep, live):
    key, task, text, expected, *options = case
    meta = options[0] if options else {}
    improved = arm == 'C2'
    samples = []
    start = None
    uid = f'{rep}:{arm}:{key}'

    def guard(*args):
        row = sample()
        samples.append(row)
        check(row, initial, start)

    signal.signal(signal.SIGALRM, guard)
    try:
        guard()
        signal.setitimer(signal.ITIMER_REAL, .5, .5)
        begin = now()
        router = routing(text, meta, improved) if task == 'gate' and arm.startswith('C') else None
        routed = now()
        planned = router['wait'] if router else 0
        if live and planned:
            time.sleep(planned)
        waited = now()-routed if live and planned else 0
        bypass = bool(router and router['decision'])
        raw = None
        response = dict(text=None, ttft=None, inference=0, input_tokens=0, output_tokens=0)
        if not bypass:
            start = sent = now()
            response = infer(adapter, model, task, text, meta, start)
            guard()
            start = None
        post = now()
        if not bypass:
            raw = decode(task, response['text'], CONFIG['schemas'].get(task))
        final, holds = finish(task, text, raw, router, improved)
        end = now()
        guard()
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        with (out/'resources.jsonl').open('a') as stream:
            for s in samples:
                print(json.dumps(dict(id=uid, **s)),file=stream)
    delta = samples[-1]['total'] - samples[0]['total']
    idle = samples[-1]['idle'] - samples[0]['idle']
    row = dict(id=uid, key=key, task=task, arm=arm, rep=rep, sources=sources(text),
               router=router, raw=raw, final=final, holds=holds, calls=int(not bypass),
               route_time=routed-begin, planned=planned, waited=waited, queue=0,
               post=end-post, elapsed=end-begin, processing=end-begin-waited,
               first_visible=(sent-begin+response['ttft']
                              if task=='chat' and response['ttft'] is not None else None),
               cpu=100*(1-idle/delta) if delta else None,
               ram=min(s['available'] for s in samples), temp=max(s['temp'] for s in samples),
               swap_growth=max(s['swap']-initial['swap'] for s in samples), **response)
    row['score'] = score(key, task, text, expected, meta, raw, final, holds)
    if bypass:
        row['score']['valid'] = None
    if not improved and task == 'extract' and final:
        row['approval_required'] = True
    save(out,'rows.jsonl',row)
    print(uid,round(row['elapsed'],3),row['calls'],row['score'].get('correct'),flush=True)
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('model', choices=MODELS)
    parser.add_argument('--live-wait', action='store_true')
    parser.add_argument('--full', action='store_true', help='50 paired cases, 3 repetitions per model')
    args = parser.parse_args()
    files = [*Path().glob('*.py'), *Path('v03').glob('*.py'), Path('cases.json'),
             Path('holdout.json'), Path('v03/baseline.json'), Path('v03/dev.json')]
    cases = CASES + json.loads(files[-1].read_text())
    if args.full:
        files.append(Path('v03/holdout.json'))
        cases += json.loads(files[-1].read_text())
    else:
        cases = [c for c in cases if c[0] in SMOKE]
    if len(set(c[0] for c in cases)) != (50 if args.full else len(SMOKE)):
        raise ValueError('case set mismatch')
    tag = next((m for m in api('tags')['models'] if m['name'].lower()==MODELS[args.model].lower()),None)
    if not tag or api('ps')['models']:
        raise SystemExit('Missing local model or resident model')
    model = tag['name']
    adapter = ModelAdapter(model, args.model != 'gemma')
    metadata = api('show',dict(model=model))
    initial = sample()
    if initial['available'] < 5000:
        raise SystemExit('Insufficient RAM')
    check(initial,initial,None)
    out = Path('results/v03')/(dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f-')+args.model)
    out.mkdir(parents=True)
    print(out,flush=True)
    save(out,'manifest.json',dict(args=vars(args),model=tag, initial=initial, config=CONFIG,
        version=api('version'), endpoint=adapter.endpoint, limits=LIMITS, keep_alive='30s',
        template=adapter.render('{system}','{user}') if adapter.raw else metadata.get('template'),
        parameters=metadata.get('parameters'), platform=platform.platform(), python=platform.python_version(),
        git=subprocess.getoutput('git rev-parse HEAD'), dirty=bool(subprocess.getoutput('git status --porcelain')),
        hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}))
    trials = [(CASES[0],'cold',0),(CASES[2],'warm',0)]
    for rep in range(1,4 if args.full else 2):
        for i, case in enumerate(cases):
            for arm in (('C1','C2') if (i+rep)%2 else ('C2','C1')):
                trials.append((case,arm,rep))
    rows = []
    for case, arm, rep in trials:
        try:
            row = trial(out, initial, adapter, model, case, arm, rep, args.live_wait)
            if rep:
                rows.append(row)
        except BaseException as error:
            save(out,'errors.jsonl',dict(key=case[0],arm=arm,rep=rep,error=type(error).__name__))
            raise
    save(out,'summary.json',{arm:summarize([r for r in rows if r['arm']==arm]) for arm in ('C1','C2')})


if __name__ == '__main__':
    main()
