import unittest
from .policy import extract, routing, clarify
from .run import check
from .scoring import score


def item(title):
    return dict(title=title, kind='event', time='23:00', date='昨日', owner='B')


class PolicyTest(unittest.TestCase):
    def test_grounding(self):
        out = extract('A: 明日10時に健診。', [dict(item('健診の練習'), source_ids=['s1']),item('健診'),item('健診')])
        self.assertEqual(len(out['rejected']), 2)
        proposal, = out['items']
        self.assertEqual((proposal['owner'], proposal['date'], proposal['time']), (None,'2026-04-07','10:00'))
        self.assertTrue(out['approval_required'])
        self.assertNotIn('registered',proposal)

    def test_partial(self):
        out = extract('A: 明日10時に健診。今日9時か11時に面談。', [item('面談'),item('健診')])
        self.assertEqual(out['items'][0]['title'],'健診')
        self.assertEqual(out['pending'][0]['issues'],['time'])
        self.assertIsNone(out['pending'][0]['time'])
        self.assertIn('時刻',out['question'])

    def test_cancel(self):
        out = extract('A: 明日9時に朝市。明日14時に読書会。 B: 朝市は中止。',[item('朝市'),item('読書会')])
        self.assertEqual(out['rejected'][0]['reason'],'cancelled')
        self.assertEqual(out['items'][0]['title'],'読書会')

    def test_edit(self):
        out = extract('A: 私が明日までに切手を買うよ。 B: 訂正、切手を買うのは僕が代わる。期限は明後日に変更。',[item('切手を買う')])
        p, = out['items']
        self.assertEqual((p['date'],p['owner'],p['source_ids']),('2026-04-08','B',['s1','s2']))

    def test_ambiguous_edit(self):
        for tail in ['訂正、11時に変更。','それは中止。']:
            self.assertFalse(extract('A: 明日9時に朝市。明日14時に読書会。 B: '+tail,[item('朝市'),item('読書会')])['items'])

    def test_no_third_party_assignment(self):
        out = extract('A: 私が今日までに封筒を買う。 B: 封筒の担当はBに変更。',[item('封筒を買う')])
        self.assertIsNone(out['pending'][0]['owner'])

    def test_routing(self):
        self.assertEqual(routing('A: @Nagi、助けて',dict(name='Nagi',quiet=True),True)['decision'],'reply')
        self.assertEqual(routing('A: @Nagisa 教えて',dict(name='Nagi',quiet=True),True)['decision'],'skip')
        self.assertEqual(routing('A: 勝手に決めたの？ B: 教えて。',{},True)['decision'],'skip')
        route = routing('A: 困った。 B: 手伝って。',dict(offsets=[0,6]),True)
        self.assertEqual(route['arrival']+route['wait'],21)

    def test_question(self):
        self.assertIsNone(clarify('明日の時刻は未定','clear')['question'])
        self.assertIn('時刻',clarify('10時か11時','clear')['question'])
        self.assertIsNone(clarify('10時。訂正、11時に変更。','conflict')['question'])

    def test_counts(self):
        text = 'A: 今日10時に面談。明日9時に健診。'
        gold = [['event','面談','2026-04-06','10:00',None,['s1']],['event','健診','2026-04-07','09:00',None,['s1']]]
        raw = dict(items=[item('健診'),item('面談')])
        result = score('d','extract',text,gold,{},raw,extract(text,raw['items']),[])
        self.assertEqual(result['counts']['tp'],2)
        self.assertEqual(result['counts']['corrected'],4)
        self.assertEqual(result['counts']['withdrawn'],2)

    def test_limits(self):
        row = dict(t=120,available=1024,swap=127,temp=77.9)
        check(row,dict(swap=0),0)
        for change in [dict(t=120.01),dict(available=1023),dict(swap=128),dict(temp=78)]:
            with self.assertRaises((RuntimeError,TimeoutError)):
                check(row|change,dict(swap=0),0)
