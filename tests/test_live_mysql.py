import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from gameops.collection.live import collect_once, live_status
from gameops.storage.database import create_agent_engine
from gameops.storage.schema import alerts, queue_evidence, runs, samples
from gameops.web.dashboard_data import recent_live_metrics


@pytest.mark.skipif(
    os.getenv("GAMEOPS_MYSQL_INTEGRATION") != "1", reason="dedicated MySQL test"
)
def test_incremental_partial_duplicate_rotation_missing_and_stale(tmp_path):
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

    path = tmp_path / "metrics.jsonl"
    now = int(datetime.now(UTC).timestamp() * 1000)
    first = {
        "schema": 1,
        "pid": 123,
        "boot_utc_ms": now - 1000,
        "utc_ms": now,
        "db_empty_total": 0,
    }
    second = {**first, "utc_ms": now + 1, "db_empty_total": 2}
    path.write_text(
        json.dumps(first) + "\n" + json.dumps(second)[:20], encoding="utf-8"
    )
    try:
        local = TransactionEngine()
        result = collect_once(local, path, name="test_stream_one", start_at_end=False)
        assert result["samples"] == 1 and result["partial_line"]
        assert collect_once(local, path, name="test_stream_one")["samples"] == 0
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(second)[20:] + "\n")
        result = collect_once(local, path, name="test_stream_one")
        assert result["samples"] == 1 and result["alerts"] == 1
        points = recent_live_metrics(local, name="test_stream_one")["items"]
        assert len(points) == 2 and points[-1]["metrics"]["db_empty_total"] == 2
        assert (
            "pid" not in points[-1]["metrics"]
            and "sessions" not in points[-1]["metrics"]
        )
        assert collect_once(local, path, name="test_stream_one")["samples"] == 0
        assert live_status(local, name="test_stream_one")["status"] == "polling"
        assert (
            live_status(
                local,
                name="test_stream_one",
                now=datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=16),
            )["status"]
            == "collector_stale"
        )
        path.write_text(json.dumps(first) + "\n", encoding="utf-8")
        rotated = collect_once(local, path, name="test_stream_one")
        assert rotated["rotated"] and rotated["samples"] == 1 and rotated["alerts"] == 0
        path.unlink()
        assert (
            collect_once(local, path, name="test_stream_one")["status"]
            == "file_missing"
        )
        assert live_status(local, name="test_stream_one")["status"] == "file_missing"
        assert conn.scalar(select(func.count()).select_from(samples)) >= 3
        assert conn.scalar(select(func.count()).select_from(alerts)) >= 1
    finally:
        transaction.rollback()
        conn.close()
        engine.dispose()


@pytest.mark.skipif(
    os.getenv("GAMEOPS_MYSQL_INTEGRATION") != "1", reason="dedicated MySQL test"
)
def test_default_start_ignores_old_complete_lines_and_keeps_partial(tmp_path):
    engine = create_agent_engine()
    conn = engine.connect()
    transaction = conn.begin()

    class TransactionEngine:
        @contextmanager
        def begin(self):
            yield conn

    now = int(datetime.now(UTC).timestamp() * 1000)
    row = {
        "schema": 1,
        "pid": 555,
        "boot_utc_ms": now - 1000,
        "utc_ms": now,
        "db_empty_total": 0,
    }
    path = tmp_path / "metrics.jsonl"
    next_line = json.dumps({**row, "utc_ms": now + 1, "db_empty_total": 5})
    path.write_text(json.dumps(row) + "\n" + next_line[:10], encoding="utf-8")
    try:
        local = TransactionEngine()
        result = collect_once(local, path, name="test_stream_two")
        assert result["samples"] == 0 and result["partial_line"]
        with path.open("a", encoding="utf-8") as f:
            f.write(next_line[10:] + "\n")
        result = collect_once(local, path, name="test_stream_two")
        assert result["samples"] == 1 and result["alerts"] == 0
    finally:
        transaction.rollback()
        conn.close()
        engine.dispose()


