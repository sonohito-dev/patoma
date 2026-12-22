"""Product model request compatibility without contacting Ollama."""
import unittest
from unittest.mock import patch
from benchmarks.llm.adapter import ModelAdapter, MODELS
from app import ollama, worker


class OllamaTests(unittest.TestCase):
    def test_product_requests_use_pinned_research_templates(self):
        for key, model in MODELS.items():
            with self.subTest(key=key):
                ref = ModelAdapter(model,raw=key!='gemma')
                endpoint,payload = ollama.request(key,'架空入力。')
                self.assertEqual(endpoint,ref.endpoint)
                self.assertEqual(payload['model'],model)
                for name,value in ref.request(ollama.SYSTEM,'架空入力。').items():
                    self.assertEqual(payload[name],value)
                self.assertEqual(payload['format']['items']['required'],['title'])

    def test_model_selection_preserves_product_validation(self):
        from test_reconciliation import ReconciliationTests, EVENT
        t=ReconciliationTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        msg=t.send(EVENT)
        with patch.object(ollama,'generate',return_value='{"wrong":1}'):
            worker.model_work('lfm')(t.db)
        self.assertEqual(t.job(msg)['last_error'],'invalid_response')
        self.assertFalse(t.rows())

    def test_default_worker_selects_jp(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as tmp:
            db = Path(tmp)/'trial.sqlite3'
            worker.connection(db).close()
            with patch('sys.argv',['worker','--db',str(db)]), patch.object(worker,'migrate'), \
                 patch.object(worker,'model_work') as select, patch.object(worker,'run') as run:
                worker.main()
            select.assert_called_once_with('jp')
            self.assertIs(run.call_args.args[1],select.return_value)
