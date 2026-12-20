"""Second offline extraction experiment; offsets refer to the quoted source clause."""
import re

from harness import DATE
from offline import policy as previous
from v03.policy import sources

# Both experiments use the same participation contract.
participation = previous.participation

# Source heads, not normalizations of arbitrary candidate text.
HOUSEWORK = {'掃除', '洗濯', '片付け'}
OPERATIONS = HOUSEWORK | set(previous.ACTIONS.values())
# A purchase supports procurement. Procurement does not entail purchase.
IMPLIED = {'買う': ('調達',)}
OBJECT = r'[一-龯々ぁ-ゖァ-ヶー]+'
OBJECT_VERB = re.compile(rf'(?P<object>{OBJECT})を(?P<verb>{"|".join(previous.ACTIONS)})')
PREFIX = re.compile(rf'(?P<self>私が|僕が)?(?:(?=(?:{previous.DATE_PART}|{previous.CLOCK_PART}))'
                    rf'(?P<when>{previous.WHEN})(?:までに|に))?')
# Reject unresolved references and alternatives as grounded object spans.
REFERENCE = re.compile(r'(?:これ|それ|あれ|どれ|何か|なにか|どちら|どっち)(?:の.*)?|(?:この|その|あの|どの).+')
NEGATED_CANCEL = re.compile(r'(?:中止|キャンセル)(?:しない|しません)|取り消さない|取り消しません')
NEGATED_EDIT = re.compile(r'(?P<edit>.+に変更)(?:しない|しません)')


def base_fact(row):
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
            fact = previous.base_fact(row)
            if not fact or fact.action:
                return None
            fact.spans = dict(object=[start, start + len(fact.obj)], predicate=None)
            return fact
        spans = dict(object=None, predicate=[start, start + len(body)])
    fact = previous.Fact(obj, action, kind, body, speaker if prefix['self'] else None)
    fact.record(row)
    fact.spans = spans
    fact.apply_time(prefix['when'] or '')
    if phrase != line:
        fact.issues.add('intent')
    return fact


def revise(facts, row, uncertain):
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
                                                for p in (previous.UPDATE, previous.ASSIGN))):
        targets = named or [fact for fact in facts if not fact.cancelled]
        for fact in targets:
            fact.record(row)
            if len(targets) != 1 or (uncertain and not named):
                fact.issues.add('edit_target')
        return targets[0] if len(targets) == 1 and (named or not uncertain) else None
    return previous.revision(facts, row, uncertain)


def facts_in(text):
    facts = []
    uncertain = False
    for sid, (speaker, turn) in sources(text).items():
        last_edit = None
        for phrase in re.finditer(r'([^。！？!?]+)([。！？!?]?)', turn):
            line = phrase[1].strip()
            row = (sid, speaker, line)
            if phrase[2] not in ('？', '?'):
                if previous.EDIT.search(line) or NEGATED_CANCEL.search(line):
                    update = previous.UPDATE.fullmatch(line)
                    if last_edit and update:
                        last_edit.record(row)
                        last_edit.apply_time(update['when'])
                    else:
                        last_edit = revise(facts, row, uncertain)
                    continue
                fact = base_fact(row)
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
        heads = (previous.ACTIONS[fact.action], *IMPLIED.get(fact.action, ()))
        for head in heads:
            yield fact.obj + head
            yield fact.obj + 'の' + head
    elif fact.obj in OPERATIONS:
        yield fact.obj if fact.title.endswith('する') else fact.obj + 'する'
    for day in DATE.findall(PREFIX.match(fact.evidence[0][2])['when'] or ''):
        yield day + 'の' + fact.title


def extract(text, items):
    facts = facts_in(text)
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
