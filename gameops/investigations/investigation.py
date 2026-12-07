"""Bounded evidence lookup and deterministic mock investigation; no model call."""

import hashlib
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import insert, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert

from gameops.investigations.agent_runtime import AgentFailure, run_mock_tool_agent
from gameops.storage.schema import (
    alerts,
    job_modes,
    jobs,
    reports,
    runs,
    samples,
    sources,
)

REPORT_VERSION = "mock-tool-agent-v2"
OPENAI_REPORT_VERSION = "openai-tool-agent-v5"
QUEUE_OPENAI_VERSION = "queue-openai-v2"
QUEUE_MOCK_VERSION = "queue-mock-v1"
WINDOW_MS = 30_000
MAX_SAMPLES = 100
PUBLIC_FIELDS = (
    "sessions",
    "db_capacity",
    "db_available",
    "db_empty_total",
    "login_account_db_empty_total",
    "login_character_db_empty_total",
    "job_wait_count",
    "job_wait_us_buckets",
    "invalid_frames_total",
)


def default_request_key(alert_id, provider="mock", rule=None):
    version = (
        (QUEUE_MOCK_VERSION if provider == "mock" else QUEUE_OPENAI_VERSION)
        if rule and rule.startswith("queue_v1_")
        else (REPORT_VERSION if provider == "mock" else OPENAI_REPORT_VERSION)
    )
    return hashlib.sha256(f"{version}:{alert_id}".encode()).hexdigest()


def request_investigation(engine, alert_id, request_key=None, *, provider="mock"):
    if alert_id <= 0:
        raise ValueError("invalid alert")
    if provider not in ("mock", "openai"):
        raise ValueError("invalid provider")
    with engine.begin() as conn:
        alert = conn.execute(
            select(alerts.c.rule).where(alerts.c.id == alert_id)
        ).scalar_one_or_none()
        if alert is None:
            raise ValueError("alert not found")
        if alert != "db_empty_total" and not alert.startswith("queue_v1_"):
            raise ValueError("unsupported alert type")
        key = request_key or default_request_key(alert_id, provider, alert)
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key):
            raise ValueError("invalid request key")
        inserted = conn.execute(
            mysql_insert(jobs)
            .values(alert_id=alert_id, request_key=key, status="pending")
            .prefix_with("IGNORE")
        )
        job = (
            conn.execute(select(jobs).where(jobs.c.request_key == key)).mappings().one()
        )
        if job["alert_id"] != alert_id:
            raise ValueError("request key belongs to another alert")
        if inserted.rowcount == 1:
            conn.execute(insert(job_modes).values(job_id=job["id"], provider=provider))
        else:
            existing = conn.execute(
                select(job_modes.c.provider).where(job_modes.c.job_id == job["id"])
            ).scalar_one_or_none()
            if (existing or "mock") != provider:
                raise ValueError("request key belongs to another provider")
        return {
            "job_id": job["id"],
            "alert_id": alert_id,
            "status": job["status"],
            "request_key": key,
            "created": inserted.rowcount == 1,
            "provider": provider,
        }


