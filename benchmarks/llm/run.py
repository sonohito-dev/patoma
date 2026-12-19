"""PATOMA v0.1 local pilot. Run from benchmarks/llm."""
from adapter import MODELS, ModelAdapter
from prompts import PERSONA, PROMPTS
import contextlib
import datetime as dt
import hashlib
import http.client
import json
import pathlib
import platform
import signal
import sys
import time

Path = pathlib.Path
pilot = sys.argv[1] in MODELS
model = MODELS.get(sys.argv[1], sys.argv[1])
if not model or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-:/' for c in model):
    sys.exit('Invalid model name')
slug = model.replace(':','-').replace('/', '-')
out = Path('results') / (dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + slug)
cases = json.loads(Path('cases.json').read_text())
if pilot:
    out = out.parent / 'v02' / out.name
    cases.extend(json.loads(Path('holdout.json').read_text()))
options = dict(num_ctx=4096, temperature=0, seed=42, num_thread=4)
base = 'あなたは家庭のAI、Sora。今日は2026-04-06月曜、朝9時（日本）。'
instructions = {
 'gate':'今、会話の役に立つ提案や明示呼出しへの応答が必要ならreply、口論や完結した会話ならskip。',
 'chat':'自然な日本語で短く2文以内で答えて。',
 'extract':'予定eventとタスクtaskを順に抽出。titleは短く。dateは原文の相対日付、timeはHH:MM、ownerは明示された本人AかB。不明はnull。推測禁止。',
 'ambiguity':'会話の情報を矛盾conflict、情報不足missing、確定clearに分類。',
 'memory':'記憶候補を好みpreference、一時temporary、機微sensitive、保存不要skipに分類し、factに短く事実を抽出。'
}

def obj(**fields):
    return dict(type='object', properties=fields, required=list(fields), additionalProperties=False)

def choices(*items):
    return dict(enum=list(items))

string = dict(type='string')
optional = dict(type=['string','null'])
item = obj(kind=choices('event','task'), title=string, date=optional,
           time=optional, owner=choices('A','B',None))
schemas = {
 'gate':obj(decision=choices('reply','skip')),
 'extract':obj(items=dict(type='array',items=item)),
 'ambiguity':obj(status=choices('conflict','missing','clear')),
 'memory':obj(category=choices('preference','temporary','sensitive','skip'),fact=string)
}

def api(path):
    client = http.client.HTTPConnection('127.0.0.1',11434, timeout=5)
    client.request('GET','/api/'+path)
    return json.load(client.getresponse())

def save(file, value):
    with (out/file).open('a') as stream:
        print(json.dumps(value,ensure_ascii=False),file=stream)

def sample():
    mem = {k:int(v.split()[0])//1024 for k,v in
           (line.split(':') for line in Path('/proc/meminfo').read_text().splitlines())}
    ticks = list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    temp = int(Path('/sys/class/thermal/thermal_zone0/temp').read_text())/1000
    return dict(t=time.monotonic(),available=mem['MemAvailable'],
                swap=mem['SwapTotal']-mem['SwapFree'],temp=temp,
                total=sum(ticks),idle=ticks[3]+ticks[4])

initial = sample()
tag = next(m for m in api('tags')['models'] if m['name'].lower()==model.lower())
model = tag['name']
if api('ps')['models'] or initial['available'] < (7200 if model=='gemma3n:e4b' else 5000):
    sys.exit('Preflight: model resident or insufficient available RAM')

out.mkdir(parents=True)
raw_mode = '--raw' in sys.argv[2:]
adapter = ModelAdapter(model, model != MODELS['gemma'] if pilot else raw_mode)
raw_mode = adapter.raw
improved = dict(schemas, extract=obj(items=dict(type='array', items=obj(
    **item['properties'], source=string))))
files = ['run.py', 'cases.json', 'adapter.py']
if pilot:
    files.extend(['prompts.py','holdout.json','harness.py'])
    save('improved.json', dict(system=PERSONA, prompts=PROMPTS, schemas=improved))

with contextlib.closing(http.client.HTTPConnection('127.0.0.1',11434,timeout=10)) as client:
    client.request('POST','/api/show',json.dumps(dict(model=model)))
    metadata = json.load(client.getresponse())
    save('template.json', {key:metadata.get(key) for key in ('template','parameters','renderer','details')})
save('manifest.json',dict(model=tag,options=options,system=base,prompts=instructions,
     transport='raw' if raw_mode else 'chat',
     raw_template=adapter.render('{system}', '{user}') if raw_mode else None,
     schemas=schemas,initial=initial,version=api('version'),platform=platform.platform(),
     python=platform.python_version(),hashes={f:hashlib.sha256(Path(f).read_bytes()).hexdigest()
     for f in files}))
print(out,flush=True)
def guard(*args):
    row = sample()
    save('resources.jsonl',dict(id=case_id,**row))
    if row['available'] < 1024 or row['swap']-initial['swap'] >= 128 or row['temp']>=78:
        raise RuntimeError('resource limit')
    if row['t']-start > 120:
        raise TimeoutError('120s deadline')

def infer():
    payload = dict(model=model,stream=True,keep_alive='30s',
        **adapter.request(system, message),
        options=dict(options,num_predict={'chat':256,'extract':512,'memory':128}.get(task,64)))
    if task in formats:
        payload['format'] = formats[task]
    endpoint = adapter.endpoint
    text = ''
    first = None
    with contextlib.closing(http.client.HTTPConnection('127.0.0.1',11434,timeout=120)) as client:
        client.request('POST',endpoint,json.dumps(payload,ensure_ascii=False).encode(),{'Content-Type':'application/json'})
        response = client.getresponse()
        if response.status!=200:
            raise RuntimeError(response.read(500).decode())
        for line in response:
            data=json.loads(line)
            part=adapter.content(data)
            if part and first is None:
                first=time.monotonic()-start
            text+=part
            if data['done']:
                return dict(id=case_id,text=text,ttft=first,seconds=time.monotonic()-start,
                    options=payload['options'],**{k:v for k,v in data.items() if k.endswith(('_count','_duration','_reason'))})
    raise RuntimeError('incomplete stream')

signal.signal(signal.SIGALRM,guard)
trials = [['cold',*cases[0][1:]],['warm',*cases[2][1:]]]
if pilot:
    for index, (key, *fields) in enumerate(cases):
        for arm in ('AB' if index % 2 == 0 else 'BA'):
            trials.append([arm + ':' + key, *fields])
else:
    trials.extend(cases)

for case_id,task,message,expected in trials:
    changed = case_id.startswith('B:')
    formats = improved if changed else schemas
    system = PERSONA + PROMPTS[task] if changed else base + instructions[task]
    start=time.monotonic()
    try:
        guard()
        signal.setitimer(signal.ITIMER_REAL,0.5,0.5)
        result=infer()
        signal.setitimer(signal.ITIMER_REAL,0)
        guard()
        save('responses.jsonl',result)
        print(case_id,round(result['seconds'],2),result['text'],flush=True)
    except Exception as error:
        signal.setitimer(signal.ITIMER_REAL,0)
        save('errors.jsonl',dict(id=case_id,error=str(error)))
        raise
