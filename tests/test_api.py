import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from gameops.web import api


@pytest.fixture
def client(monkeypatch):
    app = api.create_app()
    app.dependency_overrides[api.get_engine] = lambda: object()
    monkeypatch.setattr(
        api,
        "list_dashboard_alerts",
        lambda _engine, limit: [
            {
                "id": 1,
                "rule": "db_empty_total",
                "source_kind": "replay",
                "utc_ms": 5,
                "run_id": 1,
            }
        ][:limit],
    )
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_health_alerts_validation_and_not_found(client, monkeypatch):
    assert client.get("/health").json()["ai_model"] is False
    assert client.get("/alerts").json()["items"][0]["source_kind"] == "replay"
    assert client.get("/alerts?limit=101").status_code == 422
    assert (
        client.post(
            "/synthetic-case-investigation", json={"rule": "unknown"}
        ).status_code
        == 422
    )
    monkeypatch.delenv("GAMEOPS_ALLOW_OPENAI", raising=False)
    assert (
        client.post(
            "/synthetic-case-investigation", json={"rule": "pickup_frequency"}
        ).status_code
        == 403
    )
    assert client.post("/investigations", json={"alert_id": 0}).status_code == 422
    assert (
        client.post(
            "/investigations", json={"alert_id": 1, "unexpected": "x"}
        ).status_code
        == 422
    )

    def not_found(*_args):
        raise ValueError("alert not found")

    monkeypatch.setattr(api, "dashboard_alert_detail", not_found)
    assert client.get("/alerts/999").status_code == 404


def test_synthetic_quest_endpoint_uses_existing_report_and_handles_conflicts(
    client, monkeypatch
):
    from gameops.scenarios import analytics_demo

    monkeypatch.setattr(
        analytics_demo,
        "report_synthetic",
        lambda _engine: {"source": "synthetic", "quest_data_available": False},
    )
    assert (
        client.get("/synthetic-quest-analytics").json()["quest_data_available"] is False
    )

    def conflict(_engine):
        raise ValueError("duplicate logical stage")

    monkeypatch.setattr(analytics_demo, "report_synthetic", conflict)
    assert client.get("/synthetic-quest-analytics").status_code == 409


def test_synthetic_case_api_uses_fake_provider_only(client, monkeypatch):
    import json
    from types import SimpleNamespace

    from gameops.investigations import openai_gateway
    from gameops.scenarios import report_store
    from gameops.storage import secrets

    class FakeModel:
        def __init__(self, _engine, _client):
            pass

        def _send(self, payload):
            assert json.loads(payload["input"])["source_type"] == "synthetic"
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "hypotheses": ["가능성"],
                        "limitations": ["합성"],
                        "recommended_checks": ["확인"],
                    }
                ),
            )

    monkeypatch.setenv("GAMEOPS_ALLOW_OPENAI", "1")
    monkeypatch.setattr(secrets, "openai_api_key", lambda: "test")
    monkeypatch.setattr(openai_gateway, "build_openai_client", lambda: object())
    monkeypatch.setattr(openai_gateway, "OpenAIResponsesModel", FakeModel)
    monkeypatch.setattr(report_store, "save_report", lambda *_: "test-report-id")
    result = client.post(
        "/synthetic-case-investigation", json={"rule": "pickup_frequency"}
    )
    assert result.status_code == 200
    assert result.json()["source"] == "synthetic"
    assert result.json()["report"]["limitations"] == ["합성"]
    monkeypatch.setattr(
        report_store,
        "list_reports",
        lambda *_: [{"id": "test-report-id", "source": "synthetic"}],
    )
    stored = client.get("/synthetic-case-reports?rule=pickup_frequency")
    assert (
        stored.status_code == 200
        and stored.json()["items"][0]["id"] == "test-report-id"
    )
    assert client.get("/synthetic-case-reports?rule=invalid").status_code == 422
    assert (
        client.post(
            "/synthetic-case-recover", json={"rule": "pickup_frequency", "report": {}}
        ).status_code
        == 422
    )


def test_duplicate_request_completed_is_not_rescheduled(client, monkeypatch):
    calls = []

    def request(_engine, alert_id, key, *, provider="mock"):
        return {
            "job_id": 17,
            "alert_id": alert_id,
            "status": "completed",
            "created": False,
            "request_key": key,
        }

    monkeypatch.setattr(api, "request_investigation", request)
    monkeypatch.setattr(api, "run_background", lambda *_args: calls.append(1))
    result = client.post("/investigations", json={"alert_id": 1}).json()
    assert result["job_id"] == 17 and result["created"] is False
    assert calls == []


def test_pending_job_runs_background_and_unsupported_is_rejected(client, monkeypatch):
    calls = []
    monkeypatch.setattr(
        api,
        "request_investigation",
        lambda _engine, alert_id, key, provider="mock": {
            "job_id": 19,
            "alert_id": alert_id,
            "status": "pending",
            "created": True,
            "request_key": key,
        },
    )
    monkeypatch.setattr(
        api, "run_background", lambda _engine, job_id: calls.append(job_id)
    )
    assert client.post("/investigations", json={"alert_id": 1}).status_code == 202
    assert calls == [19]

    def unsupported(*_args, **_kwargs):
        raise ValueError("unsupported alert type")

    monkeypatch.setattr(api, "request_investigation", unsupported)
    assert client.post("/investigations", json={"alert_id": 1}).status_code == 422


def test_database_failure_is_sanitized(client, monkeypatch):
    def broken(_engine, _limit):
        raise OperationalError("SELECT sensitive", {}, Exception("sensitive"))

    monkeypatch.setattr(api, "list_dashboard_alerts", broken)
    response = client.get("/alerts")
    assert response.status_code == 503 and response.json() == {
        "detail": "agent_db_unavailable"
    }
    assert "sensitive" not in response.text


def test_missing_report_is_404(client, monkeypatch):
    def missing(*_args):
        raise ValueError("job not found")

    monkeypatch.setattr(api, "read_investigation", missing)
    assert client.get("/investigations/999").status_code == 404


def test_live_queue_insufficient_is_not_reported_as_healthy(client, monkeypatch):
    from gameops.rules import queue_rules

    monkeypatch.setattr(
        queue_rules,
        "live_queue_status",
        lambda _engine: {"status": "insufficient_data"},
    )
    assert client.get("/live-queue-status").json() == {"status": "insufficient_data"}


def test_openai_requires_explicit_enable_and_key(client, monkeypatch):
    from gameops.storage import secrets

    monkeypatch.setattr(secrets, "openai_api_key", lambda: None)
    monkeypatch.delenv("GAMEOPS_ALLOW_OPENAI", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert (
        client.post(
            "/investigations", json={"alert_id": 1, "provider": "openai"}
        ).status_code
        == 403
    )
    monkeypatch.setenv("GAMEOPS_ALLOW_OPENAI", "1")
    assert (
        client.post(
            "/investigations", json={"alert_id": 1, "provider": "openai"}
        ).status_code
        == 503
    )
