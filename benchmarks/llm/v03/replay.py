"""Offline comparison on identical C1 outputs. No inference, no time estimates."""
import argparse
import hashlib
import json
from pathlib import Path
from compare import CASES
from .policy import routing, finish
from .scoring import score


def replay(folder):
    if not (folder/'summary.json').is_file():
        raise ValueError('incomplete run')
    manifest = json.loads((folder/'manifest.json').read_text())
    for name, digest in manifest['hashes'].items():
        if hashlib.sha256(Path(name).read_bytes()).hexdigest() != digest:
            raise ValueError('changed input: '+name)
    cases = CASES + json.loads(Path('v03/dev.json').read_text())
    if manifest['args']['full']:
        cases += json.loads(Path('v03/holdout.json').read_text())
    index = {k:(t,msg,e,opts[0] if opts else {}) for k,t,msg,e,*opts in cases}
    rows = [json.loads(line) for line in (folder/'rows.jsonl').read_text().splitlines()]
    paired = {(r['rep'],r['key']):r for r in rows if r['arm']=='C2'}
    for row in rows:
        if row['arm']!='C1':
            continue
        key, rep, raw = row['key'],row['rep'],row['raw']
        task,text,expected,meta = index[key]
        other = paired[rep,key]
        result = dict(run=folder.name, key=key, rep=rep,
                      equal_raw=(raw==other['raw'] if row['calls'] and other['calls'] else None))
        for improved in (False,True):
            router = routing(text,meta,improved) if task=='gate' else None
            arm = 'C2' if improved else 'C1'
            if not row['calls'] and not (router and router['decision']):
                result[arm] = dict(unavailable=True)
                continue
            final,holds = finish(task,text,raw,router,improved)
            if not improved and final!=row['final']:
                raise ValueError('C1 replay mismatch')
            result[arm] = dict(final=final,score=score(key,task,text,expected,meta,raw,final,holds))
        yield result


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folders',type=Path,nargs='+')
    for path in parser.parse_args().folders:
        for record in replay(path):
            print(json.dumps(record,ensure_ascii=False))
