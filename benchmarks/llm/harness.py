"""Pure functions for synthetic proposals. No storage or tool execution."""
import datetime as dt
import re

TODAY = dt.date(2026, 4, 6)
DAYS = '月火水木金土日'
DATE = re.compile(r'今日|明後日|明日|昨日|(?:今週の|来週の)?[月火水木金土日]曜日')
CLOCK = re.compile(r'(?:(午前|午後))?(\d{1,2})(?:時|:)(\d{1,2})?分?')


def route(text):
    if re.search(r'@Sora(?!\w)', text, re.I):
        return 'reply'
    if re.search(r'(?:ありがとう|了解|助かった)[。！!\s]*$', text):
        return 'skip'
    return None


def calendar_day(token):
    delta = {'今日': 0, '明日': 1, '明後日': 2, '昨日': -1}
    if token in delta:
        return TODAY + dt.timedelta(days=delta[token])
    weekday = DAYS.index(token[-3])
    offset = weekday - TODAY.weekday()
    if token.startswith('来週'):
        offset += 7
    elif not token.startswith('今週'):
        offset %= 7
    return TODAY + dt.timedelta(days=offset)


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


def expiry(text):
    limits = {'今日だけ': 1, '明日まで': 2, '今週だけ': 7 - TODAY.weekday(),
              '今週限り': 7 - TODAY.weekday(), '今週まで': 7 - TODAY.weekday()}
    for phrase, days in limits.items():
        if phrase in text:
            return (TODAY + dt.timedelta(days=days)).isoformat()
    return None


def extract(text, items):
    turns = re.findall(r'([AB]):\s*(.*?)(?=\s+[AB]:|$)', text)
    if not items or len(turns) != len(items):
        return [], ['item_count']
    proposals, holds = [], []
    for i, (item, (speaker, line)) in enumerate(zip(items, turns)):
        quote = item.get('source', line).strip()
        quote = re.sub(r'^[AB]:\s*', '', quote)
        title = item['title']
        overlap = any(title[j:j+2] in line for j in range(len(title)-1))
        if not quote or quote not in line or not overlap:
            holds.append([i, 'unverified_source'])
            continue
        dates = DATE.findall(line)
        times = list(CLOCK.finditer(line))
        if len(dates) > 1 or len(times) > 1 or (times and clock(times[0]) is None):
            holds.append([i, 'ambiguous_datetime'])
            continue
        date = calendar_day(dates[0]).isoformat() if dates else None
        time = clock(times[0]) if times else None
        owner = speaker if re.search('私が|僕が|しておく|やっておく|引き受け', line) else None
        kind = item['kind']
        if re.search('までに|しないと|しておく|予約する|を買う', line):
            kind = 'task'
        for field, value in [('owner', owner), ('time', time), ('date', date)]:
            if value is None and (item[field] or (field == 'date' and '来週' in line)):
                holds.append([i, field])
        proposals.append(dict(kind=kind, title=title, date=date, time=time,
                              owner=owner, source=line, speaker=speaker))
    return proposals, holds


def apply(task, text, data):
    if task == 'gate':
        return {'decision': route(text) or data['decision']}, []
    if task == 'extract':
        items, holds = extract(text, data['items'])
        return {'items': items}, holds
    if task == 'memory':
        end = expiry(text)
        if end and data['category'] not in ('skip','sensitive'):
            return dict(data, category='temporary', expires_exclusive=end), []
    return data, []
