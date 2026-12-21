"""Resolve revision clauses against immutable source clauses before accepting approvals."""
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo
from dataclasses import dataclass

from . import evidence


# Keep the introductory 「訂正、」 with its clause; offsets refer to the original text.
CLAUSE = re.compile(r'((?:訂正[、,]|[^。！？!?、,\r\n])+)([。！？!?、,\r\n]?)')
QUALIFIER = re.compile(rf'^(?P<day>{evidence.DATE_PART})?(?P<clock>{evidence.CLOCK_PART})?の')
GROUP = re.compile(r'^(?:両方|双方|どちらも|いずれも|全部|すべて|全件|[一二三四五六七八九十0-9]+(?:件|つ))(?:ともに|とも|共|を|は|も)?')
OPERATIONS = (evidence.UPDATE, evidence.CANCEL, evidence.TRANSFER, evidence.ASSIGN,
              evidence.NEGATED_CANCEL)


TOKYO = ZoneInfo('Asia/Tokyo')


def local_day(timestamp):
    return datetime.fromtimestamp(timestamp,TOKYO).date()


@dataclass
class Reference:
    subject: str
    operation: str
    day: str | None
    clock: str | None
    group: bool
    exclusive: bool
    valid_selector: bool


def reference(quote, today):
    line = quote.removeprefix('訂正').lstrip('、')
    when = QUALIFIER.match(line)
    day = clock = None
    valid_selector = True
    if when and any(when.groups()):
        if when['day']:
            day = evidence.calendar_day(when['day'], today).isoformat()
        if when['clock']:
            clock = evidence.clock(evidence.CLOCK.fullmatch(when['clock']))
            valid_selector = clock is not None
        line = line[when.end():]
    group = GROUP.match(line)
    if group:
        line = line[group.end():]
    # Match a whole operation. The prefix is reference text, never part of its new value.
    for pos in range(len(line)):
        tail = line[pos:]
        negated = evidence.NEGATED_EDIT.fullmatch(tail)
        if (any(pattern.fullmatch(tail) for pattern in OPERATIONS) or
                (negated and any(p.fullmatch(negated['edit']) for p in (evidence.UPDATE,evidence.ASSIGN)))):
            subject = line[:pos].removesuffix('の').removesuffix('を').removesuffix('は')
            exclusive = subject.endswith('だけ')
            subject = subject.removesuffix('だけ')
            return Reference(subject, tail.lstrip('はを'), day, clock, bool(group), exclusive, valid_selector)
    return Reference(line, '', day, clock, bool(group), False, valid_selector)


def prior_scope(db, message):
    rows = db.execute("""SELECT j.root,j.anchor,j.seq,j.unresolved FROM extraction_jobs j
                         WHERE j.message=?""",(message,)).fetchall()
    keys = set()
    for row in rows:
        if row['unresolved']:
            keys.update(map(tuple, db.execute('SELECT root,anchor FROM uncertain_targets WHERE seq=?',(row['seq'],))))
        elif row['anchor'] is None:
            keys.update(map(tuple, db.execute('SELECT root,anchor FROM source_cases WHERE root=?',(row['root'],))))
        else:
            keys.add((row['root'],row['anchor']))
    return keys


def temporal_match(db, case, ref):
    """A changed or unresolved selector remains possible but cannot prove identity."""
    known = True
    for column, value in [('day',ref.day),('clock',ref.clock)]:
        if value is None:
            continue
        key = (case['root'],case['anchor'])
        values = {case[column]}
        if db.execute('SELECT 1 FROM proposals WHERE root=? AND anchor IS NULL',(case['root'],)).fetchone():
            values.add(None)
        for row in db.execute("""SELECT j.operation,m.created FROM extraction_jobs j JOIN messages m
                              ON m.id=j.message WHERE (j.root=? AND j.anchor=?) OR EXISTS
                              (SELECT 1 FROM uncertain_targets u WHERE u.seq=j.seq AND u.root=? AND u.anchor=?)""",
                              (*key,*key)):
            update = evidence.UPDATE.fullmatch(row['operation'])
            if update:
                token = update['when']
                if column=='clock' and (match := evidence.CLOCK.fullmatch(token)):
                    values.add(evidence.clock(match))
                if column=='day' and evidence.DATE.fullmatch(token):
                    values.add(evidence.calendar_day(token,local_day(row['created'])).isoformat())
        row = db.execute('SELECT draft FROM proposals WHERE root=? AND anchor=?',key).fetchone()
        if row:
            values.add(json.loads(row['draft'])[column] or None)
        item = db.execute('SELECT i.day,i.clock FROM items i JOIN proposals p ON i.id=p.id WHERE p.root=? AND p.anchor=?',key).fetchone()
        if item:
            values.add(item[column] or None)
        if value not in values and None not in values:
            return False, False
        known &= values == {value}
    return True, known


def route_clause(db, quote, today, previous, local, question, previous_message):
    ref = reference(quote,today)
    cases = db.execute('SELECT * FROM source_cases').fetchall()
    scope = previous | local
    subject = ref.subject
    explicit = bool(subject and subject not in ('それ','これ','あれ'))
    coordinated = False
    if explicit:
        # Each coordinated subject has an independent set of possible referents.
        exact = any(subject in (c['title'], c['object']) for c in cases)
        coordinated = not exact and 'と' in subject
        names = subject.split('と') if coordinated else [subject]
        targets = [c for c in cases if c['title'] in names or c['object'] in names]
        if not targets and not ref.operation:
            targets = [c for c in cases if any(subject.startswith(n + particle)
                       for n in (c['title'],c['object']) for particle in ('は','を','の'))]
    elif ref.group:
        focus = set(local if len(local)>=2 else previous)
        if len(focus)<2:
            focus.update(local)
        if len(focus)<2 and previous_message:
            earlier = db.execute("""SELECT message FROM extraction_jobs WHERE seq <
                (SELECT min(seq) FROM extraction_jobs WHERE message=?)
                GROUP BY message ORDER BY max(seq) DESC""",(previous_message,))
            for row in earlier:
                focus.update(prior_scope(db,row[0]))
                if len(focus)>=2:
                    break
        targets = [c for c in cases if (c['root'],c['anchor']) in focus]
    else:
        targets = cases
    possible = set()
    verified = set()
    for case in targets:
        possible_match, certain = temporal_match(db,case,ref)
        if possible_match:
            key = (case['root'],case['anchor'])
            possible.add(key)
            if certain:
                verified.add(key)
    if not possible and not ref.operation:
        possible = scope
    if (len(possible)==1 and possible==verified and not question and ref.valid_selector and ref.operation
            and not ref.group and not coordinated and (explicit or possible <= scope)):
        return ref, possible.pop(), set()
    return ref, None, possible
