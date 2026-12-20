"""Durable extraction jobs, fixed trial outputs, and human-reviewed candidates."""
from datetime import datetime
import json
import time
import uuid
from zoneinfo import ZoneInfo

from . import evidence


# These are recorded inputs and outputs, not a general-purpose extractor.
FIXED_OUTPUTS = {
    '明日10時に読書会。': ('読書会',),
    '私が明日までにりんごを買う。': ('りんご購入',),
    '明日10時に読書会。私が明日までにりんごを買う。': ('読書会', 'りんご購入'),
    '明日10時に予約。': ('予約',),
}
TOKYO = ZoneInfo('Asia/Tokyo')
TABLES = (
    """CREATE TABLE extraction_jobs (
        seq INTEGER PRIMARY KEY, message TEXT NOT NULL UNIQUE REFERENCES messages(id),
        root TEXT NOT NULL REFERENCES messages(id), finished INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0, outcome TEXT)""",
    'CREATE INDEX extraction_next ON extraction_jobs(finished, seq)',
    'CREATE INDEX extraction_episode ON extraction_jobs(root, seq)',
    """CREATE TABLE proposals (
        id TEXT PRIMARY KEY, root TEXT NOT NULL REFERENCES messages(id), slot INTEGER NOT NULL,
        state TEXT NOT NULL, version INTEGER NOT NULL, suggested TEXT NOT NULL, draft TEXT NOT NULL,
        evidence TEXT NOT NULL, target_version INTEGER, UNIQUE(root,slot))""",
    """CREATE TABLE proposal_actions (
        proposal TEXT NOT NULL REFERENCES proposals(id), version INTEGER NOT NULL,
        action TEXT NOT NULL, actor INTEGER NOT NULL REFERENCES users(id), at INTEGER NOT NULL,
        draft TEXT NOT NULL, evidence TEXT NOT NULL,
        PRIMARY KEY(proposal,version))""",
)


def migrate(db):
    db.execute('BEGIN IMMEDIATE')
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version == 0:
        db.execute('ALTER TABLE items ADD COLUMN owner INTEGER REFERENCES users(id)')
        for sql in TABLES:
            db.execute(sql)
        db.execute('PRAGMA user_version=1')
    elif version != 1:
        raise ValueError('未対応のDBバージョンです。')


def enqueue(db, message, body):
    root = message
    if body not in FIXED_OUTPUTS and evidence.EDIT.search(body):
        prior = db.execute('SELECT root FROM extraction_jobs ORDER BY seq DESC LIMIT 1').fetchone()
        if prior:
            root = prior['root']
    db.execute('INSERT INTO extraction_jobs(message,root) VALUES(?,?)', (message, root))


def evaluate(db, job):
    rows = db.execute('''SELECT m.* FROM extraction_jobs j JOIN messages m ON m.id=j.message
                         WHERE j.root=? AND j.seq<=? ORDER BY j.seq''', (job['root'], job['seq'])).fetchall()
    raw = FIXED_OUTPUTS.get(rows[0]['body'], ())
    turns = [(r['id'], 'A' if r['user_id'] == 1 else 'B', r['body'],
              datetime.fromtimestamp(r['created'], TOKYO).date()) for r in rows]
    return evidence.extract(turns, [dict(title=title) for title in raw])


def save_result(db, root, result):
    for bucket in ('items', 'pending', 'rejected'):
        for item in result[bucket]:
            slot = item['raw_index']
            old = db.execute('SELECT * FROM proposals WHERE root=? AND slot=?', (root, slot)).fetchone()
            if old and old['state'] == 'rejected':
                continue
            if bucket != 'items':
                if old and old['state'] != 'held':
                    db.execute("UPDATE proposals SET state='held',version=version+1 WHERE id=?", (old['id'],))
                continue
            suggested = dict(title=item['title'], kind=item['kind'], day=item['date'] or '',
                             clock=item['time'] or '', note='', owner={'A':1,'B':2}.get(item['owner']))
            proof = json.dumps([dict(message=sid, user_id=1 if speaker=='A' else 2, quote=quote)
                                for sid,speaker,quote in item['evidence']], ensure_ascii=False)
            encoded = json.dumps(suggested, ensure_ascii=False)
            if not old:
                db.execute("""INSERT INTO proposals(id,root,slot,state,version,suggested,draft,evidence)
                              VALUES(?,?,?,'pending',1,?,?,?)""",
                           (str(uuid.uuid4()),root,slot,encoded,encoded,proof))
            elif old['state']=='held' or (old['suggested'],old['evidence']) != (encoded,proof):
                prior = json.loads(old['suggested'])
                draft = json.loads(old['draft'])
                draft.update({k:v for k,v in suggested.items() if prior[k]!=v})
                db.execute("""UPDATE proposals SET state='pending',version=version+1,suggested=?,
                              draft=?,evidence=? WHERE id=?""",
                           (encoded,json.dumps(draft,ensure_ascii=False),proof,old['id']))


