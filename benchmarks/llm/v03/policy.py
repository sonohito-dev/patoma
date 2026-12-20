"""Local, synthetic, single-episode policy. No registration API."""
import re
from harness import DATE, CLOCK, calendar_day, clock, apply

WAIT = 15
EDIT = re.compile('訂正|変更|代わる|代わり|取り消|取消|中止|キャンセル|やめる|じゃなく|間違')
CANCEL = re.compile('取り消|取消|中止|キャンセル|やめる')
UNKNOWN = re.compile('未定|まだ決まって|わかったら|分かったら')
CONFLICT = re.compile('ばっかり|勝手に|話したくない|やめよう|いい加減に|せいだ|もういい|うるさい')
DONE = re.compile('ありがとう|了解|助かった|解決した|大丈夫になった|おやすみ')
HELP = re.compile('助かる|教えて|提案して|手伝って|困った|知りたい|どうしよう|どうすれば')
SELF = re.compile('私が|僕が|しておく|やっておく|引き受け')
TASK = re.compile('までに|しないと|しておく|予約する|を買う|を返す|を準備|を出す')
FIELDS = ('kind', 'title', 'date', 'time', 'owner')


def sources(text):
    return {f's{i}': (speaker, line.strip()) for i, (speaker, line) in enumerate(
        re.findall(r'([AB]):\s*(.*?)(?=\s+[AB]:|$)', text), 1)}


def routing(text, meta, improved):
    """Offsets are seconds since first message in one synthetic burst."""
    from harness import route
    turns = list(sources(text).values())
    offsets = meta.get('offsets', [0]*len(turns))
    if len(turns) != len(offsets) or offsets[0] != 0 or any(
            not 0 <= b-a < WAIT for a, b in zip(offsets, offsets[1:])):
        raise ValueError('one burst required')
    last = turns[-1][1]
    if not improved:
        decision = route(text)
        reason = 'legacy'
    elif re.search('@'+re.escape(meta.get('name', 'Sora'))+r'(?![A-Za-z0-9_])', last, re.I):
        decision, reason = 'reply', 'explicit'
    elif meta.get('quiet'):
        decision, reason = 'skip', 'quiet'
    elif CONFLICT.search(text):
        decision, reason = 'skip', 'argument'
    elif DONE.search(last) and not HELP.search(last):
        decision, reason = 'skip', 'closed'
    elif not HELP.search(text):
        decision, reason = 'skip', 'no_help_signal'
    else:
        decision, reason = None, 'contextual'
    return dict(decision=decision, reason=reason, arrival=offsets[-1],
                wait=WAIT if decision is None else 0)


def values(line):
    return dict(date=[calendar_day(d).isoformat() for d in DATE.findall(line)],
                time=[clock(t) for t in CLOCK.finditer(line)])


def clarify(text, status):
    times = values(text)
    conflicts = [k for k, v in times.items() if len(set(v)) > 1]
    if conflicts:
        status = 'clear' if EDIT.search(text) and not CANCEL.search(text) else 'conflict'
    elif UNKNOWN.search(text) or re.search('あれ|何か|何だった', text):
        status = 'missing'
    question = None
    if status == 'conflict':
        field = {'date':'日付', 'time':'時刻'}.get(next(iter(conflicts), ''), '内容')
        question = f'{field}はどちらが正しいですか？'
    elif status == 'missing' and not UNKNOWN.search(text):
        question = '何をお願いしたいですか？' if 'お願い' in text else '何を用意しますか？' if '用意' in text else 'もう少し詳しく教えてもらえますか？'
    return dict(status=status, question=question)


def clauses(text):
    # Keep later fragments of a revision together, even across sentence stops.
    rows = []
    for sid, (speaker, line) in sources(text).items():
        for part in re.split(r'[。！？!？;；]|、(?:それから|あと|そして)', line):
            if not part:
                continue
            if rows and rows[-1][0] == sid and EDIT.search(rows[-1][2]) and re.match('期限|時刻|担当', part):
                rows[-1][2] += '。'+part
            else:
                rows.append([sid, speaker, part])
    return rows


def anchor(title):
    return re.sub(r'(?:を)?(?:買う|返す|準備する|準備|予約する|予約|する)$', '', title).strip()


