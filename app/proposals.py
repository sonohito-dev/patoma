"""Durable extraction jobs, fixed trial outputs, and human-reviewed candidates."""
import json
import sqlite3
import time
import uuid

from . import evidence, routing


# These are recorded inputs and outputs, not a general-purpose extractor.
FIXED_OUTPUTS = {
    '明日10時に読書会。': ('読書会',),
    '私が明日までにりんごを買う。': ('りんご購入',),
    '明日10時に読書会。私が明日までにりんごを買う。': ('読書会', 'りんご購入'),
    '明日10時に予約。': ('予約',),
}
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
        version = 1
    if version in (1,2):
        migrate_cases(db,version)
        db.execute('PRAGMA user_version=3')
    elif version != 3:
        raise ValueError('未対応のDBバージョンです。')


def turn(row):
    return (row['id'], 'A' if row['user_id'] == 1 else 'B', row['body'], routing.local_day(row['created']))


def migrate_cases(db, version):
    jobs = db.execute('SELECT * FROM extraction_jobs ORDER BY seq').fetchall()
    if version==2:
        db.execute('DROP TABLE uncertain_targets')
        db.execute('DROP TABLE source_cases')
    else:
        db.execute("ALTER TABLE proposals ADD COLUMN overrides TEXT NOT NULL DEFAULT '{}'")
        db.execute('ALTER TABLE proposals ADD COLUMN anchor INTEGER')
        db.execute("ALTER TABLE proposals ADD COLUMN verification TEXT NOT NULL DEFAULT 'held'")
        db.execute('CREATE UNIQUE INDEX proposal_case ON proposals(root,anchor)')
    db.execute("UPDATE proposals SET anchor=NULL,verification='held',version=version+1")
    db.execute('DROP TABLE extraction_jobs')
    db.execute("""CREATE TABLE extraction_jobs(
        seq INTEGER PRIMARY KEY,message TEXT NOT NULL REFERENCES messages(id),part INTEGER NOT NULL,
        root TEXT NOT NULL REFERENCES messages(id),anchor INTEGER,body TEXT NOT NULL,operation TEXT NOT NULL,
        unresolved INTEGER NOT NULL DEFAULT 0,finished INTEGER NOT NULL DEFAULT 0,attempts INTEGER NOT NULL DEFAULT 0,
        outcome TEXT,last_error TEXT,generation INTEGER NOT NULL DEFAULT 0,legacy_outcome TEXT,
        clarifies INTEGER REFERENCES extraction_jobs(seq),confirmed INTEGER NOT NULL DEFAULT 0,
        UNIQUE(message,part))""")
    db.execute('CREATE INDEX extraction_next ON extraction_jobs(finished,seq)')
    db.execute('CREATE INDEX extraction_episode ON extraction_jobs(root,seq)')
    db.execute("""CREATE TABLE source_cases(root TEXT REFERENCES messages(id),anchor INTEGER,
               quote TEXT NOT NULL,title TEXT NOT NULL,object TEXT NOT NULL,day TEXT,clock TEXT,
               PRIMARY KEY(root,anchor))""")
    db.execute("""CREATE TABLE uncertain_targets(seq INTEGER REFERENCES extraction_jobs(seq),
               root TEXT,anchor INTEGER,PRIMARY KEY(seq,root,anchor))""")
    db.execute('CREATE INDEX uncertain_case ON uncertain_targets(root,anchor)')
    for job in jobs:
        body = db.execute('SELECT body FROM messages WHERE id=?',(job['message'],)).fetchone()[0]
        enqueue(db,job['message'],body)
        reason = job['last_error'] if version==2 else None
        legacy = job['outcome'] or (job['legacy_outcome'] if version==2 else None)
        db.execute("""UPDATE extraction_jobs SET finished=?,attempts=?,last_error=?,legacy_outcome=?
                   WHERE message=?""",(-1 if job['finished']==-1 else 0,job['attempts'],
                   reason or ('legacy_failure' if job['finished']==-1 else None),legacy,job['message']))
    mappings = {}
    unmapped_roots = set()
    for row in db.execute('SELECT * FROM proposals').fetchall():
        proof = json.loads(row['evidence'])
        cases = db.execute('SELECT anchor FROM source_cases WHERE root=? AND quote=?',
                           (row['root'],proof[0]['quote'] if proof else '')).fetchall()
        historical = db.execute('SELECT evidence FROM proposal_actions WHERE proposal=?',(row['id'],))
        history = [json.loads(entry['evidence']) for entry in historical]
        if (len(cases) == 1 and proof[0]['message'] == row['root']
                and all(h and h[0] == proof[0] for h in history)):
            anchor = cases[0]['anchor']
            mappings.setdefault((row['root'],anchor),[]).append(row)
        else:
            unmapped_roots.add(row['root'])
        draft, suggested = json.loads(row['draft']), json.loads(row['suggested'])
        overrides = edited_fields(draft, suggested)
        if version==1:
            db.execute('UPDATE proposals SET overrides=? WHERE id=?',(json.dumps(overrides),row['id']))

    unmapped_roots.update(root for (root,_), rows in mappings.items() if len(rows)>1)
    for (root,anchor), rows in mappings.items():
        if root not in unmapped_roots:
            db.execute('UPDATE proposals SET anchor=? WHERE id=?',(anchor,rows[0]['id']))