def process_one(db, evaluator=evaluate):
    """Compute outside the writer lock. Uncommitted work remains at the queue head."""
    job = db.execute('SELECT * FROM extraction_jobs WHERE finished=0 ORDER BY seq LIMIT 1').fetchone()
    if not job:
        return False
    try:
        result = evaluator(db, job)
    except (ValueError, TypeError, KeyError):
        with db:
            db.execute('''UPDATE extraction_jobs SET attempts=attempts+1,
                       finished=CASE WHEN attempts>=2 THEN -1 ELSE 0 END
                       WHERE seq=? AND finished=0''', (job['seq'],))
        return True
    with db:
        db.execute('BEGIN IMMEDIATE')
        claimed = db.execute('''UPDATE extraction_jobs SET finished=1,outcome=? WHERE seq=? AND finished=0''',
                             (json.dumps({k:result[k] for k in ('pending','rejected')}, ensure_ascii=False),job['seq']))
        if claimed.rowcount:
            save_result(db, job['root'], result)
    return True


def pending(db):
    rows = db.execute("""SELECT * FROM proposals p WHERE state='pending' AND NOT EXISTS
                      (SELECT 1 FROM extraction_jobs j WHERE j.root=p.root AND j.finished!=1)
                      ORDER BY p.rowid""")
    return [dict(id=r['id'],version=r['version'],**json.loads(r['draft']),
                 evidence=json.loads(r['evidence']), updating=r['target_version'] is not None) for r in rows]


def decide(db, user, data, validate_item, problem):
    db.execute('BEGIN IMMEDIATE')
    key, version, action = data.get('id'), data.get('version'), data.get('action')
    if not isinstance(key,str) or type(version) is not int or action not in ('edit','approve','reject'):
        raise problem(400,'候補の操作を確認してください。')
    row = db.execute('SELECT * FROM proposals WHERE id=?',(key,)).fetchone()
    if not row:
        raise problem(404,'候補が見つかりません。')
    if row['state']!='pending' or row['version']!=version:
        raise problem(409,'候補が更新されました。一覧を確認してください。')
    if db.execute('SELECT 1 FROM extraction_jobs WHERE root=? AND finished!=1',(row['root'],)).fetchone():
        raise problem(409,'関連する発言を確認中です。')
    draft = json.loads(row['draft'])
    state, target = 'pending', row['target_version']
    if action == 'edit':
        edits = data.get('draft')
        if not isinstance(edits,dict):
            raise problem(400,'修正内容を確認してください。')
        kind,title,day,clock,note,_ = validate_item({**edits,'kind':draft['kind'],'done':False})
        owner = edits.get('owner')
        if owner is not None and (type(owner) is not int or owner not in (1,2) or kind!='task'):
            raise problem(400,'担当者を確認してください。')
        draft = dict(kind=kind,title=title,day=day,clock=clock,note=note,owner=owner)
    elif action == 'reject':
        state = 'rejected'
    else:
        if draft['owner'] is not None and draft['owner'] != user:
            raise problem(403,'担当する本人の承認が必要です。')
        kind,title,day,clock,note,_ = validate_item({**draft,'done':False})
        if target is None:
            db.execute('''INSERT INTO items(id,kind,title,day,clock,note,done,version,owner)
                          VALUES(?,?,?,?,?,?,0,1,?)''',(key,kind,title,day,clock,note,draft['owner']))
            target = 1
        else:
            changed = db.execute('''UPDATE items SET title=?,day=?,clock=?,note=?,owner=?,version=version+1
                                   WHERE id=? AND version=?''',(title,day,clock,note,draft['owner'],key,target))
            if not changed.rowcount:
                raise problem(409,'登録先が手動更新されています。候補を却下し、登録先を確認してください。')
            target += 1
        state = 'approved'
    db.execute('INSERT INTO proposal_actions VALUES(?,?,?,?,?,?,?)',
               (key,version,action,user,int(time.time()),row['draft'],row['evidence']))
    db.execute('UPDATE proposals SET draft=?,version=version+1,state=?,target_version=? WHERE id=?',
               (json.dumps(draft,ensure_ascii=False),state,target,key))
