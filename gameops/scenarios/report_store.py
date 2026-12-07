"""Agent DB storage for manually requested synthetic reports only."""

import json
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import insert, select

from gameops.scenarios.case_ai import ALLOWED, build_payload
from gameops.storage.schema import scenario_reports


def save_report(engine, rule, report, *, recovered=False):
    if rule not in ALLOWED:
        raise ValueError("unknown scenario")
    payload = build_payload(rule)
    identifier = (
        str(
            uuid5(
                NAMESPACE_URL,
                rule + json.dumps(report, sort_keys=True, ensure_ascii=False),
            )
        )
        if recovered
        else str(uuid4())
    )
    context = json.loads(payload["input"])
    if recovered:
        context["storage_origin"] = "session_recovered_unverified"
    record = {
        "id": identifier,
        "rule": rule,
        "source": "synthetic",
        "provider": "openai",
        "model": payload["model"],
        "context": context,
        "report": report,
        "created_at": datetime.now(UTC).replace(tzinfo=None),
    }
    with engine.begin() as conn:
        existing = (
            conn.execute(
                select(scenario_reports.c.id).where(scenario_reports.c.id == identifier)
            ).first()
            if recovered
            else None
        )
        if existing is None:
            conn.execute(insert(scenario_reports).values(**record))
    return record["id"]


def list_reports(engine, rule, limit=20):
    if rule not in ALLOWED or not 1 <= limit <= 50:
        raise ValueError("invalid report query")
    with engine.connect() as conn:
        rows = (
            conn.execute(
                select(scenario_reports)
                .where(scenario_reports.c.rule == rule)
                .order_by(
                    scenario_reports.c.created_at.desc(), scenario_reports.c.id.desc()
                )
                .limit(limit)
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]