def enqueue(db, message, body):
    row = db.execute('SELECT * FROM messages WHERE id=?',(message,)).fetchone()
    sid,speaker,_,today = turn(row)
    prior = db.execute('SELECT message FROM extraction_jobs ORDER BY seq DESC LIMIT 1').fetchone()
    previous = routing.prior_scope(db,prior[0]) if prior else set()
    clauses = list(routing.CLAUSE.finditer(body))
    sources = []
    edits = []
    anchors = set()
    for match in clauses:
        quote = match[1].strip()
        if evidence.EDIT.search(quote):
            edits.append(match)
        else:
            sources.append(quote + (match[2] if match[2] in ('？','?') else '。'))
            fact = evidence.base_fact((sid,speaker,quote),today)
            if fact and match[2] not in ('？','?'):
                db.execute('INSERT INTO source_cases VALUES(?,?,?,?,?,?,?)',
                           (sid,match.start(),quote,fact.title,fact.obj,fact.date,fact.time))
                anchors.add((sid,match.start()))
    if sources or not edits:
        db.execute("""INSERT INTO extraction_jobs(message,part,root,body,operation)
                   VALUES(?,-1,?,?,'')""",(sid,sid,''.join(sources)))
    for match in edits:
        quote = match[1].strip()
        local = {key for key in anchors if key[1] < match.start()}
        ref,target,possible = routing.route_clause(db,quote,today,previous,local,match[2] in ('？','?'),prior[0] if prior else None)
        root,anchor = target or (sid,None)
        clarifies = None
        if target and ref.exclusive and prior:
            # An immediate, same-speaker, exclusive restatement of the same operation.
            candidates = db.execute("""SELECT j.seq,m.created FROM uncertain_targets u JOIN extraction_jobs j
                ON j.seq=u.seq JOIN messages m ON m.id=j.message WHERE j.message=? AND
                m.user_id=? AND j.operation=? AND u.root=? AND u.anchor=?""",
                (prior[0],row['user_id'],ref.operation,root,anchor)).fetchall()
            if (len(candidates)==1 and len(edits)==1 and
                    (not evidence.DATE.search(ref.operation) or
                     routing.local_day(candidates[0]['created'])==today)):
                clarifies = candidates[0][0]
        seq = db.execute("""INSERT INTO extraction_jobs(message,part,root,anchor,body,operation,
                         unresolved,clarifies) VALUES(?,?,?,?,?,?,?,?)""",
                         (sid,match.start(),root,anchor,quote,ref.operation,int(not target),clarifies)).lastrowid
        db.executemany('INSERT INTO uncertain_targets VALUES(?,?,?)',[(seq,*key) for key in possible])
        db.executemany('UPDATE proposals SET version=version+1 WHERE root=? AND anchor=?',possible)


