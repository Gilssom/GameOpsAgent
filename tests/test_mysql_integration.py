import json
import os
from contextlib import contextmanager

import pytest
from sqlalchemy import func, insert, select

from gameops.collection.replay import import_snapshot
from gameops.rules.queue_rules import QueuePolicy, evaluate_queue
from gameops.storage.database import create_agent_engine
from gameops.storage.schema import (
    alerts,
    collections,
    issues,
    jobs,
    queue_evidence,
    reports,
    runs,
    samples,
    sources,
)


@pytest.mark.skipif(
    os.getenv("GAMEOPS_MYSQL_INTEGRATION") != "1", reason="explicit opt-in required"
)
def test_mysql_replay_duplicate_runs_and_rollback(tmp_path):
    engine = create_agent_engine()
    conn = engine.connect()
    transaction = conn.begin()

    class TransactionEngine:
        @contextmanager
        def begin(self):
            yield conn

    path = tmp_path / "synthetic.jsonl"
    base = {"schema": 1, "pid": 1, "boot_utc_ms": 1, "utc_ms": 1, "db_empty_total": 0}
    second = {**base, "utc_ms": 2, "db_empty_total": 2}
    restarted = {**base, "pid": 2, "boot_utc_ms": 2, "utc_ms": 3, "db_empty_total": 5}
    path.write_bytes(
        (
            json.dumps(base)
            + "\n"
            + json.dumps(second)
            + "\n"
            + json.dumps(restarted)
            + "\n{malformed}\n"
            + json.dumps(base)
        ).encode()
    )
    try:
        first = import_snapshot(TransactionEngine(), path)
        duplicate = import_snapshot(TransactionEngine(), path)
        assert (first["samples"], first["alerts"], first["invalid_lines"]) == (3, 1, 2)
        assert (duplicate["status"], duplicate["samples"], duplicate["alerts"]) == (
            "duplicate",
            0,
            0,
        )
        no_valid = tmp_path / "no_valid.jsonl"
        no_valid.write_bytes(b"{not-json}\n")
        empty_result = import_snapshot(TransactionEngine(), no_valid)
        assert (
            empty_result["status"],
            empty_result["samples"],
            empty_result["invalid_lines"],
        ) == ("no_valid_samples", 0, 1)
        source_id = first["source_id"]
        assert (
            conn.scalar(
                select(func.count())
                .select_from(sources)
                .where(sources.c.source_id == source_id)
            )
            == 1
        )
        queue_path = tmp_path / "queue.jsonl"
        queue_rows = [
            {
                **base,
                "utc_ms": (i + 1) * 5000,
                "job_wait_us_buckets": [i * 90, 0, 0, 0, 0, 0, 0, i * 10],
            }
            for i in range(4)
        ]
        queue_path.write_text(
            "".join(json.dumps(row) + "\n" for row in queue_rows), encoding="utf-8"
        )
        queue_source = import_snapshot(TransactionEngine(), queue_path)["source_id"]
        first_queue = evaluate_queue(TransactionEngine(), QueuePolicy(), queue_source)
        second_queue = evaluate_queue(TransactionEngine(), QueuePolicy(), queue_source)
        assert (first_queue["new_alerts"], second_queue["new_alerts"]) == (1, 0)
        assert first_queue["coverage"]["consecutive_pairs"] == 2
        queue_alert = conn.scalar(
            select(alerts.c.id)
            .join(runs)
            .where(
                runs.c.source_id == queue_source, alerts.c.rule == QueuePolicy().rule
            )
        )
        evidence = (
            conn.execute(
                select(queue_evidence).where(queue_evidence.c.alert_id == queue_alert)
            )
            .mappings()
            .one()
        )
        assert (
            evidence["first_slow"],
            evidence["second_slow"],
            evidence["min_samples"],
        ) == (10, 10, 100)
        alert_id = conn.scalar(
            select(alerts.c.id).join(runs).where(runs.c.source_id == source_id)
        )
        job_id = conn.execute(
            insert(jobs).values(
                alert_id=alert_id, request_key=source_id, status="pending"
            )
        ).inserted_primary_key[0]
        conn.execute(
            insert(reports).values(
                job_id=job_id,
                observed_facts=[],
                hypotheses=[],
                limitations=["synthetic"],
                recommended_checks=[],
                evidence_refs=[{"alert_id": alert_id}],
            )
        )
        assert (
            conn.scalar(
                select(func.count())
                .select_from(reports)
                .where(reports.c.job_id == job_id)
            )
            == 1
        )
        assert (
            conn.scalar(
                select(func.count())
                .select_from(runs)
                .where(runs.c.source_id == source_id)
            )
            == 2
        )
        assert (
            conn.scalar(
                select(func.count())
                .select_from(samples)
                .where(samples.c.source_id == source_id)
            )
            == 3
        )
        assert (
            conn.scalar(
                select(func.count())
                .select_from(issues)
                .where(issues.c.source_id == source_id)
            )
            == 2
        )
        assert (
            conn.scalar(
                select(func.count())
                .select_from(collections)
                .where(collections.c.source_id == source_id)
            )
            == 2
        )
        assert (
            conn.scalar(
                select(func.count())
                .select_from(alerts)
                .join(runs)
                .where(runs.c.source_id == source_id)
            )
            == 1
        )
    finally:
        transaction.rollback()
        conn.close()
        engine.dispose()
