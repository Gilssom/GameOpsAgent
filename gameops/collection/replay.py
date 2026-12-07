import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import insert, select
from sqlalchemy.dialects.mysql import insert as mysql_insert

from gameops.storage.schema import alerts, collections, issues, runs, samples, sources

MAX_BYTES = 50 * 1024 * 1024
# Fixed allowlist: do not store arbitrary fields, account names, payloads or log text.
INT_FIELDS = {
    "schema",
    "pid",
    "boot_utc_ms",
    "utc_ms",
    "uptime_ms",
    "sessions",
    "connected_total",
    "disconnected_total",
    "recv_packets_total",
    "recv_bytes_total",
    "sent_bytes_total",
    "dispatch_failed_total",
    "invalid_frames_total",
    "dispatch_us_total",
    "db_capacity",
    "db_available",
    "db_pop_total",
    "db_empty_total",
    "db_checkout_completed_total",
    "db_checkout_us_total",
    "login_account_db_empty_total",
    "login_character_db_empty_total",
    "login_hash_count",
    "login_hash_us_total",
    "job_wait_count",
    "job_wait_us_total",
    "combat_accepted_total",
    "combat_rejected_total",
    "monster_hits_total",
    "process_cpu_100ns_total",
    "process_working_set_bytes",
}
BUCKETS = {
    "dispatch_us_buckets",
    "db_checkout_us_buckets",
    "login_hash_us_buckets",
    "job_wait_us_buckets",
}
COUNTERS = ("db_empty_total", "invalid_frames_total")


@dataclass(frozen=True)
class Parsed:
    source_id: str
    byte_count: int
    line_count: int
    records: list
    invalid_lines: list


def parse_snapshot(path: Path) -> Parsed:
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    return parse_snapshot_bytes(data)


def parse_snapshot_bytes(data: bytes) -> Parsed:
    if len(data) > MAX_BYTES:
        raise ValueError("Snapshot exceeds 50 MiB limit")
    records, invalid = [], []
    lines = data.splitlines(keepends=True)
    for number, raw in enumerate(lines, 1):
        if not raw.endswith(b"\n"):
            invalid.append((number, "incomplete_line"))
            continue
        try:
            obj = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(obj, dict):
                raise TypeError("not an object")
            cleaned = {}
            for key in INT_FIELDS:
                if key in obj:
                    value = obj[key]
                    if (
                        isinstance(value, bool)
                        or not isinstance(value, int)
                        or not 0 <= value <= 2**63 - 1
                    ):
                        raise ValueError("invalid metric")
                    cleaned[key] = value
            for key in BUCKETS:
                if key in obj:
                    value = obj[key]
                    if (
                        not isinstance(value, list)
                        or len(value) != 8
                        or any(
                            isinstance(v, bool)
                            or not isinstance(v, int)
                            or not 0 <= v <= 2**63 - 1
                            for v in value
                        )
                    ):
                        raise ValueError("invalid bucket")
                    cleaned[key] = value
            if "rooms" in obj:
                rooms = obj["rooms"]
                if not isinstance(rooms, list) or len(rooms) > 16:
                    raise ValueError("invalid rooms")
                cleaned["rooms"] = []
                for room in rooms:
                    if not isinstance(room, dict):
                        raise TypeError("invalid room")
                    safe_room = {}
                    for field in ("region", "players", "monsters", "outstanding_jobs"):
                        if field in room:
                            val = room[field]
                            if (
                                isinstance(val, bool)
                                or not isinstance(val, int)
                                or not 0 <= val <= 2**63 - 1
                            ):
                                raise ValueError("invalid room field")
                            safe_room[field] = val
                    cleaned["rooms"].append(safe_room)
            if "packet_counts" in obj:
                counts = obj["packet_counts"]
                if (
                    not isinstance(counts, dict)
                    or len(counts) > 64
                    or any(
                        not isinstance(k, str)
                        or not k.isascii()
                        or not k.isdigit()
                        or not 1000 <= int(k) < 1064
                        or isinstance(v, bool)
                        or not isinstance(v, int)
                        or not 0 <= v <= 2**63 - 1
                        for k, v in counts.items()
                    )
                ):
                    raise ValueError("invalid packet counts")
                cleaned["packet_counts"] = counts
            if not all(
                key in cleaned for key in ("schema", "pid", "boot_utc_ms", "utc_ms")
            ):
                raise ValueError("missing identity")
            if cleaned["schema"] != 1:
                raise ValueError("unsupported schema")
            records.append((number, cleaned))
        except (UnicodeDecodeError, ValueError, TypeError):
            invalid.append((number, "invalid_record"))
    return Parsed(
        hashlib.sha256(data).hexdigest(), len(data), len(lines), records, invalid
    )


