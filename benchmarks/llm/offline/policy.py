"""Offline-only Japanese evidence grammar. Input is one visible conversation prefix."""
import re
from dataclasses import dataclass, field

from harness import DATE, CLOCK
from v03.policy import sources, values, routing, HELP, UNKNOWN

# Closed affirmative constructions; unfamiliar text is never treated as an affirmative.
NOUN = r'[一-龯々ァ-ヶー]+'
ACTIONS = {'買う': '購入', '予約する': '予約', '返す': '返却', '準備する': '準備'}
DATE_PART = f'(?:{DATE.pattern})'
CLOCK_PART = r'(?:(?:午前|午後))?\d{1,2}(?:時|:)\d{0,2}分?'
WHEN = rf'(?:{DATE_PART})?(?:{CLOCK_PART}(?:か{CLOCK_PART})?)?'
BASE = re.compile(rf'(?P<self>私が|僕が)?(?P<when>{WHEN})(?P<link>までに|に)?'
                  rf'(?P<object>{NOUN})(?:を(?P<action>{"|".join(ACTIONS)}))?(?:よ|だよ)?')
EDIT = re.compile('訂正|変更|代わる|取り消|中止|キャンセル')
CANCEL = re.compile('(?:は|を)?(?:中止|取り消し|キャンセル)')
TRANSFER = re.compile('(?:のは|は)?(?:僕が|私が)代わる')
ASSIGN = re.compile('(?:の)?担当は[AB]に変更')
UPDATE = re.compile(rf'(?:期限|時刻|日付)?(?:は)?(?P<when>{DATE_PART}|{CLOCK_PART})に変更')


@dataclass
class Fact:
    obj: str
    action: str | None
    kind: str
    title: str
    owner: str | None
    date: str | None = None
    time: str | None = None
    issues: set = field(default_factory=set)
    evidence: list = field(default_factory=list)
    cancelled: bool = False

    def record(self, row):
        if row not in self.evidence:
            self.evidence.append(row)

    def apply_time(self, phrase):
        for key, vals in values(phrase).items():
            if vals:
                unique = set(vals)
                if len(unique) == 1 and None not in unique:
                    setattr(self, key, vals[0])
                    self.issues.discard(key)
                else:
                    setattr(self, key, None)
                    self.issues.add(key)

    def output(self, index):
        return dict(raw_index=index, title=self.title, kind=self.kind, owner=self.owner,
                    date=self.date, time=self.time, issues=sorted(self.issues),
                    source_ids=list(dict.fromkeys(row[0] for row in self.evidence)),
                    evidence=self.evidence)


def base_fact(row):
    _, speaker, line = row
    # Preserve uncertainty on an otherwise recognized proposal.
    affirmative = line.removesuffix('かも')
    match = BASE.fullmatch(affirmative)
    if not match:
        return None
    obj, action, when = match.group('object', 'action', 'when')
    if action:
        title, kind = obj + 'を' + action, 'task'
    elif when and match['link'] == 'に' and CLOCK.search(when):
        title, kind = obj, 'event'
    else:
        return None
    fact = Fact(obj, action, kind, title, speaker if match['self'] else None)
    fact.record(row)
    fact.apply_time(when)
    # A time can also qualify a task. Only a restricted event head licenses
    # a bare scheduled noun. Other lexical categories stay unresolved.
    if kind == 'event' and (not fact.date or not obj.endswith(('会', '診', '面談', '祭'))):
        fact.issues.add('kind_or_date')
    if affirmative != line:
        fact.issues.add('intent')
    return fact


