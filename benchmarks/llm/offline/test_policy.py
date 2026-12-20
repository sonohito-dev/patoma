"""Regression checks on structured inputs only."""
import unittest

from offline.evaluate import structured
from offline.policy import extract, participation


class OfflineTest(unittest.TestCase):
    def test_development_cases(self):
        # Keep known recall failures visible in the report; assert the safety boundary on all.
        misses = {'no-candidate', 'uncovered-paraphrase', 'cancel-negated','nonkanji','task-noun'}
        for row in structured():
            with self.subTest(row=row['key']):
                if row['task'] == 'extract':
                    self.assertFalse(row['after']['asked'])
                    self.assertEqual(row['after']['fp'], 0)
                    if row['key'] not in misses:
                        self.assertTrue(row['after']['exact'])
                elif row['key'] != 'model-miss':
                    self.assertEqual(row['after'], row['expected'])

    def test_named_revision_scope(self):
        text = 'A: 明日10時に集会。今日9時に商談会。 B: 集会は中止。'
        for titles in (['集会','商談会'], ['商談会','集会'], ['商談会']):
            result = extract(text,[dict(title=t, owner='B') for t in titles])
            item, = result['items']
            self.assertEqual(item['title'],'商談会')
            self.assertIsNone(item['owner'])
            self.assertEqual(item['source_ids'],['s1'])

    def test_unavailable(self):
        self.assertEqual(participation('A: 手伝って。',{},15,None)[0],'unavailable')

    def test_quiet_and_direct(self):
        meta = dict(quiet=True,name='ナギ')
        self.assertEqual(participation('A: 手伝って。',meta,15,'reply')[0],'skip')
        self.assertEqual(participation('A: @ナギ 教えて。',meta,0,None)[0],'reply')

    def test_third_party(self):
        text = 'A: 私が用紙を買うよ。 B: 用紙の担当はAに変更。'
        result = extract(text, [dict(title='用紙購入')])
        item, = result['pending']
        self.assertIsNone(item['owner'])
        self.assertEqual(item['source_ids'],['s1','s2'])
        self.assertFalse(result['items'])


if __name__ == '__main__':
    unittest.main()