def get_evidence(conn, alert_id):
    alert = (
        conn.execute(
            select(
                alerts,
                runs.c.pid,
                runs.c.boot_utc_ms,
                runs.c.source_id,
                sources.c.source_kind,
            )
            .join(runs, alerts.c.run_id == runs.c.id)
            .join(sources, runs.c.source_id == sources.c.source_id)
            .where(alerts.c.id == alert_id)
        )
        .mappings()
        .one()
    )
    if alert["rule"] != "db_empty_total":
        raise ValueError("unsupported alert type")
    pair = (
        conn.execute(
            select(samples).where(
                samples.c.id.in_(
                    [alert["previous_sample_id"], alert["current_sample_id"]]
                )
            )
        )
        .mappings()
        .all()
    )
    by_id = {row["id"]: row for row in pair}
    previous = by_id.get(alert["previous_sample_id"])
    current = by_id.get(alert["current_sample_id"])
    if (
        previous is None
        or current is None
        or previous["run_id"] != alert["run_id"]
        or current["run_id"] != alert["run_id"]
        or previous["utc_ms"] >= current["utc_ms"]
    ):
        raise ValueError("alert evidence invalid")
    before = previous["metrics"].get("db_empty_total")
    after = current["metrics"].get("db_empty_total")
    if (
        not isinstance(before, int)
        or isinstance(before, bool)
        or not isinstance(after, int)
        or isinstance(after, bool)
        or after - before != alert["observed_delta"]
        or after <= before
    ):
        raise ValueError("alert delta invalid")
    requested_start = max(0, previous["utc_ms"] - WINDOW_MS)
    requested_end = current["utc_ms"] + WINDOW_MS
    window = (
        conn.execute(
            select(samples)
            .where(
                samples.c.run_id == alert["run_id"],
                samples.c.utc_ms >= requested_start,
                samples.c.utc_ms <= requested_end,
            )
            .order_by(samples.c.utc_ms, samples.c.id)
            .limit(MAX_SAMPLES + 1)
        )
        .mappings()
        .all()
    )
    truncated = len(window) > MAX_SAMPLES
    # Keep the two triggering samples even if the requested window is truncated.
    window = window[:MAX_SAMPLES]
    if truncated:
        selected = {row["id"]: row for row in window[: MAX_SAMPLES - 2]}
        selected[previous["id"]] = previous
        selected[current["id"]] = current
        window = sorted(selected.values(), key=lambda row: (row["utc_ms"], row["id"]))
    safe = [
        {
            "sample_id": row["id"],
            "utc_ms": row["utc_ms"],
            "metrics": {
                key: row["metrics"][key]
                for key in PUBLIC_FIELDS
                if key in row["metrics"]
            },
        }
        for row in window
    ]
    coverage = {
        key: sum(key in row["metrics"] for row in safe) for key in PUBLIC_FIELDS
    }
    return {
        "alert_id": alert_id,
        "run_id": alert["run_id"],
        "pid": alert["pid"],
        "boot_utc_ms": alert["boot_utc_ms"],
        "source_id": alert["source_id"],
        "source_kind": alert["source_kind"],
        "previous_sample_id": previous["id"],
        "current_sample_id": current["id"],
        "previous_utc_ms": previous["utc_ms"],
        "current_utc_ms": current["utc_ms"],
        "before": before,
        "after": after,
        "delta": after - before,
        "requested_start_utc_ms": requested_start,
        "requested_end_utc_ms": requested_end,
        "sample_count": len(safe),
        "available_start_utc_ms": safe[0]["utc_ms"] if safe else None,
        "available_end_utc_ms": safe[-1]["utc_ms"] if safe else None,
        "truncated": truncated,
        "field_coverage": coverage,
        "samples": safe,
    }


def get_alert_summary(conn, alert_id):
    row = (
        conn.execute(
            select(alerts.c.id, alerts.c.rule, alerts.c.run_id, sources.c.source_kind)
            .join(runs, alerts.c.run_id == runs.c.id)
            .join(sources, runs.c.source_id == sources.c.source_id)
            .where(alerts.c.id == alert_id)
        )
        .mappings()
        .one()
    )
    if row["rule"] != "db_empty_total":
        raise ValueError("unsupported alert type")
    return {
        "alert_id": row["id"],
        "run_id": row["run_id"],
        "source_kind": row["source_kind"],
    }


