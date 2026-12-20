import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from .run import measure, decision, engine, SCHEMA, PLAN, routing


class RunTest(unittest.TestCase):
    def test_persistence(self):
        for task, text, expected in [('chat','日本語の本文。','日本語の本文。'),
                                     ('gate','{"state":"不明"}',{'state':'不明'}),
                                     ('gate','{"state":"reply"}',None)]:
            with self.subTest(task=task,text=text), TemporaryDirectory() as folder:
                path = Path(folder)
                with patch.object(engine,'infer',return_value=dict(text=text,inference=1.5)), patch.dict(
                        engine.CONFIG['schemas'],gate=SCHEMA):
                    self.assertEqual(measure(path,engine.sample(),None,'dummy',task,'架空','id'),expected)
                self.assertEqual(json.loads((path/'responses.jsonl').read_text()),
                                 dict(uid='id',text=text,inference=1.5))

    def test_policy_and_budget(self):
        self.assertEqual([decision(s) for s in [None,'不明','回答済み','待機に合意','具体的な支援要望']],
                         ['skip','skip','skip','skip','reply'])
        self.assertEqual(sum(routing(t,{},True)['decision'] is None for _,t,_,_ in PLAN['cases']),5)