def fixed_response(body):
    if body in FIXED_OUTPUTS:
        titles = FIXED_OUTPUTS[body]
    else:
        titles = [title for m in routing.CLAUSE.finditer(body) for title in FIXED_OUTPUTS.get(m.group(),())]
    return json.dumps([dict(title=t) for t in titles],ensure_ascii=False)


def evaluate(db, job, adapter=fixed_response):
    if job['unresolved']:
        return dict(items=[], pending=[dict(reason='edit_target')], rejected=[])
    source = db.execute("""SELECT m.id,m.user_id,m.created,j.body FROM extraction_jobs j
                        JOIN messages m ON m.id=j.message WHERE j.message=? AND j.part=-1""",
                        (job['root'],)).fetchone()
    raw = json.loads(adapter(source['body']))
    if not isinstance(raw, list):
        raise ValueError('schema')
    for item in raw:
        if not isinstance(item, dict) or set(item) != {'title'}:
            raise ValueError('schema')
        if not isinstance(item['title'], str) or not item['title'].strip():
            raise ValueError('schema')
    facts = evidence.facts_in([turn(source)])
    if job['anchor'] is None:
        return evidence.match_facts(facts,raw)
    quote = db.execute('SELECT quote FROM source_cases WHERE root=? AND anchor=?',
                       (job['root'],job['anchor'])).fetchone()[0]
    selected = [fact for fact in facts if fact.evidence[0][2]==quote]
    if len(selected)!=1:
        return dict(items=[],pending=[dict(reason='source_ambiguous')],rejected=[])
    fact, = selected
    revisions = db.execute("""SELECT j.message,j.body,j.operation,m.user_id,m.created
                            FROM extraction_jobs j JOIN messages m ON m.id=j.message
                            WHERE j.root=? AND j.anchor=? AND j.seq<=? ORDER BY j.seq""",
                            (job['root'],job['anchor'],job['seq']))
    for revision in revisions:
        sid = revision['message']
        speaker = 'A' if revision['user_id']==1 else 'B'
        # Parse the verified operation, retain the literal source clause in the evidence.
        proof = (sid,speaker,revision['operation'])
        evidence.revise(selected,proof,False,routing.local_day(revision['created']))
        if proof not in fact.evidence:
            fact.issues.add('unverified_revision')
        else:
            fact.evidence[fact.evidence.index(proof)] = (sid,speaker,revision['body'])
    result = evidence.match_facts(selected,raw)
    if not result['items'] and not result['pending'] and not any(
            entry.get('reason')=='cancelled' for entry in result['rejected']):
        result['pending'].append(dict(reason='missing_target'))
    return result


def edited_fields(draft, suggested):
    return {key: dict(value=value, source=suggested[key]) for key,value in draft.items()
            if value != suggested[key]}