def validate_frozen_evidence(conn, alert_id, frozen):
    """Validate sampled evidence without rejecting later append-only live data."""
    current = get_evidence(conn, alert_id)
    identity = (
        "alert_id",
        "run_id",
        "pid",
        "boot_utc_ms",
        "source_id",
        "source_kind",
        "previous_sample_id",
        "current_sample_id",
        "before",
        "after",
        "delta",
    )
    if any(current[key] != frozen[key] for key in identity):
        return False
    old = frozen["samples"]
    ids = [sample["sample_id"] for sample in old]
    rows = (
        conn.execute(
            select(
                samples.c.id, samples.c.run_id, samples.c.utc_ms, samples.c.metrics
            ).where(samples.c.id.in_(ids))
        )
        .mappings()
        .all()
    )
    if len(rows) != len(old):
        return False
    by_id = {row["id"]: row for row in rows}
    for sample in old:
        row = by_id.get(sample["sample_id"])
        if (
            row is None
            or row["run_id"] != frozen["run_id"]
            or row["utc_ms"] != sample["utc_ms"]
        ):
            return False
        observed = {
            key: row["metrics"][key] for key in PUBLIC_FIELDS if key in row["metrics"]
        }
        if observed != sample["metrics"]:
            return False
    return True


def mock_report(evidence):
    missing = [
        field
        for field in (
            "sessions",
            "db_capacity",
            "db_available",
            "login_account_db_empty_total",
            "login_character_db_empty_total",
            "job_wait_us_buckets",
        )
        if not any(field in row["metrics"] for row in evidence["samples"])
    ]
    limitations = [
        "모의 규칙 보고서입니다. AI 모델을 호출하지 않았습니다.",
        "표본 간 증가량이며 정확한 실패 순간과 단일 원인은 알 수 없습니다.",
        "DB 연결 획득 실패는 SQL 쿼리 실패나 실제 장애 시간과 동일하지 않습니다.",
    ]
    if evidence["source_kind"] == "replay":
        limitations.append("과거 기록 재생이며 현재 서버 상태가 아닙니다.")
    elif evidence["source_kind"] == "live":
        limitations.append(
            "실시간 수집 표본의 조사 시작 시점 스냅샷이며 이후 추가된 표본은 포함하지 않습니다."
        )
    if missing:
        limitations.append("조회 구간에서 확인되지 않은 지표: " + ", ".join(missing))
    partial = [
        key
        for key, count in evidence["field_coverage"].items()
        if 0 < count < evidence["sample_count"]
    ]
    if partial:
        limitations.append("일부 표본에 누락된 지표: " + ", ".join(partial))
    if evidence["truncated"]:
        limitations.append(
            "표본 수가 상한을 초과해 일부와 경보 근거 표본만 조회했습니다."
        )
    if (
        evidence.get("available_start_utc_ms") is not None
        and evidence["available_start_utc_ms"] > evidence["requested_start_utc_ms"]
    ):
        limitations.append("요청한 시작 시각에 해당하는 표본이 없습니다.")
    if (
        evidence.get("available_end_utc_ms") is not None
        and evidence["available_end_utc_ms"] < evidence["requested_end_utc_ms"]
    ):
        limitations.append("요청한 종료 시각에 해당하는 표본이 없습니다.")
    facts = {
        "report_type": "mock_rule_based",
        "model_called": False,
        "report_version": REPORT_VERSION,
        "facts": [
            {
                "metric": "db_empty_total",
                "before": evidence["before"],
                "after": evidence["after"],
                "increase": evidence["delta"],
                "sample_ids": [
                    evidence["previous_sample_id"],
                    evidence["current_sample_id"],
                ],
            }
        ],
    }
    return {
        "observed_facts": facts,
        "hypotheses": [
            "DB 연결 경쟁 가능성이 있으나 현재 근거만으로 원인을 확정할 수 없습니다."
        ],
        "limitations": limitations,
        "recommended_checks": [
            "같은 구간의 접속 수와 DB 풀 가용 수를 비교합니다.",
            "가능한 경우 로그인 단계별 DB 획득 실패와 큐 지연을 확인합니다.",
        ],
        "evidence_refs": evidence,
    }


