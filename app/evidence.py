"""Product port of the frozen offline2 evidence grammar. Each turn carries its own local date."""
import datetime as dt
import re
from dataclasses import dataclass, field

DAYS = '月火水木金土日'
DATE = re.compile(r'今日|明後日|明日|昨日|(?:今週の|来週の)?[月火水木金土日]曜日')
CLOCK = re.compile(r'(?:(午前|午後))?(\d{1,2})(?:時|:)(\d{1,2})?分?')


def calendar_day(token, today):
    delta = {'今日': 0, '明日': 1, '明後日': 2, '昨日': -1}
    if token in delta:
        return today + dt.timedelta(days=delta[token])
    weekday = DAYS.index(token[-3])
    offset = weekday - today.weekday()
    if token.startswith('来週'):
        offset += 7
    elif not token.startswith('今週'):
        offset %= 7
    return today + dt.timedelta(days=offset)


def clock(match):
    period, hour, minute = match.groups()
    hour, minute = int(hour), int(minute or 0)
    if period:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if period == '午後' else 0)
    if hour > 23 or minute > 59:
        return None
    return f'{hour:02}:{minute:02}'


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

    def apply_time(self, phrase, today):
        values = dict(date=[calendar_day(d, today).isoformat() for d in DATE.findall(phrase)],
                      time=[clock(t) for t in CLOCK.finditer(phrase)])
        for key, vals in values.items():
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


def noun_fact(row, today):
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
    fact.apply_time(when, today)
    # A time can also qualify a task. Only a restricted event head licenses
    # a bare scheduled noun. Other lexical categories stay unresolved.
    if kind == 'event' and (not fact.date or not obj.endswith(('会', '診', '面談', '祭'))):
        fact.issues.add('kind_or_date')
    if affirmative != line:
        fact.issues.add('intent')
    return fact


def revision(facts, row, uncertain_context, today):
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
            fact.apply_time(update['when'], today)
        else:
            fact.issues.add('edit')
    return targets[0][0] if len(targets) == 1 and targets[0][1] else None


# Source heads, not normalizations of arbitrary candidate text.
HOUSEWORK = {'掃除', '洗濯', '片付け'}
OPERATIONS = HOUSEWORK | set(ACTIONS.values())
# A purchase supports procurement. Procurement does not entail purchase.
IMPLIED = {'買う': ('調達',)}
OBJECT = r'[一-龯々ぁ-ゖァ-ヶー]+'
OBJECT_VERB = re.compile(rf'(?P<object>{OBJECT})を(?P<verb>{"|".join(ACTIONS)})')
PREFIX = re.compile(rf'(?P<self>私が|僕が)?(?:(?=(?:{DATE_PART}|{CLOCK_PART}))'
                    rf'(?P<when>{WHEN})(?:までに|に))?')
# Reject unresolved references and alternatives as grounded object spans.
REFERENCE = re.compile(r'(?:これ|それ|あれ|どれ|何か|なにか|どちら|どっち)(?:の.*)?|(?:この|その|あの|どの).+')
NEGATED_CANCEL = re.compile(r'(?:中止|キャンセル)(?:しない|しません)|取り消さない|取り消しません')
NEGATED_EDIT = re.compile(r'(?P<edit>.+に変更)(?:しない|しません)')


def base_fact(row, today):
    _, speaker, line = row
    phrase = line.removesuffix('かも')
    prefix = PREFIX.match(phrase)
    start = prefix.end()
    body = phrase[start:].removesuffix('よ').removesuffix('だ')
    verb_match = OBJECT_VERB.fullmatch(body)
    action = None
    if verb_match:
        obj, action = verb_match.groups()
        if REFERENCE.fullmatch(obj) or any(x in obj for x in ('を', 'または', 'それとも', 'か、')):
            return None
        kind = 'task'
        spans = dict(object=[start, start + len(obj)], predicate=[start + verb_match.start('verb'),
                                                                  start + verb_match.end('verb')])
    else:
        obj = body.removesuffix('する')
        if (obj in OPERATIONS and body.endswith('する')) or (obj in HOUSEWORK and prefix['when']):
            kind = 'task'
        else:
            # Existing event-head and temporal checks remain in force.
            fact = noun_fact(row, today)
            if not fact or fact.action:
                return None
            fact.spans = dict(object=[start, start + len(fact.obj)], predicate=None)
            return fact
        spans = dict(object=None, predicate=[start, start + len(body)])
    fact = Fact(obj, action, kind, body, speaker if prefix['self'] else None)
    fact.record(row)
    fact.spans = spans
    fact.apply_time(prefix['when'] or '', today)
    if phrase != line:
        fact.issues.add('intent')
    return fact