def verify(item, rows):
    title = item['title'].strip()
    key = anchor(title)
    # Never accept a supplied source id, a loose bigram or an invented predicate.
    matches = [i for i, (_, _, part) in enumerate(rows)
               if len(key) >= 2 and title in part and not EDIT.search(part)]
    if len(matches) != 1:
        return dict(state='rejected', reason='nonunique_or_missing_evidence')
    index = matches[0]
    sid, speaker, part = rows[index]
    evidence = [rows[index]]
    issues = set()
    if re.search('ないよ|しないで|買わない|行かない|かも|だったら', part):
        issues.add('intent')
    if title in ('今日','明日','明後日','までに','私が','僕が') or DATE.fullmatch(title) or CLOCK.fullmatch(title):
        return dict(state='rejected', reason='no_subject')
    if re.search('(?:を買う|を返す|を準備|を予約|を出す)', part) and not re.search('を買う|を返す|を準備|を予約|を出す',title):
        issues.add('action')
    if re.search('(?:を買う|を返す|を準備|を予約|を出す).*(?:を買う|を返す|を準備|を予約|を出す)',part):
        issues.add('scope')
    result = dict(title=title, kind='task' if TASK.search(part) else item['kind'],
                  owner=speaker if SELF.search(part) else None)
    for j in range(index, len(rows)):
        src, who, line = rows[j]
        if j != index:
            if key not in line:
                if re.match(r'^(?:訂正[、。]?|やっぱり)?(?:私が|僕が|担当|期限|時刻|それ|中止|取り消し|明日|明後日|\d)', line) and (
                        EDIT.search(line) or re.fullmatch('(?:だよ|だね|だ|に|です|って聞いた|[、 ])*',
                                                          DATE.sub('', CLOCK.sub('', line)))):
                    if sum(not EDIT.search(r[2]) for r in rows[:j]) != 1:
                        issues.add('edit_target')
                        continue
                else:
                    continue
            evidence.append(rows[j])
            if '中止しない' in line or '取り消さない' in line:
                issues.add('intent')
            elif CANCEL.search(line):
                return dict(state='rejected', reason='cancelled', evidence=evidence)
            if re.search('担当.*[AB]|[AB]に変更|[AB]が代わ', line):
                result['owner'] = None
                issues.add('owner')
            elif SELF.search(line):
                if result['owner'] and result['owner'] != who and not EDIT.search(line):
                    issues.add('owner')
                    result['owner'] = None
                else:
                    result['owner'] = who
            elif '担当' in line or '代わ' in line:
                result['owner'] = None
                issues.add('owner')
        for field, candidates in values(line).items():
            if j != index and not candidates:
                continue
            if len(set(candidates)) > 1 or None in candidates or (
                    result.get(field) and candidates[0] != result[field] and not EDIT.search(line)):
                issues.add(field)
                result[field] = None
            else:
                result[field] = candidates[0] if candidates else None
        if j != index and EDIT.search(line) and not any(values(line).values()) and not SELF.search(line):
            issues.add('edit')
        if UNKNOWN.search(line):
            field = 'date' if '日付' in line else 'time'
            result[field] = None
            issues.add(field)
    if result['kind'] == 'event' and not result['date']:
        issues.add('date')
    if '来週' in part and not result['date']:
        issues.add('date')
    result.update(source_ids=list(dict.fromkeys(r[0] for r in evidence)), evidence=evidence,
                  state='needs_clarification' if issues else 'proposed', issues=sorted(issues))
    return result


def extract(text, items):
    rows = clauses(text)
    accepted, held, rejected = [], [], []
    seen = set()
    for i, item in enumerate(items):
        candidate = verify(item, rows)
        candidate['raw_index'] = i
        if candidate['state'] == 'rejected':
            rejected.append(candidate)
            continue
        identity = (tuple(candidate['evidence'][0]), anchor(candidate['title']))
        if identity in seen:
            rejected.append(dict(raw_index=i, state='rejected', reason='duplicate'))
            continue
        seen.add(identity)
        (held if candidate['issues'] else accepted).append(candidate)
    question = None
    if held and not any(UNKNOWN.search(r[2]) for r in held[0]['evidence']):
        field = dict(date='日付', time='時刻', owner='担当者').get(held[0]['issues'][0], '内容')
        question = f'「{held[0]["title"]}」の{field}を確認してもいいですか？'
    return dict(items=accepted, pending=held, rejected=rejected, question=question,
                approval_required=True)


def finish(task, text, raw, router, improved):
    if router and router['decision']:
        return dict(decision=router['decision']), []
    if raw is None:
        return None, ['invalid']
    if task == 'chat':
        return raw, []
    if improved and task == 'extract':
        result = extract(text, raw['items'])
        return result, result['pending'] + result['rejected']
    if improved and task == 'ambiguity':
        return clarify(text, raw['status']), []
    if improved and task == 'gate':
        return raw, []
    return apply(task, text, raw)