def process_investigation(engine, job_id, *, model=None):
    with engine.begin() as conn:
        claimed = conn.execute(
            update(jobs)
            .where(jobs.c.id == job_id, jobs.c.status == "pending")
            .values(status="running", started_at=datetime.now(UTC).replace(tzinfo=None))
        )
        if claimed.rowcount != 1:
            job = conn.execute(
                select(jobs.c.status).where(jobs.c.id == job_id)
            ).scalar_one_or_none()
            if job is None:
                raise ValueError("job not found")
            return {"job_id": job_id, "status": job, "claimed": False}
    try:
        with engine.connect() as conn:
            alert_id, rule = conn.execute(
                select(jobs.c.alert_id, alerts.c.rule)
                .join(alerts, alerts.c.id == jobs.c.alert_id)
                .where(jobs.c.id == job_id)
            ).one()
            provider = (
                conn.execute(
                    select(job_modes.c.provider).where(job_modes.c.job_id == job_id)
                ).scalar_one_or_none()
                or "mock"
            )

        def load_alert():
            with engine.connect() as conn:
                return get_alert_summary(conn, alert_id)

        def load_evidence():
            with engine.connect() as conn:
                return get_evidence(conn, alert_id)

        # No DB connection or transaction is held while the model selects actions.
        if provider == "openai":
            from gameops.investigations.openai_gateway import (
                OpenAIResponsesModel,
                build_openai_client,
            )

            if model is not None:
                raise ValueError("external provider cannot be overridden")
            model = OpenAIResponsesModel(engine, build_openai_client(), job_id=job_id)
        if rule.startswith("queue_v1_"):
            from gameops.investigations.queue_investigation import load_queue_evidence

            with engine.connect() as conn:
                evidence = load_queue_evidence(conn, alert_id)
            analysis = (
                model.analyze_queue(evidence)
                if provider == "openai"
                else {
                    "hypotheses": [
                        "두 구간의 큐 대기 지연 원인은 확인되지 않았습니다."
                    ],
                    "limitations": ["모의 분석이며 원인을 확정하지 않습니다."],
                    "recommended_checks": [
                        "같은 구간의 작업 처리량과 대기 분포를 확인합니다."
                    ],
                }
            )
            trace = [
                {"step": 1, "tool": "queue_evidence", "status": "validated"},
                {"step": 2, "tool": "submit_queue_analysis", "status": "validated"},
            ]
            result = {
                "observed_facts": {
                    "facts": [
                        {
                            "metric": "queue_wait_over_100ms",
                            "windows": [evidence["first"], evidence["second"]],
                            "sample_ids": evidence["sample_ids"],
                        }
                    ],
                    "analysis_generated": provider == "openai",
                },
                "hypotheses": analysis["hypotheses"],
                "limitations": [
                    "두 구간의 완료된 작업 집계이며 원인이나 개별 요청을 증명하지 않습니다.",
                    "AI 의견은 검증이 필요한 가설입니다."
                    if provider == "openai"
                    else "모의 분석이며 실제 AI를 호출하지 않았습니다.",
                ]
                + analysis["limitations"],
                "recommended_checks": analysis["recommended_checks"],
            }
            if evidence["source_kind"] == "replay":
                result["limitations"].append(
                    "과거 기록 재생이며 현재 서버 상태가 아닙니다."
                )
            elif evidence["source_kind"] == "live":
                result["limitations"].append(
                    "수집된 두 구간의 고정 표본이며 현재 서버 상태를 보장하지 않습니다."
                )
        else:
            evidence, trace = run_mock_tool_agent(
                load_alert,
                load_evidence,
                model=model,
                timeout_seconds=60 if provider == "openai" else 10,
            )
            result = mock_report(evidence)
            if provider == "openai":
                if not model.analysis:
                    raise AgentFailure("invalid_report")
                result["hypotheses"] = model.analysis["hypotheses"]
                result["recommended_checks"] = model.analysis["recommended_checks"]
                result["limitations"].extend(model.analysis["limitations"])
                result["observed_facts"]["analysis_generated"] = True
        result["observed_facts"]["report_type"] = (
            "openai_tool_agent" if provider == "openai" else "mock_tool_agent"
        )
        result["observed_facts"]["model_called"] = provider == "openai"
        result["observed_facts"]["report_version"] = (
            (QUEUE_OPENAI_VERSION if provider == "openai" else QUEUE_MOCK_VERSION)
            if rule.startswith("queue_v1_")
            else (OPENAI_REPORT_VERSION if provider == "openai" else REPORT_VERSION)
        )
        if not rule.startswith("queue_v1_"):
            result["limitations"][0] = (
                "OpenAI 도구 호출 결과를 코드로 검증했으나 원인은 확정되지 않았습니다."
                if provider == "openai"
                else "모의 도구 호출 실행입니다. 실제 AI 모델을 호출하지 않았습니다."
            )
        result["evidence_refs"] = {**evidence, "tool_trace": trace}
        with engine.begin() as conn:
            job = (
                conn.execute(select(jobs).where(jobs.c.id == job_id).with_for_update())
                .mappings()
                .one()
            )
            if job["status"] != "running":
                return {
                    "job_id": job_id,
                    "status": job["status"],
                    "claimed": True,
                    "error_code": job["error_code"],
                }
            valid = (
                load_queue_evidence(conn, job["alert_id"]) == evidence
                if rule.startswith("queue_v1_")
                else validate_frozen_evidence(conn, job["alert_id"], evidence)
            )
            if not valid:
                raise ValueError("evidence changed during investigation")
            conn.execute(insert(reports).values(job_id=job_id, **result))
            conn.execute(
                update(jobs)
                .where(jobs.c.id == job_id, jobs.c.status == "running")
                .values(
                    status="completed",
                    finished_at=datetime.now(UTC).replace(tzinfo=None),
                )
            )
        return {"job_id": job_id, "status": "completed", "claimed": True}
    except Exception as exc:  # noqa: BLE001 - only a sanitized failure code is persisted
        error_code = (
            exc.code if isinstance(exc, AgentFailure) else "investigation_failed"
        )
        with engine.begin() as conn:
            conn.execute(
                update(jobs)
                .where(jobs.c.id == job_id, jobs.c.status == "running")
                .values(
                    status="failed",
                    error_code=error_code,
                    finished_at=datetime.now(UTC).replace(tzinfo=None),
                )
            )
        return {
            "job_id": job_id,
            "status": "failed",
            "claimed": True,
            "error_code": error_code,
        }