def save_result(db, job, result):
    root = job['root']
    cases = db.execute('SELECT * FROM source_cases WHERE root=?',(root,)).fetchall()
    valid = {}
    for item in result['items']:
        sid, _, quote = item['evidence'][0]
        matches = [c for c in cases if c['quote']==quote and sid==root]
        if len(matches)==1:
            valid[matches[0]['anchor']] = item
    for case in cases:
        anchor = case['anchor']
        if job['anchor'] is not None and anchor != job['anchor']:
            continue
        old = db.execute('SELECT * FROM proposals WHERE root=? AND anchor=?',(root,anchor)).fetchone()
        item = valid.get(anchor)
        if item is None:
            if old and old['state'] != 'rejected' and not any(
                    entry.get('evidence') and entry['evidence'][0][2] == case['quote']
                    for entry in result['pending'] + result['rejected']):
                result['pending'].append(dict(reason='missing_source',anchor=anchor))
            if old and old['state']!='rejected' and old['verification']!='held':
                db.execute("UPDATE proposals SET verification='held',version=version+1 WHERE id=?", (old['id'],))
            continue
        suggested = dict(title=item['title'], kind=item['kind'], day=item['date'] or '',
                         clock=item['time'] or '', note='', owner={'A':1,'B':2}.get(item['owner']))
        proof = json.dumps([dict(message=sid,user_id=1 if who=='A' else 2,quote=q)
                            for sid,who,q in item['evidence']], ensure_ascii=False)
        encoded = json.dumps(suggested,ensure_ascii=False)
        if not old:
            # A legacy candidate without a unique source may own this case.
            if db.execute('SELECT 1 FROM proposals WHERE root=? AND anchor IS NULL',(root,)).fetchone():
                continue
            db.execute("""INSERT INTO proposals(id,root,slot,anchor,state,verification,version,
                       suggested,draft,evidence) SELECT ?,?,coalesce(max(slot)+1,0),?,'pending',
                       'verified',1,?,?,? FROM proposals WHERE root=?""",
                       (str(uuid.uuid4()),root,anchor,encoded,encoded,proof,root))
            continue
        if old['state'] == 'rejected':
            continue
        draft = suggested.copy()
        verification = 'verified'
        for key, edit in json.loads(old['overrides']).items():
            draft[key] = edit['value']
            if suggested[key] not in (edit['source'], edit['value']):
                verification = 'held'
                result['pending'].append(dict(reason='edit_conflict',anchor=anchor))
        if (old['suggested'],old['evidence'],old['verification']) == (encoded,proof,verification):
            continue
        approved = db.execute("""SELECT draft FROM proposal_actions WHERE proposal=?
                                  AND action='approve' ORDER BY version DESC LIMIT 1""",(old['id'],)).fetchone()
        state = 'approved' if approved and json.loads(approved['draft'])==draft else 'pending'
        db.execute("""UPDATE proposals SET state=?,verification=?,version=version+1,
                   suggested=?,draft=?,evidence=? WHERE id=?""",
                   (state,verification,encoded,json.dumps(draft,ensure_ascii=False),proof,old['id']))


def recover(db, seq):
    """Schedule ordered revalidation, including subsequent revisions of this case."""
    with db:
        db.execute('BEGIN IMMEDIATE')
        job = db.execute('SELECT * FROM extraction_jobs WHERE seq=? AND finished=-1',(seq,)).fetchone()
        if not job:
            return False
        db.execute("""UPDATE extraction_jobs SET finished=0,attempts=0,generation=generation+1,
                   confirmed=0,outcome=NULL WHERE seq=? OR (unresolved=0 AND ?=0 AND root=?
                   AND seq>? AND (? IS NULL OR anchor=?))""",
                   (seq,job['unresolved'],job['root'],seq,job['anchor'],job['anchor']))
        return True


def failure_reason(exc):
    for kind, code in ((sqlite3.IntegrityError, 'storage_constraint'),
                       (json.JSONDecodeError, 'invalid_json'),
                       (TimeoutError, 'timeout'), (OSError, 'unavailable'),
                       ((ValueError, KeyError, TypeError), 'invalid_response')):
        if isinstance(exc, kind):
            return code
    return 'evaluation_error'