def revision(facts, row, uncertain_context):
    line = row[2].removeprefix('訂正').lstrip('、')
    # Anchor replacement to an exact subject, never an object substring.
    targets = []
    for fact in facts:
        for subject in (fact.title, fact.obj):
            if line.startswith(subject) and line[len(subject):].startswith(('は','の','を')):
                targets.append((fact, line[len(subject):]))
                break
    if not targets:
        tail = line.removeprefix('それ')
        if not any(pattern.fullmatch(tail) for pattern in (CANCEL, TRANSFER, ASSIGN, UPDATE)):
            # An unparsed edit may affect any open proposal.
            tail = ''
        targets = [(fact, tail) for fact in facts if not fact.cancelled]
        if uncertain_context:
            targets = [(fact, '') for fact, _ in targets]
    for fact, tail in targets:
        fact.record(row)
        if len(targets) != 1 or not tail:
            fact.issues.add('edit_target')
        elif CANCEL.fullmatch(tail):
            fact.cancelled = True
        elif ASSIGN.fullmatch(tail):
            fact.owner = None
            fact.issues.add('owner')
        elif TRANSFER.fullmatch(tail):
            fact.owner = row[1]
            fact.issues.discard('owner')
        elif update := UPDATE.fullmatch(tail):
            fact.apply_time(update['when'])
        else:
            fact.issues.add('edit')
    return targets[0][0] if len(targets) == 1 and targets[0][1] else None


def extract(text, items):
    facts = []
    uncertain_context = False
    for sid, (speaker, turn) in sources(text).items():
        previous_edit = None
        for phrase in re.finditer(r'([^。！？!?]+)([。！？!?]?)', turn):
            line = phrase[1].strip()
            row = (sid, speaker, line)
            if phrase[2] in ('？', '?'):
                uncertain_context = True
                for fact in facts:
                    fact.issues.add('unresolved_context')
                previous_edit = None
            elif EDIT.search(line):
                if previous_edit and UPDATE.fullmatch(line):
                    previous_edit.record(row)
                    previous_edit.apply_time(UPDATE.fullmatch(line)['when'])
                else:
                    previous_edit = revision(facts, row, uncertain_context)
            elif fact := base_fact(row):
                previous_edit = None
                facts.append(fact)
            else:
                uncertain_context = True
                previous_edit = None
                # An opaque follow-up could negate or qualify an earlier proposal.
                for fact in facts:
                    fact.issues.add('unresolved_context')
    out = dict(items=[], pending=[], rejected=[], question=None, approval_required=True)
    seen = set()
    for i, item in enumerate(items):
        title = item['title'].strip()
        matches = []
        for n, fact in enumerate(facts):
            aliases = {fact.title}
            if fact.action:
                aliases.add(fact.obj + ACTIONS[fact.action])
            for day in DATE.findall(fact.evidence[0][2]):
                aliases.add(day + 'の' + fact.title)
            if title in aliases:
                matches.append(n)
        if len(matches) != 1:
            bucket = 'pending' if matches else 'rejected'
            out[bucket].append(dict(raw_index=i, title=title, reason='ambiguous' if matches else 'unsupported'))
            continue
        n, = matches
        fact = facts[n]
        candidate = fact.output(i)
        if fact.cancelled or n in seen:
            candidate['reason'] = 'cancelled' if fact.cancelled else 'duplicate'
            bucket = 'rejected'
        else:
            bucket = 'pending' if fact.issues else 'items'
        seen.add(n)
        out[bucket].append(candidate)
    return out


def participation(text, meta, idle_seconds, model_decision):
    """Decision at a single observation. None means no saved gate output available."""
    route = routing(text, meta, True)
    turns = list(sources(text).values())
    last = turns[-1][1]
    if route['reason'] == 'explicit':
        # Only ask when the sole requested operation needs an unidentified object.
        request = re.fullmatch(r'@' + re.escape(meta.get('name', 'Sora')) +
                               r'[、,\s]*(?:あれ|それ)を(登録|変更|取り消し)して[。！!]?\s*', last, re.I)
        if request and len(turns) == 1:
            return 'ask', f'何を{request[1]}しますか？'
        return 'reply', None
    if route['decision']:
        return route['decision'], None
    if idle_seconds < route['wait']:
        return 'wait', None
    if (len(turns) >= 2 and turns[-2][0] != turns[-1][0]
            and HELP.search(turns[-2][1]) and not (HELP.search(last) or UNKNOWN.search(last))
            and re.fullmatch(NOUN + r'(?:だよ|です)[。！!]?', last)):
        # Let a family member's answer stand. This can also suppress a new need.
        return 'skip', None
    return model_decision or 'unavailable', None
