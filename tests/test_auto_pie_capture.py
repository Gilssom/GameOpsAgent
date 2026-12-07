import io
import sqlite3
import time
from datetime import datetime, timezone

from PIL import Image

from gameops.scenarios import auto_pie_capture as capture, isolated_outbox_store as store, screen_evidence


def test_capture_requires_matching_drop_player_and_time(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'TEST_DIR', tmp_path)
    monkeypatch.setattr(screen_evidence, 'TEST_DIR', tmp_path)
    key = b'a' * 32
    (tmp_path / 'local_test_key.bin').write_bytes(key)
    drop, actor = 'AB' * 16, 42
    stamp = int(time.time())
    event = 'f' * 64
    with sqlite3.connect(tmp_path / 'isolated_pickups.sqlite3') as db:
        db.execute('CREATE TABLE test_pickups (event_key TEXT,actor_key TEXT,drop_key TEXT,occurred_utc TEXT)')
        db.execute('CREATE TABLE test_pickup_definitions (event_key TEXT,monster_id INTEGER,item_id INTEGER,drop_version INTEGER)')
        db.execute('CREATE TABLE test_drop_investigations (event_key TEXT,status TEXT)')
        db.execute('INSERT INTO test_pickups VALUES (?,?,?,?)', (event, store._digest(key, 'actor', actor), store._digest(key, 'drop', drop), datetime.fromtimestamp(stamp, timezone.utc).isoformat()))
        db.execute('INSERT INTO test_pickup_definitions VALUES (?,1,20003,1)', (event,))
        db.execute("INSERT INTO test_drop_investigations VALUES (?,'completed')", (event,))
    image = io.BytesIO()
    Image.new('RGB', (10, 10)).save(image, format='PNG')
    (tmp_path / f'{drop}_43_{stamp}.png').write_bytes(image.getvalue())
    assert capture.attach_matching_captures(tmp_path) == 0
    good = tmp_path / f'{drop}_{actor}_{stamp}.png'
    good.write_bytes(image.getvalue())
    assert capture.attach_matching_captures(tmp_path) == 1
    assert not good.exists()
    assert len(screen_evidence.list_images(event)) == 1
    assert capture.attach_matching_captures(tmp_path) == 0
