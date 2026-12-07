import importlib.util
import json
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest
from gameops.scenarios.airflow_export import export_once

spec = importlib.util.spec_from_file_location('s1_pipeline', Path(__file__).resolve().parents[1] / 'airflow/dags/s1_pipeline.py')
pipeline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pipeline)


def event(key='a', item=20003):
    return {'event_key': key * 64, 'occurred_utc': '2026-11-17T10:00:00+00:00',
            'monster_id': 1, 'item_id': item, 'drop_version': 1}


def payload(rows):
    return {'schema': 1, 'source': 'isolated_pie', 'exported_utc': '2026-11-17T10:00:00+00:00', 'events': rows}


def test_isolated_aggregation_deduplicates_and_rejects_bad_data():
    now = datetime(2026, 11, 17, 10, 0, 10, tzinfo=timezone.utc)
    rows = [event(), event(), event('b', 20001)]
    assert pipeline.aggregate(payload(rows), now) == [{'date': '2026-11-17', 'pickups': 2, 'unexpected': 1}]
    with pytest.raises(ValueError, match='conflicting'): pipeline.aggregate(payload([event(), event(item=20001)]), now)
    with pytest.raises(ValueError, match='unknown definition'): pipeline.aggregate(payload([dict(event(), drop_version=2)]), now)
    with pytest.raises(ValueError, match='stale'): pipeline.aggregate(payload(rows), now + timedelta(minutes=3))


def test_export_omits_player_and_drop_identifiers(tmp_path):
    db = tmp_path / 'events.sqlite3'
    with sqlite3.connect(db) as c:
        c.execute('CREATE TABLE test_pickups(event_key TEXT,actor_key TEXT,drop_key TEXT,occurred_utc TEXT)')
        c.execute('CREATE TABLE test_pickup_definitions(event_key TEXT,monster_id INTEGER,item_id INTEGER,drop_version INTEGER)')
        c.execute('INSERT INTO test_pickups VALUES(?,?,?,?)', ('a'*64, 'actor-secret', 'drop-secret', '2026-11-17T10:00:00Z'))
        c.execute('INSERT INTO test_pickup_definitions VALUES(?,1,20003,1)', ('a'*64,))
    assert export_once(db, tmp_path / 'export') == 1
    raw = (tmp_path / 'export' / 'isolated_pickups.json').read_text()
    assert 'actor-secret' not in raw and 'drop-secret' not in raw
    assert json.loads(raw)['source'] == 'isolated_pie'
