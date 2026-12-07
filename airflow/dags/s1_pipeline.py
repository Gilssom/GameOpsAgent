"""Pure validation and aggregation for isolated committed pickup snapshots."""
from datetime import datetime, timezone
import re


def aggregate(payload, now=None):
    now = now or datetime.now(timezone.utc)
    if not isinstance(payload, dict) or set(payload) != {'schema', 'source', 'exported_utc', 'events'}:
        raise ValueError('invalid snapshot shape')
    if payload['schema'] != 1 or payload['source'] != 'isolated_pie':
        raise ValueError('unexpected source')
    exported = datetime.fromisoformat(payload['exported_utc'])
    if exported.tzinfo is None or not -10 <= (now - exported).total_seconds() <= 120:
        raise ValueError('snapshot stale or invalid')
    events = payload['events']
    if not isinstance(events, list) or len(events) > 100000:
        raise ValueError('invalid event count')
    seen, days = {}, {}
    for event in events:
        if not isinstance(event, dict) or set(event) != {'event_key','occurred_utc','monster_id','item_id','drop_version'}:
            raise ValueError('invalid event')
        key = event['event_key']
        if not isinstance(key, str) or not re.fullmatch('[0-9a-f]{64}', key):
            raise ValueError('invalid event key')
        if key in seen:
            if seen[key] != event:
                raise ValueError('conflicting duplicate event')
            continue
        if type(event['monster_id']) is not int or event['monster_id'] != 1 or type(event['drop_version']) is not int or event['drop_version'] != 1 or type(event['item_id']) is not int or event['item_id'] <= 0:
            raise ValueError('unknown definition: aggregation refused')
        occurred = datetime.fromisoformat(event['occurred_utc'].replace('Z', '+00:00'))
        if occurred.tzinfo is None or occurred > now:
            raise ValueError('invalid occurrence time')
        day = occurred.astimezone(timezone.utc).date().isoformat()
        count = days.setdefault(day, {'date': day, 'pickups': 0, 'unexpected': 0})
        count['pickups'] += 1
        count['unexpected'] += int(event['item_id'] != 20001)
        seen[key] = event
        if len(days) > 366:
            raise ValueError('too many aggregate days')
    return [days[day] for day in sorted(days)]
