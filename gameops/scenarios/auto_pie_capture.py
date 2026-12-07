"""Correlate opt-in local PIE viewport captures with committed isolated incidents."""

import argparse
import hashlib
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from gameops.scenarios import isolated_outbox_store as store, screen_evidence

CAPTURE_DIR = Path(
    os.environ.get(
        "S1_PIE_CAPTURE_DIR",
        str(Path(__file__).resolve().parents[2] / "data" / "pie_captures"),
    )
)
_NAME = re.compile(r"^([0-9a-fA-F]{32})_([1-9][0-9]{0,19})_([0-9]{10})\.png$")


def attach_matching_captures(directory=CAPTURE_DIR, *, on_attached=None):
    """Fail closed on unmatched, ambiguous, stale, or non-isolated events."""
    if not directory.is_dir():
        return 0
    keyfile = store.TEST_DIR / "local_test_key.bin"
    dbfile = store.TEST_DIR / "isolated_pickups.sqlite3"
    if not keyfile.is_file() or not dbfile.is_file():
        return 0
    key = keyfile.read_bytes()
    if len(key) < 32:
        return 0
    with sqlite3.connect(dbfile.as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute(
            "SELECT p.event_key,p.actor_key,p.drop_key,p.occurred_utc "
            "FROM test_pickups p JOIN test_drop_investigations i ON i.event_key=p.event_key "
            "JOIN test_pickup_definitions d ON d.event_key=p.event_key "
            "WHERE i.status='completed' AND d.monster_id=1 AND d.item_id=20003 AND d.drop_version=1"
        ).fetchall()
    attached = 0
    for path in directory.glob("*.png"):
        m = _NAME.fullmatch(path.name)
        if not m or path.is_symlink():
            continue
        drop, character, stamp = m.groups()
        capture_time = int(stamp)
        if not 0 <= time.time() - capture_time <= 300:
            continue
        actor_key = store._digest(key, "actor", int(character))
        drop_key = store._digest(key, "drop", drop.upper())
        matches = []
        for event, actor, actual_drop, occurred in rows:
            dt = datetime.fromisoformat(occurred.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                continue
            if actor == actor_key and actual_drop == drop_key and abs(dt.timestamp() - capture_time) <= 30:
                matches.append(event)
        if len(matches) != 1 or not screen_evidence._known_incident(matches[0]):
            continue
        try:
            if path.stat().st_size > screen_evidence.MAX_BYTES:
                continue
            data = path.read_bytes()
            event = matches[0]
            screen_evidence.attach_image(event, data)
            digest = hashlib.sha256(data).hexdigest()
            with sqlite3.connect(store.TEST_DIR / "screen_evidence.sqlite3") as db:
                db.execute("CREATE TABLE IF NOT EXISTS pie_capture_provenance (event_key TEXT NOT NULL,sha256 TEXT NOT NULL,captured_utc TEXT NOT NULL,method TEXT NOT NULL,PRIMARY KEY(event_key,sha256))")
                db.execute("INSERT OR IGNORE INTO pie_capture_provenance VALUES (?,?,?,?)", (event, digest, datetime.fromtimestamp(capture_time, timezone.utc).isoformat(), "local_pie_viewport"))
            path.unlink()
            attached += 1
            if on_attached:
                on_attached(event, digest)
        except (OSError, ValueError, sqlite3.Error):
            continue
    return attached


def main():
    parser = argparse.ArgumentParser(description="Attach opt-in local PIE captures; no external calls")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--openai-once", action="store_true", help="Explicit opt-in: at most one paid focused vision call for a newly attached capture")
    args = parser.parse_args()
    calls = 0
    def analyze(event, digest):
        nonlocal calls
        if not args.openai_once or calls:
            return
        from gameops.scenarios.screen_vision import analyze_once
        from gameops.investigations.openai_gateway import OpenAIResponsesModel, build_openai_client
        from gameops.storage.database import create_agent_engine
        calls = 1  # A failure or uncertain request is never automatically retried.
        engine = create_agent_engine()
        try:
            ok = analyze_once(event, digest, OpenAIResponsesModel(engine, build_openai_client(timeout_seconds=45.0)), focus=True)
            print("Focused vision completed." if ok else "Focused vision did not complete; no automatic retry.", flush=True)
        finally:
            engine.dispose()
    while True:
        count = attach_matching_captures(on_attached=analyze)
        if count:
            print(f"Attached {count} isolated PIE capture(s).", flush=True)
        if not args.watch or calls:
            break
        time.sleep(2)


if __name__ == "__main__":
    main()