def rule_deltas(previous, current):
    """Only compare ordered snapshots of one run; missing/reset data is unknown."""
    if current["utc_ms"] <= previous["utc_ms"]:
        return []
    result = []
    for field in COUNTERS:
        if field in previous and field in current and current[field] > previous[field]:
            result.append((field, current[field] - previous[field]))
    return result


def import_snapshot(engine, path: Path):
    parsed = parse_snapshot(path)
    with engine.begin() as conn:
        result = conn.execute(
            mysql_insert(sources)
            .values(
                source_id=parsed.source_id,
                source_kind="replay",
                source_path=str(path.resolve()),
                content_bytes=parsed.byte_count,
                line_count=parsed.line_count,
                valid_lines=len(parsed.records),
                invalid_lines=len(parsed.invalid_lines),
            )
            .prefix_with("IGNORE")
        )
        if result.rowcount == 0:
            conn.execute(
                insert(collections).values(
                    source_id=parsed.source_id,
                    status="duplicate",
                    samples_added=0,
                    alerts_added=0,
                )
            )
            return {
                "status": "duplicate",
                "source_id": parsed.source_id,
                "samples": 0,
                "alerts": 0,
                "invalid_lines": len(parsed.invalid_lines),
            }
        previous_by_run, run_ids = {}, {}
        for line_number, code in parsed.invalid_lines:
            conn.execute(
                insert(issues).values(
                    source_id=parsed.source_id, line_number=line_number, code=code
                )
            )
        count_alerts = 0
        for line_number, record in parsed.records:
            identity = (record["pid"], record["boot_utc_ms"])
            if identity not in run_ids:
                run_ids[identity] = conn.execute(
                    insert(runs).values(
                        source_id=parsed.source_id,
                        pid=identity[0],
                        boot_utc_ms=identity[1],
                    )
                ).inserted_primary_key[0]
            run_id = run_ids[identity]
            sample_id = conn.execute(
                insert(samples).values(
                    source_id=parsed.source_id,
                    run_id=run_id,
                    line_number=line_number,
                    utc_ms=record["utc_ms"],
                    metrics=record,
                )
            ).inserted_primary_key[0]
            previous = previous_by_run.get(identity)
            if previous is not None:
                for rule, delta in rule_deltas(previous[1], record):
                    conn.execute(
                        insert(alerts).values(
                            run_id=run_id,
                            previous_sample_id=previous[0],
                            current_sample_id=sample_id,
                            rule=rule,
                            observed_delta=delta,
                        )
                    )
                    count_alerts += 1
            # A backwards record never replaces the latest known snapshot.
            if previous is None or record["utc_ms"] > previous[1]["utc_ms"]:
                previous_by_run[identity] = (sample_id, record)
        status = "completed" if parsed.records else "no_valid_samples"
        conn.execute(
            insert(collections).values(
                source_id=parsed.source_id,
                status=status,
                samples_added=len(parsed.records),
                alerts_added=count_alerts,
            )
        )
    return {
        "status": status,
        "source_id": parsed.source_id,
        "samples": len(parsed.records),
        "alerts": count_alerts,
        "invalid_lines": len(parsed.invalid_lines),
    }


def list_summary(engine):
    with engine.connect() as conn:
        return [
            dict(row._mapping)
            for row in conn.execute(
                select(
                    sources.c.source_id,
                    sources.c.source_kind,
                    sources.c.source_path,
                    sources.c.valid_lines,
                    sources.c.invalid_lines,
                    sources.c.created_at,
                )
                .order_by(sources.c.created_at.desc())
                .limit(100)
            )
        ]


def list_alerts(engine):
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                alerts.c.id,
                alerts.c.rule,
                alerts.c.observed_delta,
                alerts.c.status,
                alerts.c.run_id,
                alerts.c.previous_sample_id,
                alerts.c.current_sample_id,
                samples.c.utc_ms,
            )
            .join(samples, alerts.c.current_sample_id == samples.c.id)
            .order_by(alerts.c.id.desc())
            .limit(100)
        )
        return [dict(row._mapping) for row in rows]
