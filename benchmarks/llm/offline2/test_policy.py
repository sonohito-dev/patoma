import unittest
from offline.evaluate import read
from .evaluate import comparison
from .policy import extract


class SourceTest(unittest.TestCase):
    def test_contrasts(self):
        for key, text, titles, gold, pending in read('offline2/controls.json'):
            with self.subTest(case=key):
                measured = comparison(text,[dict(title=t) for t in titles],gold,pending)
                self.assertTrue(measured['revised']['exact'], measured)

    def test_previous_successes(self):
        for key,text,titles,gold,held in read('offline/cases.json')['extract']:
            with self.subTest(case=key):
                m = comparison(text,[dict(title=t) for t in titles],gold,held)['revised']
                self.assertFalse(m['fp'] or m['asked'])
                if key != 'no-candidate':
                    self.assertTrue(m['exact'],m)
                else:
                    self.assertEqual(m['fn'],1)

    def test_span(self):
        line = '私が明日までに青りんごを買うよ'
        result = extract('A: '+line+'。',[dict(title='青りんごの調達')])
        item, = result['items']
        self.assertEqual(item['evidence'][0],('s1','A',line))
        spans = item['source_spans']
        self.assertEqual(line[slice(*spans['object'])],'青りんご')
        self.assertEqual(line[slice(*spans['predicate'])],'買う')
        self.assertTrue(result['approval_required'])

    def test_mixed_duplicate(self):
        result = extract('B: 私が折り紙を返す。',[dict(title=t) for t in ('折り紙の返却','折り紙を返す')])
        self.assertEqual([x['owner'] for x in result['items']], ['B'])
        self.assertEqual(result['rejected'][0]['reason'],'duplicate')
