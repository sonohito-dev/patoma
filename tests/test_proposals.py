from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from threading import Barrier
import subprocess
import sys
import time
import unittest
import uuid

from app import proposals
from app.server import connection
import test_shared


class ProposalTests(unittest.TestCase):
    # Use the same TLS client and isolated two-account setup as the foundation suite.
    setUp = test_shared.HouseholdTest.setUp
    start = test_shared.HouseholdTest.start
    stop = test_shared.HouseholdTest.stop
    call = test_shared.HouseholdTest.call
    login = test_shared.HouseholdTest.login

    def send(self, body, cookie):
        key = str(uuid.uuid4())
        for _ in range(2):
            self.assertEqual(self.call('/api/messages',dict(id=key,body=body),cookie)[0],200)
        return key

    def drain(self):
        with closing(connection(self.path)) as db:
            while proposals.process_one(db):
                pass

    def state(self,cookie):
        return self.call('/api/state',cookie=cookie)[1]

    def decide(self, proposal, action, cookie, **extra):
        body = dict(id=proposal['id'],version=proposal['version'],action=action,**extra)
        return self.call('/api/proposals',body,cookie)[0]

    def test_edit_owner_and_concurrent_approval(self):
        a,b = self.login(0),self.login(1)
        key = self.send('私が明日までにりんごを買う。',a)
        self.assertEqual(len(self.state(b)['messages']),1)
        self.assertEqual(self.state(b)['proposals'],[])
        self.drain()
        p, = self.state(b)['proposals']
        self.assertEqual(p['evidence'],[dict(message=key,user_id=1,quote='私が明日までにりんごを買う')])
        self.assertEqual(self.decide(p,'approve',''),401)
        self.assertEqual(self.decide(p,'approve',b),403)
        self.assertEqual(self.decide(p,'edit',a,draft={**p,'owner':2,'note':'架空のメモ'}),200)
        self.assertEqual(self.decide(p,'approve',a),409)
        updated, = self.state(b)['proposals']
        self.assertEqual(self.decide(updated,'approve',a),403)
        barrier = Barrier(2)
        def submit(_):
            barrier.wait()
            return self.decide(updated,'approve',b)
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(submit,range(2))),[200,409])
        self.assertEqual(self.decide(updated,'approve',b),409)
        item, = self.state(a)['items']
        self.assertEqual((item['owner'],item['note']),(2,'架空のメモ'))
        self.assertEqual(self.call('/api/items',{**item,'owner':1,'done':False},a)[0],403)
        with closing(connection(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM extraction_jobs').fetchone()[0],1)
            self.assertEqual([tuple(r) for r in db.execute('SELECT action,actor FROM proposal_actions ORDER BY version')],
                             [('edit',1),('approve',2)])

    def test_source_revision_targets_existing_item(self):
        a = self.login(0)
        self.send('明日10時に読書会。',a)
        self.drain()
        p, = self.state(a)['proposals']
        self.assertEqual(self.decide(p,'approve',a),200)
        self.send('時刻は11時に変更。',a)
        self.drain()
        q, = self.state(a)['proposals']
        self.assertTrue(q['updating'])
        self.assertEqual(self.state(a)['items'][0]['clock'],'10:00')
        self.assertEqual(self.decide(q,'approve',a),200)
        item, = self.state(a)['items']
        self.assertEqual((item['id'],item['clock'],item['version']),(p['id'],'11:00',2))
        self.send('時刻は12時に変更。',a)
        self.drain()
        q, = self.state(a)['proposals']
        self.assertEqual(self.call('/api/items',{**item,'title':'手動で変更','done':False},a)[0],200)
        self.assertEqual(self.decide(q,'approve',a),409)

    def test_hold_rejection_and_recovery(self):
        a = self.login(0)
        self.send('明日10時に予約。',a)
        self.drain()
        self.assertFalse(self.state(a)['proposals'])
        with closing(connection(self.path)) as db:
            self.assertTrue(json.loads(db.execute('SELECT outcome FROM extraction_jobs').fetchone()[0])['pending'])
        self.send('明日10時に読書会。',a)
        with closing(connection(self.path)) as db:
            def interrupt(conn, job):
                proposals.evaluate(conn,job)
                raise KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                proposals.process_one(db,interrupt)
        self.drain()
        p, = self.state(a)['proposals']
        self.send('読書会は11時に変更。',a)
        self.assertEqual(self.decide(p,'approve',a),409)
        self.drain()
        self.assertEqual(self.decide(p,'approve',a),409)
        p, = self.state(a)['proposals']
        self.assertEqual(self.decide(p,'reject',a),200)
        self.send('読書会は12時に変更。',a)
        self.drain()
        self.assertFalse(self.state(a)['proposals'])
        self.assertFalse(self.state(a)['items'])
        self.assertEqual(len(self.state(a)['messages']),4)

    def test_worker_process_and_atomic_enqueue(self):
        a = self.login(0)
        with closing(connection(self.path)) as db, db:
            db.execute("""CREATE TRIGGER simulate_failure BEFORE INSERT ON extraction_jobs
                          BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
        payload = dict(id=str(uuid.uuid4()),body='明日10時に読書会。私が明日までにりんごを買う。')
        self.assertEqual(self.call('/api/messages',payload,a)[0],503)
        self.assertFalse(self.state(a)['messages'])
        with closing(connection(self.path)) as db, db:
            db.execute('DROP TRIGGER simulate_failure')
        self.assertEqual(self.call('/api/messages',payload,a)[0],200)
        def start_and_wait(count):
            proc = subprocess.Popen([sys.executable,'-B','-m','app.worker','--model','fixed','--db',str(self.path)])
            try:
                limit = time.monotonic()+8
                while time.monotonic()<limit:
                    if len(self.state(a)['proposals'])==count:
                        return
                    self.assertIsNone(proc.poll())
                    time.sleep(.05)
                self.fail('worker did not drain the fixture queue')
            finally:
                proc.terminate()
                proc.wait(timeout=4)
        start_and_wait(2)
        self.send('明日10時に読書会。',a)
        self.assertEqual(len(self.state(a)['messages']),2)
        start_and_wait(3)

    def test_manual_operations_during_failed_revision(self):
        a = self.login(0)
        self.send('明日10時に読書会。',a)
        self.drain()
        old, = self.state(a)['proposals']
        self.send('読書会は11時に変更。',a)
        with closing(connection(self.path)) as db:
            def timeout(conn,job):
                raise TimeoutError
            for _ in range(3):
                proposals.process_one(db,timeout)
        self.assertEqual(self.decide(old,'approve',a),409)
        self.send('架空の連絡です。',a)
        item = dict(id=str(uuid.uuid4()),kind='task',title='架空の手入力',day='',clock='',
                    note='',done=False,version=0)
        self.assertEqual(self.call('/api/items',item,a)[0],200)
        self.drain()
        state = self.state(a)
        self.assertEqual([r['id'] for r in state['items']],[item['id']])
        self.assertEqual(len(state['messages']),3)
        self.assertEqual(state['proposals'],[])
