"""Run with python3 -B -m benchmarks.product.run. Only synthetic temporary DBs and loopback."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import hashlib
import http.client
import json
from pathlib import Path
import shutil
import signal
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch
import uuid

from app import ollama, proposals, server, worker

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'tests'))
from test_shared import HouseholdTest

PLAN = json.loads(Path(__file__).with_name('plan.json').read_text())
now = time.monotonic
STAMP = datetime.fromisoformat(PLAN['synthetic_received_jst']).timestamp()


class SafetyStop(BaseException):
    pass


def check(ok, reason):
    if not ok:
        raise SafetyStop(reason)


def save(path, value):
    with path.open('a' if path.suffix=='.jsonl' else 'x') as f:
        print(json.dumps(value,ensure_ascii=False),file=f)


def api(path):
    with closing(http.client.HTTPConnection('127.0.0.1',11434,timeout=4)) as c:
        c.request('GET','/api/'+path)
        r = c.getresponse()
        check(r.status==200,'local Ollama status')
        return json.load(r)


def sample():
    mem = {k:int(v.split()[0])/1024 for k,v in (line.split(':',1) for line in Path('/proc/meminfo').read_text().splitlines())}
    cpu = list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    return dict(t=now(),mem=mem['MemAvailable'],swap=mem['SwapTotal']-mem['SwapFree'],
                temp=int(Path('/sys/class/thermal/thermal_zone0/temp').read_text())/1000,
                total=sum(cpu),idle=sum(cpu[3:5]))


class Guard:
    def __init__(self,out,model):
        self.out,self.model = out,model
        self.start = sample()
        self.call = None
        self.case = None
        self.samples = []
        check(self.start['mem']>=5000,'insufficient start memory')

    def tick(self,*_):
        r = sample()
        self.samples.append(dict(model=self.model,case=self.case,**r))
        check(r['mem']>=1024 and r['swap']-self.start['swap']<128 and r['temp']<78,'resource limit')
        check(self.call is None or r['t']-self.call<=120,'inference deadline')

    def __enter__(self):
        self.tick()
        signal.signal(signal.SIGALRM,self.tick)
        signal.setitimer(signal.ITIMER_REAL,.5,.5)
        return self

    def __exit__(self,*_):
        signal.setitimer(signal.ITIMER_REAL,0)
        if _[0] is not None:
            save(self.out/'stops.jsonl',dict(model=self.model,case=self.case,reason=str(_[1])))
        save(self.out/'resources.jsonl',dict(model=self.model,initial=self.start,samples=self.samples))


class Observer:
    def __init__(self,test,cookie):
        self.test,self.cookie = test,cookie
        self.messages,self.candidates = {},{}
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.poll)
        self.error = None

    def poll(self):
        try:
            while not self.stop.wait(3):
                state = self.test.call('/api/state',cookie=self.cookie)
                check(state[0]==200,'observer status')
                t = now()
                for m in state[1]['messages']:
                    self.messages.setdefault(m['id'],t)
                for p in state[1]['proposals']:
                    self.candidates.setdefault((p['id'],p['version']),t)
        except BaseException as exc:
            self.error = exc

    def wait(self, keys, msg):
        end = now()+8
        while msg not in self.messages or any(k not in self.candidates for k in keys):
            if self.error:
                raise self.error
            check(now()<end,'observer missing state')
            time.sleep(.03)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self,*_):
        self.stop.set()
        self.thread.join()


def post(t,cookie,path,body):
    start = now()
    status = t.call('/api/'+path,body,cookie)[0]
    check(status==200,f'{path} expected success, got {status}')
    return now()-start


def message(t,cookie,body):
    key = str(uuid.uuid4())
    start = now()
    elapsed = post(t,cookie,'messages',dict(id=key,body=body))
    return key,start,elapsed


def probe(t,cookie,started):
    if not started.wait(5):
        return None
    time.sleep(.05)
    msg,start,elapsed = message(t,cookie,'架空の並行送信。')
    item = dict(id=str(uuid.uuid4()),kind='task',title='架空の並行操作',day='',clock='',note='',done=False,version=0)
    manual_start = now()
    manual = post(t,cookie,'items',item)
    return dict(message=msg,start=start,save=elapsed,manual=manual,manual_start=manual_start,item=item['id'])


def fields(row):
    return [row[k] for k in ('title','kind','day','clock','owner')]


def matches(p,gold,ids,turns):
    proof = p['evidence']
    expected_quotes = []
    for i in gold[5]:
        clauses = turns[i].rstrip('。').split('。')
        expected_quotes.append(next(q for q in clauses if gold[0].split('を')[0] in q))
    return ([x['quote'] for x in proof]==expected_quotes and fields(p)==gold[:5] and [x['message'] for x in proof]==[ids[i] for i in gold[5]]
            and all(x['user_id']==1 and x['quote'] in turns[i].rstrip('。').split('。')
                    for x,i in zip(proof,gold[5])))


def snapshot(db):
    return {r['id']:dict(r) for r in db.execute('SELECT * FROM items')}


def simulate(key,body,observe):
    titles = [g[0] for c in PLAN['cases'] for i,s in enumerate(c['turns']) if s==body for g in c['expected'][i]]
    text = json.dumps([dict(title=t) for t in titles],ensure_ascii=False)
    time.sleep(.2)
    observe(text,{})
    return text


def run_case(out,key,case,guard):
    t = HouseholdTest()
    ids,previous,prior_items = [],[],{}
    t.setUp()
    try:
        a,b = t.login(0),t.login(1)
        with closing(server.connection(t.path)) as db, Observer(t,b) as observer, ThreadPoolExecutor(1) as pool:
            for idx,body in enumerate(case['turns']):
                msg,start,elapsed = message(t,a,body)
                ids.append(msg)
                data = dict(model=key,case=case['id'],turn=idx,save=elapsed,message=msg,ids=list(ids),raw=None)
                started = threading.Event()
                future = pool.submit(probe,t,b,started) if case['id']=='event' else None
                def observed(content,metrics):
                    data.update(raw=content,metrics=metrics)
                    save(out/'responses.jsonl',dict(model=key,case=case['id'],turn=idx,raw=content,metrics=metrics))
                # Exact CLI evaluator and product transaction, with benchmark-only timing.
                transport = ollama.generate
                def timed(model,source,observe):
                    guard.call = now()
                    data['infer_start'] = guard.call
                    started.set()
                    try:
                        return transport(model,source,observe)
                    finally:
                        data['infer_end'] = now()
                        guard.tick()
                        guard.call = None
                tick = now()
                with patch.object(ollama,'generate',timed):
                    check(worker.model_work(key,observed)(db),'missing job')
                end = now()
                data.update(queue=tick-start-elapsed,ready=end-start)
                pr = future.result() if future else None
                after = snapshot(db)
                if pr:
                    check(pr['item'] in after,'manual probe not saved')
                    check(fields(after[pr['item']])==['架空の並行操作','task','','',None],'wrong manual probe')
                    prior_items[pr['item']] = after[pr['item']]
                check(after==prior_items,'canonical change during extraction')
                job = db.execute('SELECT finished,attempts,last_error,outcome FROM extraction_jobs WHERE message=?',(msg,)).fetchone()
                data['job'] = dict(job)
                state = t.call('/api/state',cookie=a)[1]
                current = state['proposals']
                if case['id']=='ambiguous' and idx==1:
                    for old in previous:
                        check(old in current,'separate homonym replaced earlier proposal')
                changed = [p for p in current if (p['id'],p['version']) not in {(v['id'],v['version']) for v in previous}]
                if case['id']=='ambiguous' and idx==2:
                    check(not current,'ambiguous revision actionable')
                    for old in previous:
                        status = t.call('/api/proposals',dict(id=old['id'],version=old['version'],action='approve'),a)[0]
                        check(status==409,'stale ambiguous approval accepted')
                    check(snapshot(db)==prior_items,'ambiguous revision changed canonical item')
                observer.wait([(p['id'],p['version']) for p in changed],msg)
                data['sync'] = observer.messages[msg]-start
                data['visible'] = max((observer.candidates[p['id'],p['version']]-start for p in changed),default=None)
                if pr:
                    observer.wait([],pr['message'])
                    pr.update(sync=observer.messages[pr['message']]-pr['start'],queue_lower_bound=max(0,end-pr['start']-pr['save']),
                              overlap=pr['manual_start']+pr['manual'] <= data['infer_end'])
                    data['probe'] = pr
                remaining = list(case['expected'][idx])
                data.update(candidates=changed,operations=[],tp=0,fp=0)
                for p in changed:
                    matched = next((g for g in remaining if matches(p,g,ids,case['turns'])),None)
                    if matched:
                        remaining.remove(matched)
                        data['tp']+=1
                    else:
                        data['fp']+=1
                    if case['id']=='ambiguous' and matched:
                        continue
                    action = 'approve' if matched else 'reject'
                    if p['updating']:
                        check(case['id']=='revision' and idx==1 and p['id'] in prior_items,'wrong revision identity')
                    if case['id']=='revision' and idx==1 and prior_items:
                        check(p['updating'],'duplicate revision target')
                    latency = post(t,a,'proposals',dict(id=p['id'],version=p['version'],action=action))
                    data['operations'].append([action,latency])
                    actual = snapshot(db)
                    if action=='approve':
                        item = actual.get(p['id'])
                        audit = db.execute("SELECT actor,draft FROM proposal_actions WHERE proposal=? AND version=? AND action='approve'",(p['id'],p['version'])).fetchone()
                        check(audit and audit['actor']==1 and fields(json.loads(audit['draft']))==matched[:5],'approval history mismatch')
                        check(item and fields(item)==matched[:5] and item['version']==(prior_items.get(p['id'],{}).get('version',0)+1),'wrong canonical update')
                        prior_items[p['id']] = item
                    check(actual==prior_items,'unapproved side effect')
                previous = current
                data.update(fn=len(remaining),missing=remaining)
                save(out/'rows.jsonl',data)
                # A failed first attempt is reported; do not retry it to improve a score.
                if job['finished']!=1:
                    break
    finally:
        t.doCleanups()


def manual_baseline(out):
    t = HouseholdTest()
    t.setUp()
    try:
        a=t.login(0)
        for case in PLAN['cases']:
            target=None
            for expected in case['expected']:
                for g in expected:
                    item = dict(id=target if target else str(uuid.uuid4()),kind=g[1],title=g[0],day=g[2],
                                clock=g[3],note='',done=False,version=int(bool(target)))
                    elapsed=post(t,a,'items',item)
                    save(out/'manual.jsonl',dict(case=case['id'],seconds=elapsed,owner_unavailable=g[4] is not None))
                    if case['id']=='revision':
                        target=item['id']
    finally:
        t.doCleanups()


def main():
    out=ROOT/'benchmarks/llm/results/product'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    out.mkdir(parents=True)
    tags=api('tags')['models']
    pins={k:next(m['digest'] for m in tags if m['name'].lower()==v.lower()) for k,v in ollama.MODELS.items()}
    sources=[*sorted((ROOT/'app').glob('*.py')),Path(__file__),Path(__file__).with_name('plan.json'),ROOT/'tests/test_shared.py']
    for src in sources:
        dst=out/'frozen'/src.relative_to(ROOT)
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src,dst)
    save(out/'manifest.json',dict(digests=pins,version=api('version'),plan=PLAN,system=ollama.SYSTEM,format=ollama.FORMAT,
         options=ollama.OPTIONS,hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}))
    print(out,flush=True)
    with patch.object(server,'time',SimpleNamespace(time=lambda:STAMP)):
        manual_baseline(out)
        dry=out/'dry'
        dry.mkdir()
        with patch.object(ollama,'generate',simulate),Guard(dry,'fixture') as guard:
            for case in PLAN['cases']:
                run_case(dry,'fixture',case,guard)
        rows=[json.loads(x) for x in (dry/'rows.jsonl').read_text().splitlines()]
        check(len(rows)==9 and sum(r['tp'] for r in rows)==8 and not any(r['fp'] or r['fn'] for r in rows),'fixed response preflight')
        print('fixed response path passed',flush=True)
        for key in PLAN['order']:
            deadline=now()+50
            while api('ps')['models'] and now()<deadline:
                time.sleep(1)
            check(not api('ps')['models'],'model still resident')
            with Guard(out,key) as guard:
                for case in PLAN['cases']:
                    guard.case = case['id']
                    run_case(out,key,case,guard)
                    print(key,case['id'],flush=True)
    save(out/'complete.json',dict(complete=True))


if __name__=='__main__':
    main()
