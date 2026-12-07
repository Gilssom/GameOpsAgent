"""Synthetic cases only: allowlisted aggregates for a manually requested AI report."""

import json

from gameops.investigations.agent_runtime import AgentFailure
from gameops.scenarios.casebook import build_cases

ALLOWED = {"reconnect_frequency", "duplicate_reward", "pickup_frequency"}


def build_payload(rule):
    if rule not in ALLOWED:
        raise ValueError("unknown case")
    case = next(row for row in build_cases() if row["rule"] == rule)
    data = {
        "case_kind": rule,
        "source_type": "synthetic",
        "observed_count": case["count"],
        "relative_duration_seconds": case["end_seconds"] - case["start_seconds"],
        "threshold_count": case["count"],
        "threshold_window_seconds": 60 if rule != "duplicate_reward" else None,
    }
    return {
        "model": "gpt-6-luna",
        "store": False,
        "max_output_tokens": 512,
        "instructions": (
            "You are reviewing a synthetic demonstration, not a real incident. "
            "Return JSON only with arrays hypotheses, limitations, recommended_checks, "
            "each containing 1-3 concise Korean strings. Do not claim a cause or abuse, "
            "issue commands, prescribe sanctions, or treat a repeated request as a duplicate payment. "
            "The given counts are test-only and thresholds are provisional."
        ),
        "input": json.dumps(data, ensure_ascii=True),
    }


def parse_report(response):
    if getattr(response, "status", None) != "completed":
        raise AgentFailure("scenario_response_incomplete")
    raw = getattr(response, "output_text", None)
    if not isinstance(raw, str) or len(raw) > 6000:
        raise AgentFailure("scenario_response_invalid")
    try:
        report = json.loads(raw)
    except (ValueError, TypeError):
        raise AgentFailure("scenario_response_invalid") from None
    keys = {"hypotheses", "limitations", "recommended_checks"}
    if not isinstance(report, dict) or set(report) != keys:
        raise AgentFailure("scenario_response_invalid")
    for value in report.values():
        if not isinstance(value, list) or not 1 <= len(value) <= 3:
            raise AgentFailure("scenario_response_invalid")
        if any(
            not isinstance(item, str) or not item.strip() or len(item) > 400
            for item in value
        ):
            raise AgentFailure("scenario_response_invalid")
    return report


def investigate_synthetic(rule, model):
    """Use the existing gateway's reservation, timeout and no-retry policy."""
    return parse_report(model._send(build_payload(rule)))
