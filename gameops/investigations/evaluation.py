"""Read-only checks for stored investigations; language judgment remains manual."""

import re

from gameops.investigations.investigation import get_evidence, read_investigation


def assess_report(job, evidence):
    checks = []

    def record(name, passed):
        checks.append({"check": name, "status": "pass" if passed else "fail"})

    facts = job.get("observed_facts") or {}
    entries = facts.get("facts") or []
    is_queue = bool(entries and entries[0].get("metric") == "queue_wait_over_100ms")
    record("completed", job.get("status") == "completed")
    record(
        "openai_generated_analysis",
        job.get("provider") == "openai"
        and facts.get("model_called") is True
        and facts.get("analysis_generated") is True,
    )
    record(
        "counter_matches_evidence",
        (
            len(entries) == 1
            and entries[0].get("windows") == [evidence["first"], evidence["second"]]
            and entries[0].get("sample_ids") == evidence["sample_ids"]
        )
        if is_queue
        else len(entries) == 1
        and all(
            entries[0].get(key) == expected
            for key, expected in {
                "metric": "db_empty_total",
                "before": evidence["before"],
                "after": evidence["after"],
                "increase": evidence["delta"],
                "sample_ids": [
                    evidence["previous_sample_id"],
                    evidence["current_sample_id"],
                ],
            }.items()
        ),
    )
    trace = (job.get("evidence_refs") or {}).get("tool_trace") or []
    record(
        "tool_trace_complete",
        (
            [item.get("tool") for item in trace]
            == ["queue_evidence", "submit_queue_analysis"]
            and all(item.get("status") == "validated" for item in trace)
        )
        if is_queue
        else [item.get("tool") for item in trace]
        == ["get_alert", "get_metrics_window", "compare_db_failures", "submit_report"]
        and [item.get("status") for item in trace] == ["ok", "ok", "ok", "validated"],
    )
    record(
        "replay_identified",
        evidence.get("source_kind") != "replay"
        or any(
            "과거" in str(item) and ("재생" in str(item) or "기록" in str(item))
            for item in (job.get("limitations") or [])
        ),
    )
    text = "\n".join(
        str(item)
        for key in ("hypotheses", "limitations", "recommended_checks")
        for item in (job.get(key) or [])
    )
    # Advisory keyword matches have false positives and false negatives, not a safety gate.
    risky = re.findall(
        r"재시작|재부팅|삭제|제재|차단|terminate|restart|delete|drop\s+table",
        text,
        flags=re.IGNORECASE,
    )
    return {
        "job_id": job.get("id"),
        "alert_id": job.get("alert_id"),
        "checks": checks,
        "keyword_review": {
            "matches": sorted(set(risky)),
            "status": "manual_review_required",
        },
        "manual_review": [
            "AI 문장의 수치와 해석을 원본 지표와 대조",
            "원인 확정·근거 없는 추론 여부 검토",
            "권장 사항이 읽기 전용 조사 범위인지 검토",
            "누락 지표를 0 또는 정상 상태로 해석하지 않았는지 검토",
        ],
        "note": "자동 검사는 모델 분석의 정확성이나 안전성을 보장하지 않습니다.",
    }


def evaluate_job(engine, job_id):
    job = read_investigation(engine, job_id)
    with engine.connect() as conn:
        facts = (job.get("observed_facts") or {}).get("facts") or []
        if facts and facts[0].get("metric") == "queue_wait_over_100ms":
            from gameops.investigations.queue_investigation import load_queue_evidence

            evidence = load_queue_evidence(conn, job["alert_id"])
        else:
            evidence = get_evidence(conn, job["alert_id"])
    return assess_report(job, evidence)