def revise(facts, row, uncertain, today):
    # Parse polarity on the operation tail only. Negation leaves the prior
    # field unchanged, even when the prior state is already cancelled.
    text = row[2].removeprefix('訂正').lstrip('、')
    tail = text
    named = []
    for fact in facts:
        for name in (fact.title, fact.obj):
            if text.startswith(name) and text[len(name):].startswith(('は', 'を', 'の')):
                named.append(fact)
                tail = text[len(name):]
                if not tail.startswith('の'):
                    tail = tail[1:]
                break
    if not named:
        tail = re.sub('^(?:それ[はを])', '', text)
    edit = NEGATED_EDIT.fullmatch(tail)
    if NEGATED_CANCEL.fullmatch(tail) or (edit and any(p.fullmatch(edit['edit'])
                                                for p in (UPDATE, ASSIGN))):
        targets = named or [fact for fact in facts if not fact.cancelled]
        for fact in targets:
            fact.record(row)
            if len(targets) != 1 or (uncertain and not named):
                fact.issues.add('edit_target')
        return targets[0] if len(targets) == 1 and (named or not uncertain) else None
    return revision(facts, row, uncertain, today)


def facts_in(turns):
    facts = []
    uncertain = False
    for sid, speaker, turn, today in turns:
        last_edit = None
        for phrase in re.finditer(r'([^。！？!?]+)([。！？!?]?)', turn):
            line = phrase[1].strip()
            row = (sid, speaker, line)
            if phrase[2] not in ('？', '?'):
                if EDIT.search(line) or NEGATED_CANCEL.search(line):
                    update = UPDATE.fullmatch(line)
                    if last_edit and update:
                        last_edit.record(row)
                        last_edit.apply_time(update['when'], today)
                    else:
                        last_edit = revise(facts, row, uncertain, today)
                    continue
                fact = base_fact(row, today)
                if fact:
                    facts.append(fact)
                    last_edit = None
                    continue
            uncertain = True
            last_edit = None
            for fact in facts:
                fact.issues.add('unresolved_context')
    return facts


def titles(fact):
    yield fact.title
    if fact.action:
        heads = (ACTIONS[fact.action], *IMPLIED.get(fact.action, ()))
        for head in heads:
            yield fact.obj + head
            yield fact.obj + 'の' + head
    elif fact.obj in OPERATIONS:
        yield fact.obj if fact.title.endswith('する') else fact.obj + 'する'
    for day in DATE.findall(PREFIX.match(fact.evidence[0][2])['when'] or ''):
        yield day + 'の' + fact.title


def extract(turns, items):
    return match_facts(facts_in(turns), items)


def match_facts(facts, items):
    index = {}
    for n, fact in enumerate(facts):
        for title in set(titles(fact)):
            index.setdefault(title, []).append(n)
    result = dict(items=[], pending=[], rejected=[], question=None, approval_required=True)
    seen = set()
    for i, item in enumerate(items):
        title = item['title'].strip()
        matches = index.get(title, [])
        if len(matches) != 1:
            result['pending' if matches else 'rejected'].append(dict(
                raw_index=i, title=title, reason='ambiguous' if matches else 'unsupported'))
            continue
        n, = matches
        fact = facts[n]
        candidate = fact.output(i)
        candidate['source_spans'] = fact.spans
        if fact.cancelled or n in seen:
            candidate['reason'] = 'cancelled' if fact.cancelled else 'duplicate'
            result['rejected'].append(candidate)
        else:
            result['pending' if fact.issues else 'items'].append(candidate)
        seen.add(n)
    return result
