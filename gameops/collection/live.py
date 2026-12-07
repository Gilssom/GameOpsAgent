"""Explicit local JSONL polling with durable, transactional offsets; no game DB access."""

import hashlib
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import insert, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert

from gameops.collection.replay import parse_snapshot_bytes, rule_deltas
from gameops.rules.queue_rules import QueuePolicy, advance_live_queue
from gameops.storage.schema import alerts, issues, live_streams, runs, samples, sources

CHUNK_BYTES = 1024 * 1024


def checkpoint(handle, offset):
    handle.seek(max(0, offset - 256))
    return hashlib.sha256(handle.read(min(offset, 256))).hexdigest() if offset else ""


def collect_once(engine, path: Path, *, name="game_server_local", start_at_end=True):
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", name):
        raise ValueError("unsupported stream")
    path = path.resolve()
    now = datetime.now(UTC).replace(tzinfo=None)
    with engine.begin() as conn:
        conn.execute(
            mysql_insert(live_streams)
            .values(name=name, path=str(path))
            .prefix_with("IGNORE")
        )
        state = (
            conn.execute(
                select(live_streams)
                .where(live_streams.c.name == name)
                .with_for_update()
            )
            .mappings()
            .one()
        )
        if state["path"] != str(path):
            raise ValueError("stream path differs from registered path")
        try:
            handle = path.open("rb")
        except FileNotFoundError:
            conn.execute(
                update(live_streams)
                .where(live_streams.c.name == name)
                .values(status="file_missing", last_poll_utc=now)
            )
            return {"status": "file_missing", "samples": 0, "alerts": 0}
        with handle:
            stat = os.fstat(handle.fileno())
            offset = state["byte_offset"]
            rotated = bool(state["source_id"]) and (
                stat.st_dev != state["device"]
                or stat.st_ino != state["inode"]
                or stat.st_size < offset
                or checkpoint(handle, offset) != state["checkpoint"]
            )
            source_id = state["source_id"]
            line_base = state["line_number"]
            if not source_id or rotated:
                source_id = hashlib.sha256(uuid4().bytes).hexdigest()
                offset = line_base = 0
                if not state["source_id"] and start_at_end and stat.st_size:
                    handle.seek(max(0, stat.st_size - CHUNK_BYTES))
                    tail = handle.read(CHUNK_BYTES)
                    last_newline = tail.rfind(b"\n")
                    if last_newline < 0 and stat.st_size > CHUNK_BYTES:
                        raise ValueError("existing live line exceeds maximum size")
                    offset = (
                        max(0, stat.st_size - CHUNK_BYTES) + last_newline + 1
                        if last_newline >= 0
                        else 0
                    )
                conn.execute(
                    insert(sources).values(
                        source_id=source_id,
                        source_kind="live",
                        source_path=str(path),
                        content_bytes=0,
                        line_count=0,
                        valid_lines=0,
                        invalid_lines=0,
                    )
                )
            handle.seek(offset)
            chunk = handle.read(CHUNK_BYTES + 1)
            last_newline = chunk.rfind(b"\n", 0, CHUNK_BYTES)
            if last_newline < 0:
                if len(chunk) > CHUNK_BYTES:
                    raise ValueError("live line exceeds maximum size")
                complete = b""
            else:
                complete = chunk[: last_newline + 1]
            parsed = parse_snapshot_bytes(complete)
            new_offset = offset + len(complete)
            count_alerts = 0
            run_cache = {}
            newest_utc = state["last_sample_utc_ms"] if not rotated else None
            for local_line, record in parsed.records:
                identity = (record["pid"], record["boot_utc_ms"])
                if identity not in run_cache:
                    run_id = conn.execute(
                        select(runs.c.id).where(
                            runs.c.source_id == source_id,
                            runs.c.pid == identity[0],
                            runs.c.boot_utc_ms == identity[1],
                        )
                    ).scalar_one_or_none()
                    if run_id is None:
                        run_id = conn.execute(
                            insert(runs).values(
                                source_id=source_id,
                                pid=identity[0],
                                boot_utc_ms=identity[1],
                            )
                        ).inserted_primary_key[0]
                    previous = conn.execute(
                        select(samples.c.id, samples.c.metrics)
                        .where(samples.c.run_id == run_id)
                        .order_by(samples.c.utc_ms.desc(), samples.c.id.desc())
                        .limit(1)
                    ).first()
                    run_cache[identity] = [run_id, previous]
                run_id, previous = run_cache[identity]
                sample_id = conn.execute(
                    insert(samples).values(
                        source_id=source_id,
                        run_id=run_id,
                        line_number=line_base + local_line,
                        utc_ms=record["utc_ms"],
                        metrics=record,
                    )
                ).inserted_primary_key[0]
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
                count_alerts += advance_live_queue(
                    conn,
                    {
                        "id": sample_id,
                        "run_id": run_id,
                        "line_number": line_base + local_line,
                        "utc_ms": record["utc_ms"],
                        "metrics": record,
                    },
                    QueuePolicy(),
                )
                if previous is None or record["utc_ms"] > previous[1]["utc_ms"]:
                    run_cache[identity][1] = (sample_id, record)
                newest_utc = max(newest_utc or 0, record["utc_ms"])
            for line, code in parsed.invalid_lines:
                conn.execute(
                    insert(issues).values(
                        source_id=source_id, line_number=line_base + line, code=code
                    )
                )
            conn.execute(
                update(sources)
                .where(sources.c.source_id == source_id)
                .values(
                    content_bytes=new_offset,
                    line_count=line_base + parsed.line_count,
                    valid_lines=sources.c.valid_lines + len(parsed.records),
                    invalid_lines=sources.c.invalid_lines + len(parsed.invalid_lines),
                )
            )
            conn.execute(
                update(live_streams)
                .where(live_streams.c.name == name)
                .values(
                    source_id=source_id,
                    device=stat.st_dev,
                    inode=stat.st_ino,
                    byte_offset=new_offset,
                    line_number=line_base + parsed.line_count,
                    checkpoint=checkpoint(handle, new_offset),
                    last_poll_utc=now,
                    last_sample_utc_ms=newest_utc,
                    status="polling",
                )
            )
            return {
                "status": "polling",
                "samples": len(parsed.records),
                "alerts": count_alerts,
                "invalid_lines": len(parsed.invalid_lines),
                "rotated": rotated,
                "partial_line": len(chunk) > len(complete),
            }


def live_status(engine, *, now=None, name="game_server_local"):
    now = now or datetime.now(UTC).replace(tzinfo=None)
    with engine.connect() as conn:
        row = (
            conn.execute(select(live_streams).where(live_streams.c.name == name))
            .mappings()
            .one_or_none()
        )
    if row is None:
        return {"status": "not_started", "interpretation": "unknown"}
    age = (
        max(0.0, (now - row["last_poll_utc"]).total_seconds())
        if row["last_poll_utc"]
        else None
    )
    sample_age = (
        (now.replace(tzinfo=UTC).timestamp() * 1000 - row["last_sample_utc_ms"]) / 1000
        if row["last_sample_utc_ms"] is not None
        else None
    )
    state = row["status"]
    if age is None or age > 15:
        state = "collector_stale"
    elif state == "polling" and (
        sample_age is None or sample_age < -10 or sample_age > 15
    ):
        state = "sample_stale"
    return {
        "status": state,
        "interpretation": "collection_only_not_server_health",
        "last_poll_utc": row["last_poll_utc"],
        "last_sample_utc_ms": row["last_sample_utc_ms"],
        "poll_age_seconds": age,
        "sample_age_seconds": sample_age,
    }
