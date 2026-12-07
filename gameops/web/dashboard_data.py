"""Bounded read-only queries used by the local dashboard."""

from sqlalchemy import select

from gameops.investigations.investigation import get_evidence
from gameops.storage.schema import (
    alerts,
    job_modes,
    jobs,
    live_streams,
    queue_evidence,
    runs,
    samples,
    sources,
)

LIVE_METRICS = (
    "sessions",
    "db_capacity",
    "db_available",
    "db_empty_total",
    "invalid_frames_total",
    "recv_packets_total",
    "combat_accepted_total",
    "combat_rejected_total",
)


def recent_live_metrics(engine, limit=120, *, name="game_server_local"):
    if not 1 <= limit <= 500:
        raise ValueError("invalid limit")
    with engine.connect() as conn:
        source = conn.scalar(
            select(live_streams.c.source_id).where(live_streams.c.name == name)
        )
        if source is None:
            return {"items": [], "limit": limit}
        rows = (
            conn.execute(
                select(samples.c.utc_ms, samples.c.run_id, samples.c.metrics)
                .where(samples.c.source_id == source)
                .order_by(samples.c.id.desc())
                .limit(limit)
            )
            .mappings()
            .all()
        )
        return {
            "items": [
                {
                    "utc_ms": row["utc_ms"],
                    "run_id": row["run_id"],
                    "metrics": {
                        key: row["metrics"][key]
                        for key in LIVE_METRICS
                        if key in row["metrics"] and type(row["metrics"][key]) is int
                    },
                }
                for row in reversed(rows)
            ],
            "limit": limit,
        }


def list_dashboard_alerts(engine, limit=100):
    with engine.connect() as conn:
        rows = (
            conn.execute(
                select(
                    alerts.c.id,
                    alerts.c.rule,
                    alerts.c.observed_delta,
                    alerts.c.status,
                    alerts.c.run_id,
                    samples.c.utc_ms,
                    sources.c.source_kind,
                    sources.c.source_path,
                    runs.c.source_id,
                )
                .select_from(
                    alerts.join(samples, samples.c.id == alerts.c.current_sample_id)
                    .join(runs, runs.c.id == alerts.c.run_id)
                    .join(sources, sources.c.source_id == runs.c.source_id)
                )
                .order_by(alerts.c.id.desc())
                .limit(limit)
            )
            .mappings()
            .all()
        )
        result = []
        for row in rows:
            item = dict(row)
            path = item.pop("source_path", "")
            item["synthetic"] = (
                path.replace("\\", "/").rsplit("/", 1)[-1].startswith("SYNTHETIC_")
            )
            item["isolated_test"] = (
                path.replace("\\", "/").rsplit("/", 1)[-1].startswith("ISOLATED_")
            )
            result.append(item)
        return result


def dashboard_alert_detail(engine, alert_id):
    with engine.connect() as conn:
        row = (
            conn.execute(
                select(
                    alerts,
                    runs.c.pid,
                    runs.c.boot_utc_ms,
                    runs.c.source_id,
                    sources.c.source_kind,
                )
                .join(runs, runs.c.id == alerts.c.run_id)
                .join(sources, sources.c.source_id == runs.c.source_id)
                .where(alerts.c.id == alert_id)
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise ValueError("alert not found")
        alert = dict(row)
        result = {
            "alert": alert,
            "investigation_supported": alert["rule"] == "db_empty_total"
            or alert["rule"].startswith("queue_v1_"),
        }
        if alert["rule"] == "db_empty_total":
            result["evidence"] = get_evidence(conn, alert_id)
        elif alert["rule"].startswith("queue_v1_"):
            evidence = (
                conn.execute(
                    select(queue_evidence).where(queue_evidence.c.alert_id == alert_id)
                )
                .mappings()
                .one_or_none()
            )
            result["queue_evidence"] = dict(evidence) if evidence else None
        last_job = (
            conn.execute(
                select(
                    jobs.c.id, jobs.c.status, jobs.c.error_code, job_modes.c.provider
                )
                .outerjoin(job_modes, job_modes.c.job_id == jobs.c.id)
                .where(jobs.c.alert_id == alert_id)
                .order_by(jobs.c.id.desc())
                .limit(1)
            )
            .mappings()
            .one_or_none()
        )
        result["latest_job"] = dict(last_job) if last_job else None
        recent_jobs = (
            conn.execute(
                select(
                    jobs.c.id, jobs.c.status, jobs.c.error_code, job_modes.c.provider
                )
                .outerjoin(job_modes, job_modes.c.job_id == jobs.c.id)
                .where(jobs.c.alert_id == alert_id)
                .order_by(jobs.c.id.desc())
                .limit(100)
            )
            .mappings()
            .all()
        )
        by_provider = {}
        for job in recent_jobs:
            by_provider.setdefault(job["provider"] or "mock", dict(job))
        result["latest_jobs"] = by_provider
        return result