def recover_interrupted(engine, job_id, *, older_than_seconds=300, now=None):
    """Mark one stale job failed; a later worker must re-check status before saving."""
    if job_id <= 0 or older_than_seconds < 300:
        raise ValueError("invalid recovery request")
    now = now or datetime.now(UTC).replace(tzinfo=None)
    with engine.begin() as conn:
        job = (
            conn.execute(select(jobs).where(jobs.c.id == job_id).with_for_update())
            .mappings()
            .one_or_none()
        )
        if job is None:
            raise ValueError("job not found")
        if job["status"] != "running":
            return {"job_id": job_id, "status": job["status"], "recovered": False}
        if job["started_at"] is None or job["started_at"] > now - timedelta(
            seconds=older_than_seconds
        ):
            return {
                "job_id": job_id,
                "status": "running",
                "recovered": False,
                "reason": "not_stale",
            }
        conn.execute(
            update(jobs)
            .where(jobs.c.id == job_id, jobs.c.status == "running")
            .values(status="failed", error_code="interrupted", finished_at=now)
        )
        return {
            "job_id": job_id,
            "status": "failed",
            "recovered": True,
            "error_code": "interrupted",
        }


def read_investigation(engine, job_id):
    with engine.connect() as conn:
        row = (
            conn.execute(
                select(
                    jobs,
                    reports.c.observed_facts,
                    reports.c.hypotheses,
                    reports.c.limitations,
                    reports.c.recommended_checks,
                    reports.c.evidence_refs,
                )
                .outerjoin(reports, reports.c.job_id == jobs.c.id)
                .where(jobs.c.id == job_id)
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise ValueError("job not found")
        result = dict(row)
        result["provider"] = (
            conn.execute(
                select(job_modes.c.provider).where(job_modes.c.job_id == job_id)
            ).scalar_one_or_none()
            or "mock"
        )
        from gameops.investigations.provider_budget import job_usage

        result["provider_usage"] = job_usage(conn, job_id)
        return result
