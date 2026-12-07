"""Bounded, repeatable import of the dedicated isolated server's pickup outbox.

This is deliberately restricted to a fixed test directory. It is not a live
collector or a production event pipeline.
"""

import argparse
import hashlib
import hmac
import json
import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

TEST_DIR = (
    Path(__file__).resolve().parents[2] / "data" / "scenario_unexpected_drop_20261117"
)
MAX_BYTES = 16 * 1024 * 1024


def _digest(key, namespace, value):
    return hmac.new(key, f"{namespace}:{value}".encode(), hashlib.sha256).hexdigest()


def import_snapshot(source, conn, key):
    """Import complete JSONL rows atomically; identical EventId retries are ignored."""
    if len(key) < 32:
        raise ValueError("test pseudonym key too short")
    with source.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("isolated outbox exceeds snapshot limit")
    # Do not consume an unfinished row; a later snapshot can include it.
    lines = data.splitlines(keepends=True)
    partial = bool(lines and not lines[-1].endswith(b"\n"))
    if partial:
        lines.pop()
    candidates = []
    definitions = []
    for line in lines:
        if not line.strip():
            continue
        event = json.loads(line)
        if not isinstance(event, dict):
            raise TypeError("outbox line must be an object")
        if event.get("EventType") != "ItemPickupCommitted":
            continue
        event_id, char_id, drop_id, utc = (
            event.get(k) for k in ("EventId", "CharacterId", "DropId", "Utc")
        )
        if (
            not isinstance(event_id, str)
            or not isinstance(drop_id, str)
            or not isinstance(utc, str)
        ):
            raise TypeError("invalid isolated event")
        if (
            len(bytes.fromhex(event_id)) != 16
            or len(bytes.fromhex(drop_id)) != 16
            or type(char_id) is not int
            or char_id <= 0
        ):
            raise ValueError("invalid isolated identity")
        datetime.fromisoformat(utc)
        candidates.append(
            (
                _digest(key, "event", event_id.upper()),
                _digest(key, "actor", char_id),
                _digest(key, "drop", drop_id.upper()),
                utc,
            )
        )
        payload = event.get("Payload")
        if isinstance(payload, str):
            payload = json.loads(payload)
        monster = (
            payload.get("monsterDefinitionId") if isinstance(payload, dict) else None
        )
        item, version = event.get("ItemDefinitionId"), event.get("DropTableVersion")
        if all(type(value) is int and value > 0 for value in (monster, item, version)):
            definitions.append((candidates[-1][0], monster, item, version))
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS test_pickups (event_key TEXT PRIMARY KEY, actor_key TEXT NOT NULL, drop_key TEXT NOT NULL, occurred_utc TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS test_pickup_definitions (event_key TEXT PRIMARY KEY, monster_id INTEGER NOT NULL, item_id INTEGER NOT NULL, drop_version INTEGER NOT NULL)"
        )
        conn.execute("CREATE TABLE IF NOT EXISTS test_deleted_events (event_key TEXT PRIMARY KEY)")
        deleted = {row[0] for row in conn.execute("SELECT event_key FROM test_deleted_events")}
        inserted = 0
        for row in candidates:
            if row[0] in deleted:
                continue
            prior = conn.execute(
                "SELECT actor_key, drop_key, occurred_utc FROM test_pickups WHERE event_key=?",
                (row[0],),
            ).fetchone()
            if prior is not None:
                if tuple(prior) != row[1:]:
                    raise ValueError("conflicting outbox event identity")
                continue
            conn.execute("INSERT INTO test_pickups VALUES (?, ?, ?, ?)", row)
            inserted += 1
        for row in definitions:
            if row[0] in deleted:
                continue
            prior = conn.execute(
                "SELECT monster_id, item_id, drop_version FROM test_pickup_definitions WHERE event_key=?",
                (row[0],),
            ).fetchone()
            if prior is not None and tuple(prior) != row[1:]:
                raise ValueError("conflicting outbox definition")
            conn.execute(
                "INSERT OR IGNORE INTO test_pickup_definitions VALUES (?, ?, ?, ?)", row
            )
    return {
        "source": "isolated_test_outbox",
        "complete_pickup_rows": len(candidates),
        "inserted": inserted,
        "duplicates": len(candidates) - inserted,
        "partial_line": partial,
    }


