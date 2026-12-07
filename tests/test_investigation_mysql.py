import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, insert, select, update

from gameops.collection.replay import import_snapshot
from gameops.investigations.agent_runtime import ScriptedMockModel
from gameops.investigations.investigation import (
    process_investigation,
    read_investigation,
    recover_interrupted,
    request_investigation,
)
from gameops.storage.database import create_agent_engine
from gameops.storage.schema import alerts, jobs, reports, runs, samples
from gameops.web.dashboard_data import dashboard_alert_detail


@pytest.mark.skipif(
    os.getenv("GAMEOPS_MYSQL_INTEGRATION") != "1", reason="explicit opt-in required"
)
def test_mock_job_idempotency_bad_evidence_and_rollback(tmp_path):
    engine = create_agent_engine()
    conn = engine.connect()
    transaction = conn.begin()

    class TransactionEngine:
        @contextmanager
        def begin(self):
            yield conn

        @contextmanager
        def connect(self):
            yield conn

    local_engine = TransactionEngine()
    path = tmp_path / "mock-investigation.jsonl"
    base = {
        "schema": 1,
        "pid": 921,
        "boot_utc_ms": 1000,
        "utc_ms": 5000,
        "db_empty_total": 0,
        "db_capacity": 4,
        "db_available": 3,
    }
    path.write_text(
        json.dumps(base)
        + "\n"
        + json.dumps({**base, "utc_ms": 10000, "db_empty_total": 6})
        + "\n",
        encoding="utf-8",
    )
    try:
        source_id = import_snapshot(local_engine, path)["source_id"]
        alert_id = conn.scalar(
            select(alerts.c.id).join(runs).where(runs.c.source_id == source_id)
        )
        first = request_investigation(local_engine, alert_id)
        duplicate = request_investigation(local_engine, alert_id)
        assert (
            first["created"]
            and not duplicate["created"]
            and first["job_id"] == duplicate["job_id"]
        )
        assert (
            process_investigation(local_engine, first["job_id"])["status"]
            == "completed"
        )
        assert process_investigation(local_engine, first["job_id"])["claimed"] is False
        result = read_investigation(local_engine, first["job_id"])
        assert (
            result["status"] == "completed"
            and result["observed_facts"]["model_called"] is False
        )
        assert result["observed_facts"]["report_type"] == "mock_tool_agent"
        assert len(result["evidence_refs"]["tool_trace"]) == 4
        assert result["observed_facts"]["facts"][0]["increase"] == 6
        openai_job = request_investigation(
            local_engine, alert_id, "latest-provider-test", provider="openai"
        )
        grouped = dashboard_alert_detail(local_engine, alert_id)["latest_jobs"]
        assert grouped["mock"]["id"] == first["job_id"]
        assert grouped["openai"]["id"] == openai_job["job_id"]
        assert result["evidence_refs"]["source_kind"] == "replay"
        assert (
            conn.scalar(
                select(func.count())
                .select_from(reports)
                .where(reports.c.job_id == first["job_id"])
            )
            == 1
        )

        class TrackingEngine(TransactionEngine):
            active = 0

            @contextmanager
            def begin(self):
                self.active += 1
                try:
                    yield conn
                finally:
                    self.active -= 1

            @contextmanager
            def connect(self):
                self.active += 1
                try:
                    yield conn
                finally:
                    self.active -= 1

        tracking = TrackingEngine()

        class CheckingModel(ScriptedMockModel):
            def next_action(self, history):
                assert tracking.active == 0
                return super().next_action(history)

        check_job = request_investigation(tracking, alert_id, "no-db-held-test")
        assert (
            process_investigation(tracking, check_job["job_id"], model=CheckingModel())[
                "status"
            ]
            == "completed"
        )

        appended = request_investigation(
            tracking, alert_id, "append-during-investigation"
        )

        class AppendingModel(ScriptedMockModel):
            def next_action(self, history):
                if len(history) == 2:
                    run_id = conn.scalar(
                        select(runs.c.id).where(runs.c.source_id == source_id)
                    )
                    record = {**base, "utc_ms": 15000, "db_empty_total": 6}
                    conn.execute(
                        insert(samples).values(
                            source_id=source_id,
                            run_id=run_id,
                            line_number=3,
                            utc_ms=15000,
                            metrics=record,
                        )
                    )
                return super().next_action(history)

        assert (
            process_investigation(tracking, appended["job_id"], model=AppendingModel())[
                "status"
            ]
            == "completed"
        )
        assert (
            len(
                read_investigation(tracking, appended["job_id"])["evidence_refs"][
                    "samples"
                ]
            )
            == 2
        )

        mutated = request_investigation(
            tracking, alert_id, "mutation-during-investigation"
        )

        class MutatingModel(ScriptedMockModel):
            def next_action(self, history):
                if len(history) == 2:
                    sample_id = conn.scalar(
                        select(samples.c.id)
                        .where(samples.c.source_id == source_id)
                        .order_by(samples.c.id)
                        .limit(1)
                    )
                    conn.execute(
                        update(samples)
                        .where(samples.c.id == sample_id)
                        .values(metrics={**base, "db_available": 99})
                    )
                return super().next_action(history)

        assert (
            process_investigation(tracking, mutated["job_id"], model=MutatingModel())[
                "status"
            ]
            == "failed"
        )

        racing = request_investigation(tracking, alert_id, "recover-while-running-test")

        class RecoveringModel(ScriptedMockModel):
            def next_action(self, history):
                if not history:
                    future = datetime.now(UTC).replace(tzinfo=None) + timedelta(
                        seconds=301
                    )
                    assert recover_interrupted(tracking, racing["job_id"], now=future)[
                        "recovered"
                    ]
                return super().next_action(history)

        outcome = process_investigation(
            tracking, racing["job_id"], model=RecoveringModel()
        )
        assert outcome["status"] == "failed" and outcome["error_code"] == "interrupted"
        assert (
            conn.scalar(
                select(func.count())
                .select_from(reports)
                .where(reports.c.job_id == racing["job_id"])
            )
            == 0
        )
        failed = request_investigation(local_engine, alert_id, "bad-evidence-test")
        conn.execute(
            update(alerts).where(alerts.c.id == alert_id).values(observed_delta=999)
        )
        assert (
            process_investigation(local_engine, failed["job_id"])["status"] == "failed"
        )
        failed_row = (
            conn.execute(select(jobs).where(jobs.c.id == failed["job_id"]))
            .mappings()
            .one()
        )
        assert failed_row["error_code"] == "investigation_failed"
        assert (
            conn.scalar(
                select(func.count())
                .select_from(reports)
                .where(reports.c.job_id == failed["job_id"])
            )
            == 0
        )
        interrupted = request_investigation(local_engine, alert_id, "interrupt-test")
        now = datetime.now(UTC).replace(tzinfo=None)
        conn.execute(
            update(jobs)
            .where(jobs.c.id == interrupted["job_id"])
            .values(status="running", started_at=now)
        )
        assert not recover_interrupted(local_engine, interrupted["job_id"], now=now)[
            "recovered"
        ]
        conn.execute(
            update(jobs)
            .where(jobs.c.id == interrupted["job_id"])
            .values(started_at=now - timedelta(seconds=301))
        )
        recovered = recover_interrupted(local_engine, interrupted["job_id"], now=now)
        assert recovered["recovered"] and recovered["error_code"] == "interrupted"
        assert (
            process_investigation(local_engine, interrupted["job_id"])["claimed"]
            is False
        )
    finally:
        transaction.rollback()
        conn.close()
        engine.dispose()
