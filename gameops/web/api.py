"""Loopback-only development API; no model invocation or game DB access."""

import logging
import os
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from gameops.investigations.investigation import (
    process_investigation,
    read_investigation,
    request_investigation,
)
from gameops.investigations.provider_budget import status as provider_budget_status
from gameops.storage.database import create_agent_engine
from gameops.web.dashboard_data import (
    dashboard_alert_detail,
    list_dashboard_alerts,
    recent_live_metrics,
)

logger = logging.getLogger("gameops.web.api")


@lru_cache(maxsize=1)
def get_engine():
    return create_agent_engine()


EngineDependency = Annotated[Engine, Depends(get_engine)]


def run_background(engine, job_id):
    try:
        process_investigation(engine, job_id)
    except Exception as exc:  # noqa: BLE001 - never log DB exception content
        logger.error("Background investigation failed: %s", type(exc).__name__)


class InvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alert_id: int = Field(gt=0)
    request_key: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )
    provider: Literal["mock", "openai"] = "mock"


class SyntheticCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule: Literal["reconnect_frequency", "duplicate_reward", "pickup_frequency"]


class RecoverCaseRequest(SyntheticCaseRequest):
    report: dict


def create_app():
    app = FastAPI(title="GameOpsAgent local API", version="0.1.0")

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_request, _exc):
        return JSONResponse(status_code=503, content={"detail": "agent_db_unavailable"})

    @app.exception_handler(OSError)
    async def environment_error(_request, _exc):
        return JSONResponse(
            status_code=503, content={"detail": "agent_configuration_unavailable"}
        )

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "scope": "api_only",
            "live_monitoring": "check_live_status",
            "ai_model": False,
        }

    @app.get("/ready")
    def ready(engine: EngineDependency):
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "database": "agent_only"}

    @app.get("/alerts")
    def get_alerts(
        engine: EngineDependency, limit: Annotated[int, Query(ge=1, le=100)] = 100
    ):
        return {"items": list_dashboard_alerts(engine, limit), "limit": limit}

    @app.get("/openai-budget")
    def openai_budget(engine: EngineDependency):
        return provider_budget_status(engine)

    @app.get("/live-status")
    def get_live_status(engine: EngineDependency):
        from gameops.collection.live import live_status

        return live_status(engine)

    @app.get("/live-queue-status")
    def get_live_queue_status(engine: EngineDependency):
        from gameops.rules.queue_rules import live_queue_status

        return live_queue_status(engine)

    @app.get("/live-metrics")
    def get_live_metrics(
        engine: EngineDependency, limit: Annotated[int, Query(ge=1, le=500)] = 120
    ):
        return recent_live_metrics(engine, limit)

    @app.get("/synthetic-quest-analytics")
    def get_synthetic_quest_analytics(engine: EngineDependency):
        from gameops.scenarios.analytics_demo import report_synthetic

        try:
            return report_synthetic(engine)
        except ValueError:
            raise HTTPException(
                status_code=409, detail="synthetic_data_conflict"
            ) from None

    @app.get("/alerts/{alert_id}")
    def get_alert(alert_id: int, engine: EngineDependency):
        try:
            return dashboard_alert_detail(engine, alert_id)
        except ValueError as exc:
            if str(exc) == "alert not found":
                raise HTTPException(status_code=404, detail="alert_not_found") from None
            raise HTTPException(
                status_code=409, detail="evidence_unavailable"
            ) from None

    @app.post("/investigations", status_code=202)
    def investigate(
        payload: InvestigationRequest,
        background: BackgroundTasks,
        engine: EngineDependency,
    ):
        if (
            payload.provider == "openai"
            and os.environ.get("GAMEOPS_ALLOW_OPENAI") != "1"
        ):
            raise HTTPException(status_code=403, detail="openai_not_enabled")
        from gameops.storage.secrets import openai_api_key

        if payload.provider == "openai" and not openai_api_key():
            raise HTTPException(status_code=503, detail="openai_key_not_configured")
        try:
            request = request_investigation(
                engine, payload.alert_id, payload.request_key, provider=payload.provider
            )
        except ValueError as exc:
            message = str(exc)
            if message == "alert not found":
                raise HTTPException(status_code=404, detail="alert_not_found") from None
            if message == "unsupported alert type":
                raise HTTPException(
                    status_code=422, detail="unsupported_alert_type"
                ) from None
            raise HTTPException(
                status_code=409, detail="invalid_or_conflicting_request"
            ) from None
        if request["status"] == "pending":
            background.add_task(run_background, engine, request["job_id"])
        return request

    @app.post("/synthetic-case-investigation")
    def investigate_synthetic_case(
        payload: SyntheticCaseRequest, engine: EngineDependency
    ):
        if os.environ.get("GAMEOPS_ALLOW_OPENAI") != "1":
            raise HTTPException(status_code=403, detail="openai_not_enabled")
        from gameops.investigations.agent_runtime import AgentFailure
        from gameops.investigations.openai_gateway import (
            OpenAIResponsesModel,
            build_openai_client,
        )
        from gameops.scenarios.case_ai import investigate_synthetic
        from gameops.scenarios.report_store import save_report
        from gameops.storage.secrets import openai_api_key

        if not openai_api_key():
            raise HTTPException(status_code=503, detail="openai_key_not_configured")
        try:
            result = investigate_synthetic(
                payload.rule, OpenAIResponsesModel(engine, build_openai_client())
            )
        except AgentFailure:
            raise HTTPException(
                status_code=503, detail="scenario_investigation_failed_check_budget"
            ) from None
        report_id = save_report(engine, payload.rule, result)
        return {
            "id": report_id,
            "source": "synthetic",
            "provider": "openai",
            "rule": payload.rule,
            "report": result,
        }

    @app.get("/synthetic-case-reports")
    def get_synthetic_case_reports(
        rule: Literal["reconnect_frequency", "duplicate_reward", "pickup_frequency"],
        engine: EngineDependency,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ):
        from gameops.scenarios.report_store import list_reports

        return {"items": list_reports(engine, rule, limit)}

    @app.post("/synthetic-case-recover")
    def recover_synthetic_case(payload: RecoverCaseRequest, engine: EngineDependency):
        import json
        from types import SimpleNamespace

        from gameops.investigations.agent_runtime import AgentFailure
        from gameops.scenarios.case_ai import parse_report
        from gameops.scenarios.report_store import save_report

        try:
            report = parse_report(
                SimpleNamespace(
                    status="completed", output_text=json.dumps(payload.report)
                )
            )
        except AgentFailure:
            raise HTTPException(status_code=422, detail="invalid_report") from None
        return {
            "id": save_report(engine, payload.rule, report, recovered=True),
            "origin": "session_recovered_unverified",
        }

    @app.get("/investigations/{job_id}")
    def investigation(job_id: int, engine: EngineDependency):
        try:
            return read_investigation(engine, job_id)
        except ValueError:
            raise HTTPException(
                status_code=404, detail="investigation_not_found"
            ) from None

    return app


app = create_app()