def unexpected_drop_candidates(now=None, window_seconds=300):
    """Compare only fresh isolated pickup events with the Dusk v1 server baseline."""
    from gameops.scenarios.drop_definition_check import ISOLATED_DUSK_V1, compare_pickup

    now = now or datetime.now(UTC)
    status = collector_status(now)
    if status["status"] != "polling":
        return {"status": status["status"], "items": []}
    path = TEST_DIR / "isolated_pickups.sqlite3"
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as conn:
            rows = conn.execute(
                "SELECT p.actor_key,p.occurred_utc,d.monster_id,d.item_id,d.drop_version,p.event_key "
                "FROM test_pickups p LEFT JOIN test_pickup_definitions d ON d.event_key=p.event_key"
            ).fetchall()
        items = []
        missing = False
        for actor, occurred, monster, item, version, event_key in rows:
            stamp = datetime.fromisoformat(occurred)
            if stamp.tzinfo is None:
                raise ValueError("pickup time missing timezone")
            if not 0 <= (now - stamp).total_seconds() <= window_seconds:
                continue
            result = compare_pickup(
                {
                    "EventType": "ItemPickupCommitted",
                    "MonsterDefinitionId": monster,
                    "ItemDefinitionId": item,
                    "DropTableVersion": version,
                },
                ISOLATED_DUSK_V1,
            )
            if result["status"] == "unknown":
                missing = True
            elif result["status"] == "unexpected":
                items.append(
                    {
                        "actor": actor,
                        "occurred_utc": occurred,
                        "event_key": event_key,
                        **result,
                    }
                )
        return {"status": "incomplete" if missing else "polling", "items": items}
    except (sqlite3.Error, ValueError, OSError):
        return {"status": "error", "items": []}


def update_status(conn, status, detail=None):
    with conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS test_collector_status (id INTEGER PRIMARY KEY CHECK(id=1), status TEXT NOT NULL, updated_utc TEXT NOT NULL, detail TEXT)"
        )
        conn.execute(
            "INSERT INTO test_collector_status VALUES (1, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET status=excluded.status, updated_utc=excluded.updated_utc, detail=excluded.detail",
            (status, datetime.now(UTC).isoformat(), detail),
        )


def collect_once(source, conn, key):
    try:
        result = import_snapshot(source, conn, key)
    except (OSError, ValueError, TypeError, sqlite3.Error) as error:
        update_status(conn, "error", type(error).__name__)
        raise
    update_status(conn, "polling", "partial_line" if result["partial_line"] else None)
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Fixed-path isolated test pickup collector"
    )
    parser.add_argument(
        "--watch", action="store_true", help="Poll isolated outbox until interrupted"
    )
    parser.add_argument("--interval", type=int, default=5, choices=range(1, 61))
    parser.add_argument(
        "--max-polls",
        type=int,
        default=None,
        choices=range(1, 101),
        help="Stop after this many polls (test mode)",
    )
    args = parser.parse_args()
    source = TEST_DIR / "Logs" / "CombatItemOutbox.jsonl"
    key_path = TEST_DIR / "local_test_key.bin"
    if not source.is_file():
        database = TEST_DIR / "isolated_pickups.sqlite3"
        if database.is_file():
            with sqlite3.connect(database) as conn:
                update_status(conn, "error", "FileNotFoundError")
        raise SystemExit("Isolated outbox missing; no data imported.")
    # Keep one key for deterministic pseudonyms across repeated test imports.
    if not key_path.exists() and (TEST_DIR / "isolated_pickups.sqlite3").exists():
        raise SystemExit("Test pseudonym key missing; refusing to replace it.")
    if not key_path.exists():
        try:
            with key_path.open("xb") as key_file:
                key_file.write(os.urandom(32))
        except FileExistsError:
            pass
    key = key_path.read_bytes()
    conn = sqlite3.connect(TEST_DIR / "isolated_pickups.sqlite3")
    try:
        polls = 0
        while True:
            result = collect_once(source, conn, key)
            polls += 1
            print(json.dumps(result, ensure_ascii=True), flush=True)
            if not args.watch or (
                args.max_polls is not None and polls >= args.max_polls
            ):
                update_status(conn, "stopped", "bounded_complete")
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        update_status(conn, "stopped", "user_stopped")
    finally:
        conn.close()


