"""Read only the dedicated local test probe and server outbox, never GameDB."""

import hashlib
import json
from pathlib import Path

TEST_DIR = Path(__file__).resolve().parents[2] / "data" / "scenario_isolated_20261116"
MAX_BYTES = 16 * 1024 * 1024


def summarize(report, outbox):
    if report.get("source") != "isolated_test_client_observation":
        raise ValueError("unexpected source")
    events = report.get("events")
    if not isinstance(events, list):
        raise TypeError("invalid probe events")
    auth = [
        e
        for e in events
        if e.get("kind") == "authentication" and e.get("outcome") == "accepted"
    ]
    pickup = [
        e
        for e in events
        if e.get("kind") == "pickup" and e.get("outcome") == "accepted"
    ]
    matched = set()
    for event in outbox:
        if event.get("EventType") != "ItemPickupCommitted":
            continue
        try:
            drop_bytes = bytes.fromhex(event.get("DropId") or "")
        except (TypeError, ValueError):
            continue
        if len(drop_bytes) != 16 or not event.get("EventId"):
            continue
        digest = hashlib.sha256(drop_bytes).hexdigest()
        if any(row.get("drop_digest") == digest for row in pickup):
            matched.add(event["EventId"])
    return {
        "source": "격리 서버 시험",
        "probe_status": report.get("status", "unknown"),
        "auth_count": len(auth),
        "auth_times": [e.get("observed_utc") for e in auth],
        "pickup_responses": len(pickup),
        "pickup_outbox_matches": len(matched),
        "pickup_times": [e.get("observed_utc") for e in pickup],
    }


def load_evidence():
    report_path = TEST_DIR / "probe_results.json"
    outbox_path = TEST_DIR / "Logs" / "CombatItemOutbox.jsonl"
    if not report_path.is_file():
        return None
    if report_path.stat().st_size > MAX_BYTES or (
        outbox_path.exists() and outbox_path.stat().st_size > MAX_BYTES
    ):
        raise ValueError("isolated evidence size limit exceeded")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    rows = []
    if outbox_path.exists():
        for line in outbox_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return summarize(report, rows)
