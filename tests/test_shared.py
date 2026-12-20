"""Two synthetic household clients, real TLS and a temporary SQLite database."""
from contextlib import closing
import http.client
import json
from pathlib import Path
import ssl
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
import uuid

from app.server import initialize, make_server


class HouseholdTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.path = self.base/'trial.sqlite3'
        self.cert = self.base/'cert.pem'
        self.key = self.base/'key.pem'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                        '-subj','/CN=PATOMA-test','-addext','subjectAltName=IP:127.0.0.1',
                        '-out',str(self.cert),'-keyout',str(self.key)], check=True, capture_output=True)
        self.accounts = [('架空A','synthetic-first-password'),('架空B','synthetic-second-password')]
        initialize(self.path, self.accounts)
        self.start()
        self.addCleanup(self.stop)

    def start(self):
        self.server = make_server(self.path,'127.0.0.1',0,self.cert,self.key)
        self.thread = Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def call(self, path, body=None, cookie='', origin=None):
        tls = ssl.create_default_context(cafile=str(self.cert))
        with closing(http.client.HTTPSConnection('127.0.0.1',self.server.server_port,context=tls)) as client:
            client.request('GET' if body is None else 'POST',path,
                           json.dumps(body) if body is not None else None,
                           {'Cookie':cookie,'Content-Type':'application/json','Origin':origin or self.server.origin})
            response = client.getresponse()
            raw = response.read()
            return (response.status, json.loads(raw) if path.startswith('/api/') else raw,
                    response.getheader('Set-Cookie','').split(';')[0])

    def login(self, index):
        name, password = self.accounts[index]
        status, _, cookie = self.call('/api/login',dict(name=name,password=password))
        self.assertEqual(status,200)
        return cookie

    def test_sharing_and_restart(self):
        a,b = self.login(0),self.login(1)
        msg = dict(id=str(uuid.uuid4()), body='架空の読書会です')
        for _ in range(2):
            self.assertEqual(self.call('/api/messages',msg,a)[0],200)
        self.assertEqual(self.call('/api/messages',dict(id=str(uuid.uuid4()),body='了解です'),b)[0],200)
        for kind in ('event','task'):
            item = dict(kind=kind,id=str(uuid.uuid4()),version=0,title='架空の準備',day='2026-12-25',
                        clock='12:00',note='',done=False)
            for _ in range(2):
                self.assertEqual(self.call('/api/items',item,a)[0],200)
            item.update(version=1,title='架空の変更',done=kind=='task')
            self.assertEqual(self.call('/api/items',item,b)[0],200)
            self.assertEqual(self.call('/api/items',item,a)[0],409)
        self.stop()
        self.start()
        data = self.call('/api/state',cookie=a)[1]
        self.assertEqual([m['name'] for m in data['messages']],['架空A','架空B'])
        self.assertEqual(len(data['items']),2)
        self.assertTrue(all(i['title']=='架空の変更' and i['version']==2 for i in data['items']))
        self.assertTrue(next(i for i in data['items'] if i['kind']=='task')['done'])
        self.assertEqual(data['items'],self.call('/api/state',cookie=b)[1]['items'])

    def test_access_and_validation(self):
        self.assertEqual(self.call('/api/state')[0],401)
        self.assertEqual(self.call('/api/messages',{})[0],401)
        self.assertEqual(self.call('/api/login',dict(name='架空A',password='wrong'))[0],401)
        a = self.login(0)
        self.assertEqual(self.call('/api/logout',{},a,'https://example.invalid')[0],403)
        bad = dict(kind='event',id=str(uuid.uuid4()),version=0,title='架空',day='2026-02-30',
                   clock='',note='',done=False)
        self.assertEqual(self.call('/api/items',bad,a)[0],400)
        for path in ('/','/app.js','/style.css'):
            self.assertEqual(self.call(path)[0],200)
        self.assertEqual(self.call('/api/logout',{},a)[0],200)
        self.assertEqual(self.call('/api/state',cookie=a)[0],401)
        with self.assertRaises(FileExistsError):
            initialize(self.path,self.accounts)
