import json
import os
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from gameops.collection.replay import import_snapshot
from gameops.investigations.investigation import (
    process_investigation,
    read_investigation,
    request_investigation,
)
from gameops.storage.database import create_agent_engine
from gameops.storage.schema import alerts, provider_budget, provider_calls, runs


@pytest.mark.skipif(
    os.getenv("GAMEOPS_MYSQL_INTEGRATION") != "1", reason="explicit opt-in required"
)
def test_openai_workflow_with_fake_client_and_local_budget(tmp_path, monkeypatch):
    from gameops.investigations import openai_gateway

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

    class FakeResponses:
        def __init__(self):
            self.payloads = []

        def create(self, **payload):
            self.payloads.append(payload)
            history = json.loads(payload["input"][1]["content"])["prior_tool_results"]
            if len(history) == 0:
                name, args = "get_alert", {}
            elif len(history) == 1:
                name, args = "get_metrics_window", {}
            elif len(history) == 2:
                name, args = "compare_db_failures", {"window_ref": "window-1"}
            else:
                name, args = (
                    "submit_report",
                    {
                        "evidence_ref": "comparison-1",
                        "delta": 6,
                        "sample_refs": ["before", "after"],
                        "hypotheses": ["모델이 작성한 가설"],
                        "limitations": ["모델이 작성한 한계"],
                        "recommended_checks": ["모델이 작성한 확인 사항"],
                    },
                )
            call = SimpleNamespace(
                type="function_call", name=name, arguments=json.dumps(args)
            )
            return SimpleNamespace(
                status="completed",
                output=[call],
                usage=SimpleNamespace(input_tokens=100, output_tokens=10),
            )

    fake = FakeResponses()
    monkeypatch.setattr(
        openai_gateway, "build_openai_client", lambda: SimpleNamespace(responses=fake)
    )
    path = tmp_path / "openai-synthetic.jsonl"
    base = {
        "schema": 1,
        "pid": 918273,
        "boot_utc_ms": 9999,
        "utc_ms": 10000,
        "db_empty_total": 0,
        "sessions": 4,
        "db_capacity": 4,
        "db_available": 2,
    }
    path.write_text(
        json.dumps(base)
        + "\n"
        + json.dumps({**base, "utc_ms": 15000, "db_empty_total": 6})
        + "\n",
        encoding="utf-8",
    )
    try:
        local = TransactionEngine()
        source_id = import_snapshot(local, path)["source_id"]
        alert_id = conn.scalar(
            select(alerts.c.id).join(runs).where(runs.c.source_id == source_id)
        )
        job = request_investigation(local, alert_id, provider="openai")
        result = process_investigation(local, job["job_id"])
        assert result["status"] == "completed"
        report = read_investigation(local, job["job_id"])
        assert report["observed_facts"]["report_type"] == "openai_tool_agent"
        assert report["observed_facts"]["model_called"] is True
        assert report["observed_facts"]["analysis_generated"] is True
        assert report["hypotheses"] == ["모델이 작성한 가설"]
        assert "모델이 작성한 한계" in report["limitations"]
        assert report["provider_usage"][0]["count"] == 4
        assert report["provider_usage"][0]["estimated_microusd"] == 1200
        assert len(fake.payloads) == 4
        assert all(
            "918273" not in json.dumps(payload) and str(path) not in json.dumps(payload)
            for payload in fake.payloads
        )
        assert (
            conn.scalar(
                select(func.count())
                .select_from(provider_calls)
                .where(provider_calls.c.status == "settled")
            )
            >= 4
        )
        assert (
            conn.scalar(
                select(provider_budget.c.spent_microusd).where(
                    provider_budget.c.name == "openai_test"
                )
            )
            >= 1200
        )
        again = request_investigation(local, alert_id, provider="openai")
        assert again["job_id"] == job["job_id"] and not again["created"]
        mock = request_investigation(
            local, alert_id, request_key="same-key", provider="mock"
        )
        assert mock["created"]
        with pytest.raises(ValueError):
            request_investigation(
                local, alert_id, request_key="same-key", provider="openai"
            )
    finally:
        transaction.rollback()
        conn.close()
        engine.dispose()