def stored_count():
    path = TEST_DIR / "isolated_pickups.sqlite3"
    if not path.is_file():
        return None
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        return conn.execute("SELECT COUNT(*) FROM test_pickups").fetchone()[0]
    finally:
        conn.close()


def collector_status(now=None):
    path = TEST_DIR / "isolated_pickups.sqlite3"
    if not path.is_file():
        return {"status": "not_started"}
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='test_collector_status'"
        ).fetchone()
        row = (
            conn.execute(
                "SELECT status, updated_utc, detail FROM test_collector_status WHERE id=1"
            ).fetchone()
            if exists
            else None
        )
    finally:
        conn.close()
    if row is None:
        return {"status": "not_started"}
    status, updated, detail = row
    if status == "polling":
        age = (
            (now or datetime.now(UTC)) - datetime.fromisoformat(updated)
        ).total_seconds()
        if age < -10 or age > 130:
            status = "stale"
    return {"status": status, "updated_utc": updated, "detail": detail}


def pickup_candidates(rows, threshold=100, window_seconds=60):
    """Historical test-only candidates, using distinct drop IDs per actor."""
    from collections import defaultdict, deque

    grouped = defaultdict(list)
    for event_id, actor, drop, occurred in rows:
        dt = datetime.fromisoformat(occurred)
        if dt.tzinfo is None:
            raise ValueError("pickup time missing timezone")
        grouped[actor].append((dt, drop, event_id))
    alerts = []
    for actor, events in grouped.items():
        queue = deque()
        distinct = {}
        for occurred, drop, event_id in sorted(events):
            while queue and (occurred - queue[0][0]).total_seconds() > window_seconds:
                _, old_drop = queue.popleft()
                distinct[old_drop] -= 1
                if distinct[old_drop] == 0:
                    del distinct[old_drop]
            queue.append((occurred, drop))
            distinct[drop] = distinct.get(drop, 0) + 1
            if len(distinct) >= threshold:
                alerts.append(
                    {
                        "actor": actor,
                        "count": len(distinct),
                        "start": queue[0][0].isoformat(),
                        "end": occurred.isoformat(),
                        "last_event": event_id,
                    }
                )
                break
    return alerts


def stored_pickup_candidates():
    path = TEST_DIR / "isolated_pickups.sqlite3"
    if not path.is_file():
        return None
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT event_key, actor_key, drop_key, occurred_utc FROM test_pickups"
        ).fetchall()
        return pickup_candidates(rows)
    finally:
        conn.close()


def current_pickup_candidates(now=None, threshold=50, window_seconds=300):
    """Active candidates from the fixed isolated test source, never historical alerts."""
    now = now or datetime.now(UTC)
    status = collector_status(now)
    if status["status"] != "polling":
        return {"status": status["status"], "items": []}
    path = TEST_DIR / "isolated_pickups.sqlite3"
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as conn:
            rows = conn.execute(
                "SELECT event_key, actor_key, drop_key, occurred_utc FROM test_pickups"
            ).fetchall()
        recent = []
        for row in rows:
            occurred = datetime.fromisoformat(row[3])
            if occurred.tzinfo is None:
                raise ValueError("pickup time missing timezone")
            age = (now - occurred).total_seconds()
            if 0 <= age <= window_seconds:
                recent.append(row)
        return {
            "status": "polling",
            "items": pickup_candidates(recent, threshold, window_seconds),
        }
    except (sqlite3.Error, ValueError, OSError):
        return {"status": "error", "items": []}


if __name__ == "__main__":
    main()
