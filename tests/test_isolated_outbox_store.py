import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from gameops.scenarios.isolated_outbox_store import (
    collect_once,
    import_snapshot,
    pickup_candidates,
)


def test_import_is_idempotent_and_omits_raw_identity(tmp_path):
    path = tmp_path / "outbox.jsonl"
    row = {
        "EventType": "ItemPickupCommitted",
        "EventId": "01" * 16,
        "CharacterId": 1234,
        "DropId": "02" * 16,
        "Utc": "2026-11-16T00:00:00.000000Z",
    }
    path.write_text(
        json.dumps(row) + "\n" + json.dumps(row) + "\n" + '{"partial":',
        encoding="utf-8",
    )
    conn = sqlite3.connect(":memory:")
    first = import_snapshot(path, conn, b"a" * 32)
    assert (first["inserted"], first["duplicates"], first["partial_line"]) == (
        1,
        1,
        True,
    )
    assert import_snapshot(path, conn, b"a" * 32)["inserted"] == 0
    saved = conn.execute("SELECT * FROM test_pickups").fetchall()
    assert len(saved) == 1 and all("1234" not in str(value) for value in saved[0])
    path.write_text(json.dumps(dict(row, CharacterId=999)) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="conflicting"):
        import_snapshot(path, conn, b"a" * 32)
    assert conn.execute("SELECT COUNT(*) FROM test_pickups").fetchone()[0] == 1


def test_deleted_event_does_not_reappear_from_outbox(tmp_path):
    row = {"EventType": "ItemPickupCommitted", "EventId": "01" * 16,
           "CharacterId": 10, "DropId": "02" * 16, "Utc": "2026-11-16T00:00:00Z",
           "ItemDefinitionId": 20003, "DropTableVersion": 1,
           "Payload": {"monsterDefinitionId": 1}}
    path = tmp_path / "outbox.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with sqlite3.connect(":memory:") as conn:
        import_snapshot(path, conn, b"a" * 32)
        event_key = conn.execute("SELECT event_key FROM test_pickups").fetchone()[0]
        conn.execute("INSERT INTO test_deleted_events VALUES (?)", (event_key,))
        conn.execute("DELETE FROM test_pickup_definitions")
        conn.execute("DELETE FROM test_pickups")
        assert import_snapshot(path, conn, b"a" * 32)["inserted"] == 0
        assert conn.execute("SELECT count(*) FROM test_pickups").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM test_pickup_definitions").fetchone()[0] == 0


def test_historical_candidates_distinguish_unique_drops():
    start = datetime(2026, 11, 16, tzinfo=UTC)
    rows = [
        (str(i), "actor", str(i), (start + timedelta(milliseconds=i * 500)).isoformat())
        for i in range(100)
    ]
    assert pickup_candidates(rows[:99]) == []
    assert pickup_candidates(rows)[0]["count"] == 100
    assert (
        pickup_candidates(rows[:99] + [("new", "actor", "0", start.isoformat())]) == []
    )
    assert (
        pickup_candidates(
            [
                (
                    str(i),
                    "actor",
                    str(i),
                    (start + timedelta(seconds=i * 61)).isoformat(),
                )
                for i in range(100)
            ]
        )
        == []
    )


def test_missing_file_marks_collector_error(tmp_path):
    conn = sqlite3.connect(":memory:")
    with pytest.raises(FileNotFoundError):
        collect_once(tmp_path / "missing", conn, b"a" * 32)
    assert conn.execute(
        "SELECT status, detail FROM test_collector_status"
    ).fetchone() == ("error", "FileNotFoundError")


def test_unexpected_drop_requires_committed_event_and_versioned_definition(
    tmp_path, monkeypatch
):
    from gameops.scenarios import isolated_outbox_store as store

    monkeypatch.setattr(store, "TEST_DIR", tmp_path)
    now = datetime.now(UTC)
    row = {
        "EventType": "ItemPickupCommitted",
        "EventId": "01" * 16,
        "CharacterId": 1234,
        "DropId": "02" * 16,
        "Utc": now.isoformat(),
        "ItemDefinitionId": 20003,
        "DropTableVersion": 1,
        "Payload": {"schemaVersion": 1, "monsterDefinitionId": 1},
    }
    path = tmp_path / "outbox.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with sqlite3.connect(tmp_path / "isolated_pickups.sqlite3") as conn:
        assert store.import_snapshot(path, conn, b"a" * 32)["inserted"] == 1
        assert store.import_snapshot(path, conn, b"a" * 32)["inserted"] == 0
        store.update_status(conn, "polling")
        result = store.unexpected_drop_candidates(now + timedelta(seconds=1))
        assert result["status"] == "polling"
        assert len(result["items"]) == 1 and result["items"][0]["item_id"] == 20003
        assert "1234" not in str(result)
        conn.execute("UPDATE test_pickup_definitions SET drop_version=2")
        conn.commit()
        result = store.unexpected_drop_candidates(now + timedelta(seconds=1))
        assert result == {"status": "incomplete", "items": []}
        store.update_status(conn, "stopped")
    assert (
        store.unexpected_drop_candidates(now + timedelta(seconds=1))["status"]
        == "stopped"
    )


def test_current_candidates_ignore_old_and_stopped_collector(tmp_path, monkeypatch):
    from gameops.scenarios import isolated_outbox_store as store

    monkeypatch.setattr(store, "TEST_DIR", tmp_path)
    now = datetime.now(UTC)
    db = sqlite3.connect(tmp_path / "isolated_pickups.sqlite3")
    db.execute(
        "CREATE TABLE test_pickups (event_key TEXT, actor_key TEXT, drop_key TEXT, occurred_utc TEXT)"
    )
    rows = [
        (str(i), "actor", str(i), (now - timedelta(seconds=i)).isoformat())
        for i in range(50)
    ]
    db.executemany("INSERT INTO test_pickups VALUES (?, ?, ?, ?)", rows)
    db.commit()
    store.update_status(db, "polling")
    assert (
        store.current_pickup_candidates(now + timedelta(seconds=1))["items"][0]["count"]
        == 50
    )
    assert store.current_pickup_candidates(now + timedelta(seconds=301))["items"] == []
    store.update_status(db, "stopped")
    assert store.current_pickup_candidates(now + timedelta(seconds=1)) == {
        "status": "stopped",
        "items": [],
    }
    db.close()