def process_one(db, evaluator=evaluate):
    job = db.execute("""SELECT * FROM extraction_jobs j WHERE finished=0 AND NOT EXISTS
                     (SELECT 1 FROM extraction_jobs earlier WHERE earlier.root=j.root
                      AND earlier.seq<j.seq AND earlier.finished!=1 AND earlier.unresolved=0 AND j.unresolved=0 AND
                      (earlier.anchor IS NULL OR j.anchor IS NULL OR earlier.anchor=j.anchor))
                     ORDER BY seq LIMIT 1""").fetchone()
    if not job:
        return False
    claim = (job['seq'],job['generation'],job['attempts'])
    guard = ' WHERE seq=? AND generation=? AND attempts=? AND finished=0'
    try:
        result = evaluator(db, job)
        with db:
            db.execute('BEGIN IMMEDIATE')
            changed = db.execute('UPDATE extraction_jobs SET finished=1'+guard,claim)
            if changed.rowcount:
                if not job['unresolved']:
                    save_result(db,job,result)
                confirmed = not job['unresolved'] and (bool(result['items']) or any(
                    item.get('reason')=='cancelled' and not item.get('issues') for item in result['rejected']))
                confirmed = confirmed and not result['pending']
                held = db.execute("""SELECT 1 FROM proposals WHERE root=? AND verification='held' AND state!='rejected'
                                  AND (? IS NULL OR anchor=?)""",
                                  (job['root'],job['anchor'],job['anchor'])).fetchone()
                status = 'evaluated' if result['items'] or result['rejected'] else 'empty'
                if held or result['pending']:
                    status = 'held'
                outcome = dict(status=status,pending=result['pending'],rejected=result['rejected'])
                db.execute('UPDATE extraction_jobs SET outcome=?,confirmed=? WHERE seq=?',
                           (json.dumps(outcome,ensure_ascii=False),int(confirmed),job['seq']))
    except Exception as exc:
        if isinstance(exc,sqlite3.DatabaseError) and not isinstance(exc,sqlite3.IntegrityError):
            raise
        reason = failure_reason(exc)
        with db:
            changed = db.execute("""UPDATE extraction_jobs SET last_error=?,attempts=attempts+1,
                                 finished=CASE WHEN attempts>=2 THEN -1 ELSE 0 END"""+guard,(reason,*claim))
            if changed.rowcount and job['attempts']>=2 and not job['unresolved']:
                db.execute("""UPDATE proposals SET verification='held',version=version+1
                           WHERE root=? AND (? IS NULL OR anchor=?)""",(job['root'],job['anchor'],job['anchor']))
    return True


AVAILABLE = """verification='verified' AND state='pending' AND NOT EXISTS
    (SELECT 1 FROM extraction_jobs j WHERE j.root=p.root AND j.unresolved=0 AND j.finished!=1
     AND (j.anchor IS NULL OR j.anchor=p.anchor)) AND NOT EXISTS
    (SELECT 1 FROM uncertain_targets u WHERE u.root=p.root AND u.anchor=p.anchor AND NOT EXISTS
     (SELECT 1 FROM extraction_jobs c WHERE c.clarifies=u.seq AND c.finished=1 AND c.confirmed=1
      AND EXISTS (SELECT 1 FROM extraction_jobs original WHERE original.seq=u.seq AND original.finished=1)))"""


def pending(db):
    rows = db.execute('SELECT * FROM proposals p WHERE '+AVAILABLE+' ORDER BY p.rowid')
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
    if row['version']!=version or not db.execute('SELECT 1 FROM proposals p WHERE id=? AND '+AVAILABLE,(key,)).fetchone():
        raise problem(409,'候補または根拠が更新されました。一覧を確認してください。')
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
        suggested = json.loads(row['suggested'])
        overrides = edited_fields(draft, suggested)
        db.execute('UPDATE proposals SET overrides=? WHERE id=?',(json.dumps(overrides),key))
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
                                   WHERE id=? AND version=? AND kind=?''',(title,day,clock,note,draft['owner'],key,target,kind))
            if not changed.rowcount:
                raise problem(409,'登録先が手動更新されています。候補を却下し、登録先を確認してください。')
            target += 1
        state = 'approved'
    db.execute('INSERT INTO proposal_actions VALUES(?,?,?,?,?,?,?)',
               (key,version,action,user,int(time.time()),row['draft'],row['evidence']))
    db.execute('UPDATE proposals SET draft=?,version=version+1,state=?,target_version=? WHERE id=?',
               (json.dumps(draft,ensure_ascii=False),state,target,key))
