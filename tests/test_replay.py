import json

from gameops.collection.replay import parse_snapshot, rule_deltas


def record(**changes):
    result = {
        "schema": 1,
        "pid": 12,
        "boot_utc_ms": 100,
        "utc_ms": 500,
        "db_empty_total": 2,
        "invalid_frames_total": 1,
    }
    result.update(changes)
    return result


def test_replay_preserves_optional_fields_and_rejects_partial_or_malformed(tmp_path):
    path = tmp_path / "metrics.jsonl"
    payload = record(account_name="sensitive", unknown_payload="secret")
    path.write_bytes(
        (json.dumps(payload) + "\n{bad}\n" + json.dumps(record(utc_ms=600))).encode()
    )
    parsed = parse_snapshot(path)
    assert len(parsed.records) == 1
    assert parsed.invalid_lines == [(2, "invalid_record"), (3, "incomplete_line")]
    assert "account_name" not in parsed.records[0][1]
    assert "unknown_payload" not in parsed.records[0][1]
    assert "job_wait_count" not in parsed.records[0][1]


def test_rule_deltas_do_not_treat_absent_reset_or_reverse_as_events():
    previous = record()
    assert rule_deltas(
        previous, record(utc_ms=600, db_empty_total=4, invalid_frames_total=2)
    ) == [("db_empty_total", 2), ("invalid_frames_total", 1)]
    assert rule_deltas(previous, record(utc_ms=400, db_empty_total=9)) == []
    assert rule_deltas(previous, record(utc_ms=600, db_empty_total=0)) == []
    no_field = record(utc_ms=600)
    del no_field["invalid_frames_total"]
    assert rule_deltas(previous, no_field) == []


def test_packet_allowlist_and_numeric_values(tmp_path):
    path = tmp_path / "metrics.jsonl"
    good = record(
        packet_counts={"1000": 3}, rooms=[{"region": 1, "players": 2, "secret": "x"}]
    )
    bad = record(db_empty_total=True)
    path.write_text(json.dumps(good) + "\n" + json.dumps(bad) + "\n", encoding="utf-8")
    parsed = parse_snapshot(path)
    assert parsed.records[0][1]["rooms"] == [{"region": 1, "players": 2}]
    assert parsed.invalid_lines == [(2, "invalid_record")]
