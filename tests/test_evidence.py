"""Parity with frozen development cases only. No model or result directory is used."""
from datetime import date
import json
from pathlib import Path
import sys
import unittest

from app import evidence

BENCH = Path(__file__).resolve().parents[1]/'benchmarks/llm'
sys.path.insert(0,str(BENCH))
from offline2.policy import extract as reference
from v03.policy import sources


class EvidenceTests(unittest.TestCase):
    def test_fixed_reference(self):
        cases = json.loads((BENCH/'offline/cases.json').read_text())['extract']
        controls = json.loads((BENCH/'offline2/controls.json').read_text())
        for key,text,titles,*_ in cases+controls:
            with self.subTest(key=key):
                raw = [dict(title=t) for t in titles]
                turns = [(sid,who,body,date(2026,4,6)) for sid,(who,body) in sources(text).items()]
                self.assertEqual(reference(text,raw),evidence.extract(turns,raw))

    def test_source_date_per_revision(self):
        turns = [('m1','A','私が明日までにりんごを買う。',date(2026,12,31)),
                 ('m2','B','期限は明日に変更。',date(2027,1,1))]
        row, = evidence.extract(turns,[dict(title='りんご購入')])['items']
        self.assertEqual(row['date'],'2027-01-02')
        self.assertEqual(row['source_ids'],['m1','m2'])
        self.assertEqual(row['owner'],'A')
