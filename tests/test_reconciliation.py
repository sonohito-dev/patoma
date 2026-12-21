"""Synthetic source reconciliation, migration and recovery without a model service."""
from contextlib import closing
import json
import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from app import proposals as p, server, worker

EVENT = '明日10時に読書会。'
TASK = '私が明日までにりんごを買う。'
BOTH = EVENT + TASK


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.db = server.connection(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript(server.SCHEMA)
        with self.db:
            self.db.executemany("INSERT INTO users VALUES(?,?,X'00',X'00',0,0)", [(1,'A'),(2,'B')])
        with self.db:
            p.migrate(self.db)

    def send(self, body, user=1):
        key = str(1 + self.db.execute('SELECT count(*) FROM messages').fetchone()[0])
        with self.db:
            self.db.execute('INSERT INTO messages VALUES(?,?,?,?)',(key,user,body,1800000000))
            p.enqueue(self.db,key,body)
        return key

    def decide(self, row, action, **edits):
        with self.db:
            p.decide(self.db,1,dict(id=row['id'],version=row['version'],action=action,
                                    draft={**row,**edits}),server.item_values,server.Problem)

    def rows(self):
        return {q['kind']:q for q in p.pending(self.db)}

    def job(self, message):
        return self.db.execute('SELECT * FROM extraction_jobs WHERE message=?',(message,)).fetchone()

    def run_job(self, adapter=None):
        if adapter is None:
            return p.process_one(self.db)
        return p.process_one(self.db,lambda db,j:p.evaluate(db,j,adapter))

    def replay(self, root, titles):
        # A second evaluation of the same immutable source, using a new fixed response.
        with self.db:
            self.db.execute('UPDATE extraction_jobs SET finished=0 WHERE message=?',(root,))
        self.assertTrue(self.run_job(lambda _:json.dumps([dict(title=t) for t in titles])))

    def test_order_omissions_duplicates_and_edits(self):
        base = self.send(BOTH)
        self.run_job()
        initial = self.rows()
        self.decide(initial['task'],'edit', title='買物メモ')
        self.decide(initial['event'],'reject')
        self.replay(base,['りんご購入','読書会','りんご購入'])
        task, = self.rows().values()
        self.assertEqual((task['id'],task['title']),(initial['task']['id'],'買物メモ'))
        self.replay(base,['読書会'])
        self.assertFalse(self.rows())
        with self.assertRaises(server.Problem):
            self.decide(task,'approve')
        self.replay(base,[])
        self.replay(base,['読書会','読書会','りんご購入'])
        self.assertEqual(self.rows()['task']['id'],task['id'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM proposals').fetchone()[0],2)
        self.assertEqual(self.db.execute('SELECT count(*) FROM proposal_actions').fetchone()[0],2)

    def test_named_across_topics_and_ambiguous_same_name(self):
        root = self.send(EVENT)
        self.send(TASK)
        revision = self.send('読書会は11時に変更。')
        self.assertEqual(self.job(revision)['root'],root)
        while self.run_job():
            pass
        self.assertEqual(self.rows()['event']['clock'],'11:00')
        self.send(EVENT,2)
        ambiguous = self.send('読書会は12時に変更。')
        self.assertEqual(self.job(ambiguous)['unresolved'],1)
        while self.run_job():
            pass
        self.assertEqual(list(self.rows()),['task'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM uncertain_targets').fetchone()[0],2)
        implicit = self.send('時刻は13時に変更。')
        self.assertEqual(self.job(implicit)['root'],implicit)
        self.assertEqual(self.job(implicit)['unresolved'],1)

    def test_fail_recover_and_followup_in_order(self):
        self.send(BOTH)
        self.run_job()
        original = self.rows()
        self.decide(original['event'],'approve')
        bad = self.send('読書会は11時に変更。')
        later = self.send('読書会は12時に変更。')
        self.send('別の話題。')
        def offline(_):
            raise ConnectionRefusedError
        for _ in range(3):
            self.assertTrue(self.run_job(offline))
        self.assertEqual((self.job(bad)['finished'],self.job(bad)['last_error']),(-1,'unavailable'))
        self.assertTrue(self.run_job())
        self.assertFalse(self.run_job())
        self.assertEqual(self.job(later)['finished'],0)
        self.decide(self.rows()['task'],'approve')
        self.assertEqual(self.db.execute("SELECT clock FROM items WHERE kind='event'").fetchone()[0],'10:00')
        seq = self.job(bad)['seq']
        self.assertTrue(p.recover(self.db,seq))
        self.assertFalse(p.recover(self.db,seq))
        self.run_job()
        self.assertFalse(self.rows())
        self.run_job()
        current = self.rows()['event']
        self.assertEqual((current['id'],current['clock']),(original['event']['id'],'12:00'))
        self.assertEqual([x['message'] for x in current['evidence']],['1',bad,later])
        self.decide(current,'approve')
        self.assertEqual(self.db.execute('SELECT count(*) FROM items').fetchone()[0],2)
        self.assertEqual(self.db.execute('SELECT count(*) FROM proposal_actions').fetchone()[0],3)

    def test_error_classification_empty_and_held(self):
        for response, reason in [('{','invalid_json'),('{}','invalid_response'),
                                 ('[{"title":null}]','invalid_response'),
                                 ('[{"title":"読書会","extra":1}]','invalid_response'),
                                 (TimeoutError,'timeout'),(IndexError,'evaluation_error')]:
            message = self.send(EVENT)
            def adapter(_):
                if isinstance(response,type):
                    raise response
                return response
            for attempt in range(1,4):
                self.run_job(adapter)
                job = self.job(message)
                self.assertEqual((job['attempts'],job['last_error']),(attempt,reason))
            self.assertEqual(job['finished'],-1)
        for body,status in [('こんにちは。','empty'),('明日10時に予約。','held')]:
            message = self.send(body)
            self.run_job()
            job = self.job(message)
            self.assertEqual((job['finished'],json.loads(job['outcome'])['status']),(1,status))

    def test_approval_and_cancellation_are_separate(self):
        base = self.send(EVENT)
        self.run_job()
        event = self.rows()['event']
        self.decide(event,'approve')
        self.send('読書会は中止しない。')
        self.run_job()
        self.assertFalse(self.rows())
        self.replay(base,[])
        self.replay(base,['読書会'])
        self.assertFalse(self.rows())
        self.send('読書会は中止。')
        self.run_job()
        self.assertEqual(tuple(self.db.execute('SELECT state,verification FROM proposals').fetchone()),
                         ('approved','held'))
        self.assertEqual(tuple(self.db.execute('SELECT id,version FROM items').fetchone()),(event['id'],1))
        self.assertEqual(self.db.execute('SELECT count(*) FROM proposal_actions').fetchone()[0],1)

    def test_target_kind_guard(self):
        self.send(EVENT)
        self.run_job()
        self.decide(self.rows()['event'],'approve')
        self.send('読書会は11時に変更。')
        self.run_job()
        with self.db:
            self.db.execute("UPDATE items SET kind='task'")
        with self.assertRaises(server.Problem) as ex:
            self.decide(self.rows()['event'],'approve')
        self.assertEqual(ex.exception.status,409)
        self.assertEqual(self.db.execute('SELECT version FROM items').fetchone()[0],1)

    def test_partial_write_and_rollback(self):
        message = self.send(BOTH)
        with self.db:
            self.db.execute("""CREATE TRIGGER fail_second BEFORE INSERT ON proposals
                            WHEN (SELECT count(*) FROM proposals)>0
                            BEGIN SELECT raise(ABORT,'synthetic'); END""")
        self.run_job()
        self.assertEqual(self.job(message)['last_error'],'storage_constraint')
        self.assertEqual(self.db.execute('SELECT count(*) FROM proposals').fetchone()[0],0)
        with self.db:
            self.db.execute('DROP TRIGGER fail_second')
        self.run_job()
        self.assertEqual(len(self.rows()),2)

    def test_writer_contention_releases_without_charging_job(self):
        self.send(EVENT)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'trial.db'
            with closing(server.connection(path)) as db, closing(server.connection(path)) as other:
                self.db.backup(db)
                db.execute('PRAGMA busy_timeout=0')
                other.execute('BEGIN IMMEDIATE')
                waits = []
                def release(delay):
                    waits.append(delay)
                    other.rollback()
                def once(conn):
                    if not p.process_one(conn):
                        raise KeyboardInterrupt
                    return True
                with self.assertRaises(KeyboardInterrupt):
                    worker.run(db,once,release)
                self.assertEqual(len(waits),1)
                self.assertEqual(tuple(db.execute('SELECT attempts,finished FROM extraction_jobs').fetchone()),(0,1))

    def test_recovered_empty_response_keeps_old_candidate_frozen(self):
        self.send(EVENT)
        self.run_job()
        stale = self.rows()['event']
        message = self.send('時刻は11時に変更。')
        for _ in range(3):
            self.run_job(lambda _: '{')
        self.assertFalse(self.rows())
        self.assertTrue(p.recover(self.db,self.job(message)['seq']))
        self.run_job(lambda _: '[]')
        self.assertEqual(json.loads(self.job(message)['outcome'])['status'],'held')
        with self.assertRaises(server.Problem) as ex:
            self.decide(stale,'approve')
        self.assertEqual(ex.exception.status,409)
        self.assertFalse(self.rows())
        self.assertEqual(self.db.execute('SELECT count(*) FROM items').fetchone()[0],0)

    def test_same_clause_twice_is_not_an_identity(self):
        base = self.send(EVENT + EVENT)
        self.replay(base,['読書会','読書会'])
        self.assertFalse(self.rows())
        self.assertEqual(json.loads(self.job(base)['outcome'])['status'],'held')
        self.assertEqual(self.db.execute('SELECT count(*) FROM source_cases').fetchone()[0],2)

    def test_v1_migration_preserves_decisions_and_drafts(self):
        with closing(server.connection(':memory:')) as old:
            old.executescript(server.SCHEMA)
            old.execute('ALTER TABLE items ADD COLUMN owner INTEGER REFERENCES users(id)')
            for sql in p.TABLES:
                old.execute(sql)
            old.execute('PRAGMA user_version=1')
            with old:
                old.execute("INSERT INTO users VALUES(1,'A',X'00',X'00',0,0)")
                old.execute("INSERT INTO messages VALUES('m',1,?,1800000000)",(BOTH,))
                old.execute("INSERT INTO extraction_jobs VALUES(1,'m','m',1,0,'{}')")
                for slot,kind,quote,state in [(0,'event',EVENT,'approved'),(1,'task',TASK,'rejected')]:
                    item = dict(title='読書会' if slot==0 else 'りんごを買う',kind=kind,
                                day='2027-01-16',clock='' if slot else '10:00',note='',owner=1 if slot else None)
                    draft = {**item,'note':'手修正'}
                    proof = json.dumps([dict(message='m',user_id=1,quote=quote.rstrip('。'))])
                    key = 'existing-'+kind
                    old.execute('INSERT INTO proposals VALUES(?,?,?,?,?,?,?,?,?)',
                                (key,'m',slot,state,2,json.dumps(item),json.dumps(draft),proof,None if slot else 1))
                    old.execute('INSERT INTO proposal_actions VALUES(?,1,?,1,1,?,?)',
                                (key,'reject' if slot else 'approve',json.dumps(draft),proof))
                    if not slot:
                        old.execute('INSERT INTO items VALUES(?,?,?,?,?,?,0,1,NULL)',
                                    (key,kind,draft['title'],draft['day'],draft['clock'],draft['note']))
            history = [tuple(r) for r in old.execute('SELECT * FROM proposal_actions')]
            with old:
                p.migrate(old)
            self.assertFalse(p.pending(old))
            self.assertTrue(p.process_one(old))
            with old:
                p.migrate(old)
            self.assertEqual([tuple(r) for r in old.execute('SELECT * FROM proposal_actions')],history)
            self.assertEqual(tuple(old.execute('SELECT id,version,note FROM items').fetchone()),
                             ('existing-event',1,'手修正'))
            rows = old.execute('SELECT id,state,draft,anchor FROM proposals ORDER BY slot').fetchall()
            self.assertEqual([(r['id'],r['state']) for r in rows],
                             [('existing-event','approved'),('existing-task','rejected')])
            self.assertTrue(all(json.loads(r['draft'])['note']=='手修正' and r['anchor'] is not None for r in rows))
            self.assertEqual(old.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_new_source_conflicting_with_manual_time_stays_held(self):
        self.send(EVENT)
        self.run_job()
        self.decide(self.rows()['event'],'edit',clock='10:30')
        self.decide(self.rows()['event'],'approve')
        msg = self.send('読書会は11時に変更。')
        self.run_job()
        self.assertFalse(self.rows())
        self.assertIn('edit_conflict',[r['reason'] for r in json.loads(self.job(msg)['outcome'])['pending']])
        self.assertEqual(tuple(self.db.execute('SELECT clock,version FROM items').fetchone()),('10:30',1))
        self.send('読書会は10時30分に変更。')
        self.run_job()
        self.assertEqual(tuple(self.db.execute('SELECT state,verification FROM proposals').fetchone()),
                         ('approved','verified'))
        self.assertFalse(self.rows())

    def test_result_computed_before_recovery_cannot_commit_after_it(self):
        base = self.send(EVENT)
        def stale(conn, job):
            result = p.evaluate(conn,job)
            for _ in range(3):
                self.run_job(lambda _:'{')
            self.assertTrue(p.recover(conn,job['seq']))
            return result
        self.assertTrue(p.process_one(self.db,stale))
        self.assertEqual((self.job(base)['finished'],self.job(base)['generation']),(0,1))
        self.assertFalse(self.rows())
        self.run_job()
        self.assertEqual(len(self.rows()),1)

    def drain(self, adapter=None):
        while self.run_job(adapter):
            pass

    def assert_frozen(self, candidate):
        self.assertNotIn(candidate['id'],[r['id'] for r in p.pending(self.db)])
        # Check the current version too, so an old version alone cannot explain 409.
        version = self.db.execute('SELECT version FROM proposals WHERE id=?',(candidate['id'],)).fetchone()[0]
        with self.assertRaises(server.Problem) as ex:
            self.decide({**candidate,'version':version},'approve')
        self.assertEqual(ex.exception.status,409)

    def check_mixed_homonyms(self, mixed):
        self.send(EVENT)
        self.drain()
        old = self.rows()['event']
        self.decide(old,'approve')
        self.send(TASK)
        self.drain()
        message = self.send(mixed)
        self.drain(lambda _:json.dumps([dict(title='読書会'),dict(title='りんご購入')]))
        new, = p.pending(self.db)
        self.assertEqual(new['evidence'][0]['message'],message)
        self.assertNotEqual(new['id'],old['id'])
        self.send('読書会は11時に変更。')
        self.drain()
        self.assert_frozen(new)
        self.assert_frozen(old)
        self.assertEqual(tuple(self.db.execute('SELECT id,clock,version FROM items').fetchone()),
                         (old['id'],'10:00',1))
        self.assertEqual(self.db.execute('SELECT count(*) FROM proposal_actions').fetchone()[0],1)

    def test_mixed_new_then_cancel(self):
        self.check_mixed_homonyms('明後日10時に読書会。りんごは中止。')

    def test_mixed_cancel_then_new(self):
        self.check_mixed_homonyms('りんごは中止。明後日10時に読書会。')

    def test_plural_hold_preserves_independent_new_case(self):
        self.send(BOTH)
        self.drain()
        original = p.pending(self.db)
        mixed = self.send('両方とも中止。明日9時に観察会。')
        for candidate in original:
            self.assert_frozen(candidate)
        self.drain(lambda _:json.dumps([dict(title='観察会')]))
        new, = p.pending(self.db)
        self.assertEqual((new['title'],new['evidence'][0]['message']),('観察会',mixed))
        self.decide(new,'approve')
        for candidate in original:
            self.assert_frozen(candidate)
        self.assertEqual(self.db.execute('SELECT count(*) FROM items').fetchone()[0],1)

    def test_named_date_and_verified_exclusive_clarification(self):
        root = self.send(EVENT)
        other = self.send('明後日10時に読書会。')
        adapter = lambda _:json.dumps([dict(title='読書会')])
        self.drain(adapter)
        candidates = {r['evidence'][0]['message']:r for r in p.pending(self.db)}
        self.send('明後日の読書会は13時に変更。')
        self.drain(adapter)
        self.assertEqual({r['id']:r['clock'] for r in p.pending(self.db)},
                         {candidates[root]['id']:'10:00', candidates[other]['id']:'13:00'})
        self.send('読書会は12時に変更。')
        self.drain(adapter)
        self.assertFalse(p.pending(self.db))
        clarification = self.send('訂正、明日の読書会だけを12時に変更。')
        for _ in range(3):
            self.run_job(lambda _:'{')
        self.assertFalse(p.pending(self.db))
        self.assertTrue(p.recover(self.db,self.job(clarification)['seq']))
        self.drain(adapter)
        visible = {r['id']:r for r in p.pending(self.db)}
        chosen = visible[candidates[root]['id']]
        self.assertEqual((chosen['clock'],chosen['evidence'][-1]['quote']),
                         ('12:00','訂正、明日の読書会だけを12時に変更'))
        self.assertEqual(visible[candidates[other]['id']]['clock'],'13:00')
        self.decide(chosen,'approve')
        self.assertEqual(self.db.execute('SELECT count(*) FROM items').fetchone()[0],1)

    def test_separate_plural_targets_and_unrelated_older_case(self):
        self.send('明日15時に観察会。')
        self.run_job(lambda _:'[{"title":"観察会"}]')
        unrelated = p.pending(self.db)[0]
        self.send(EVENT)
        self.send(TASK)
        self.drain()
        pair = [p0 for p0 in p.pending(self.db) if p0['id']!=unrelated['id']]
        self.send('双方とも中止。')
        self.drain()
        for candidate in pair:
            self.assert_frozen(candidate)
        self.decide(unrelated,'approve')

    def test_clarification_requires_verified_grounding_and_same_author(self):
        self.send(BOTH)
        self.drain()
        original = p.pending(self.db)
        self.send('両方とも中止。')
        self.drain()
        self.send('読書会だけを中止。',2)
        self.drain()
        for candidate in original:
            self.assert_frozen(candidate)
        self.send('両方とも中止。')
        self.drain()
        self.send('読書会だけを中止。')
        self.run_job(lambda _:'[]')
        for candidate in original:
            self.assert_frozen(candidate)

    def test_mixed_new_revision_and_cancel_in_one_turn(self):
        self.send(BOTH)
        self.drain()
        event, task = p.pending(self.db)
        self.send('りんごは中止。明日14時に観察会。読書会は12時に変更。')
        def adapter(body):
            if '観察会' in body:
                return '[{"title":"観察会"}]'
            return p.fixed_response(body)
        self.drain(adapter)
        visible = {r['title']:r for r in p.pending(self.db)}
        self.assertEqual(set(visible),{'読書会','観察会'})
        self.assertEqual((visible['読書会']['id'],visible['読書会']['clock']),(event['id'],'12:00'))
        self.assertEqual(visible['読書会']['evidence'][-1]['quote'],'読書会は12時に変更')
        self.assert_frozen(task)

    def test_v1_mixed_migration_atomic_on_interruption(self):
        with closing(server.connection(':memory:')) as db:
            db.executescript(server.SCHEMA)
            db.execute('ALTER TABLE items ADD COLUMN owner INTEGER REFERENCES users(id)')
            for sql in p.TABLES:
                db.execute(sql)
            db.execute('PRAGMA user_version=1')
            with db:
                db.execute("INSERT INTO users VALUES(1,'A',X'00',X'00',0,0)")
                for idx,body in enumerate((EVENT,'明後日10時に読書会。りんごは中止。','読書会は11時に変更。'),1):
                    db.execute('INSERT INTO messages VALUES(?,1,?,1800000000)',(str(idx),body))
                    db.execute("INSERT INTO extraction_jobs VALUES(?,?,'1',1,0,'{}')",(idx,str(idx)))
            original = list(db.iterdump())
            def stop(op,name,*_):
                if op==sqlite3.SQLITE_INSERT and name=='uncertain_targets':
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            db.set_authorizer(stop)
            try:
                with self.assertRaises(sqlite3.DatabaseError), db:
                    p.migrate(db)
            finally:
                db.set_authorizer(None)
            self.assertEqual(list(db.iterdump()),original)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],1)
            with db:
                p.migrate(db)
            while p.process_one(db):
                pass
            self.assertFalse(p.pending(db))
            self.assertEqual(db.execute("SELECT count(*) FROM source_cases WHERE title='読書会'").fetchone()[0],2)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_clause_offsets_across_commas_and_newlines(self):
        self.check_mixed_homonyms('訂正、りんごは中止、\n明後日10時に読書会。')

    def test_plural_includes_local_case_when_previous_topic_was_single(self):
        self.send(TASK)
        self.send(EVENT)
        self.drain()
        self.send('明日14時に交流会。両方とも中止。')
        self.drain(lambda _:'[{"title":"交流会"}]')
        self.assertEqual([r['title'] for r in p.pending(self.db)],['りんごを買う'])