@pytest.mark.skipif(
    os.getenv("GAMEOPS_MYSQL_INTEGRATION") != "1", reason="dedicated MySQL test"
)
def test_queue_episodes_survive_polls_and_break_on_missing(tmp_path, monkeypatch):
    import gameops.collection.live
    from gameops.rules.queue_rules import live_queue_status

    monkeypatch.setattr(
        gameops.collection.live, "live_status", lambda *_a, **_kw: {"status": "polling"}
    )
    engine = create_agent_engine()
    conn = engine.connect()
    transaction = conn.begin()

    class TransactionEngine:
        @contextmanager
        def begin(self):
            yield conn

    now = int(datetime.now(UTC).timestamp() * 1000)
    path = tmp_path / "SYNTHETIC_queue_live.jsonl"
    TransactionEngine.connect = TransactionEngine.begin

    def point(n, fast, slow, *, missing=False):
        row = {"schema": 1, "pid": 8181, "boot_utc_ms": now, "utc_ms": now + n * 5000}
        if not missing:
            row["job_wait_us_buckets"] = [fast, 0, 0, 0, 0, 0, 0, slow]
        return json.dumps(row) + "\n"

    try:
        local = TransactionEngine()
        path.write_text(point(0, 0, 0), encoding="utf-8")
        assert (
            collect_once(local, path, name="test_queue_stream", start_at_end=False)[
                "alerts"
            ]
            == 0
        )
        for n in (1, 2, 3):
            with path.open("a", encoding="utf-8") as stream:
                stream.write(point(n, n * 90, n * 10))
            assert collect_once(local, path, name="test_queue_stream")["alerts"] == (
                1 if n == 2 else 0
            )
            assert collect_once(local, path, name="test_queue_stream")["alerts"] == 0
            if n >= 2:
                assert (
                    live_queue_status(local, stream="test_queue_stream")["status"]
                    == "alert_active"
                )
        with path.open("a", encoding="utf-8") as stream:
            stream.write(
                point(4, 0, 0, missing=True)
                + point(5, 450, 50)
                + point(6, 540, 60)
                + point(7, 630, 70)
            )
        assert collect_once(local, path, name="test_queue_stream")["alerts"] == 1
        assert (
            live_queue_status(local, stream="test_queue_stream")["status"]
            == "alert_active"
        )
        rows = conn.execute(
            select(queue_evidence.c.first_slow, queue_evidence.c.second_slow)
            .select_from(
                queue_evidence.join(
                    alerts, queue_evidence.c.alert_id == alerts.c.id
                ).join(runs, alerts.c.run_id == runs.c.id)
            )
            .where(runs.c.pid == 8181)
        ).all()
        assert rows == [(10, 10), (10, 10)]
        from types import SimpleNamespace

        from gameops.investigations import openai_gateway
        from gameops.investigations.investigation import (
            process_investigation,
            read_investigation,
            request_investigation,
        )

        alert_id = conn.scalar(
            select(queue_evidence.c.alert_id)
            .select_from(
                queue_evidence.join(
                    alerts, queue_evidence.c.alert_id == alerts.c.id
                ).join(runs, alerts.c.run_id == runs.c.id)
            )
            .where(runs.c.pid == 8181)
            .order_by(queue_evidence.c.alert_id)
        )
        mock_job = request_investigation(local, alert_id)
        assert process_investigation(local, mock_job["job_id"])["status"] == "completed"
        report = read_investigation(local, mock_job["job_id"])
        assert report["observed_facts"]["facts"][0]["windows"][0]["slow"] == 10

        class FakeResponses:
            def create(self, **kwargs):
                args = {
                    "hypotheses": ["불확실한 가설"],
                    "limitations": ["근거 한계"],
                    "recommended_checks": ["읽기 전용 확인"],
                }
                call = SimpleNamespace(
                    type="function_call",
                    name="submit_queue_analysis",
                    arguments=json.dumps(args),
                )
                return SimpleNamespace(
                    status="completed",
                    output=[call],
                    usage=SimpleNamespace(input_tokens=100, output_tokens=10),
                )

        monkeypatch.setattr(
            openai_gateway,
            "build_openai_client",
            lambda: SimpleNamespace(responses=FakeResponses()),
        )
        ai_job = request_investigation(local, alert_id, provider="openai")
        assert process_investigation(local, ai_job["job_id"])["status"] == "completed"
        ai_report = read_investigation(local, ai_job["job_id"])
        assert ai_report["hypotheses"] == ["불확실한 가설"]
        assert ai_report["provider_usage"][0]["count"] == 1
        bad_job = request_investigation(
            local, alert_id, request_key="invalid-queue-test"
        )
        conn.execute(
            update(queue_evidence)
            .where(queue_evidence.c.alert_id == alert_id)
            .values(first_total=999)
        )
        assert process_investigation(local, bad_job["job_id"])["status"] == "failed"
    finally:
        transaction.rollback()
        conn.close()
        engine.dispose()
