import json
from types import SimpleNamespace

import pytest

from gameops.investigations.agent_runtime import AgentFailure
from gameops.investigations.queue_investigation import (
    parse_queue_response,
    queue_request,
)


def test_queue_payload_uses_only_anonymized_aggregates():
    evidence = {
        "source_kind": "live",
        "source_id": "private-source",
        "alert_id": 999999,
        "sample_ids": [111111, 222222, 333333],
        "timestamps": [500000, 505000, 510000],
        "first": {"total": 100, "slow": 10, "breached": True},
        "second": {"total": 120, "slow": 15, "breached": True},
        "policy": {
            "min_samples": 100,
            "slow_percent": 10,
            "max_gap_ms": 15000,
            "slow_over_ms": 100,
        },
    }
    payload = queue_request(evidence)
    raw = json.dumps(payload)
    assert all(
        secret not in raw for secret in ("private-source", "999999", "111111", "500000")
    )
    safe = json.loads(payload["input"][1]["content"])
    assert safe["source_type"] == "unknown" and safe["windows"][0] == {
        "total": 100,
        "over_100ms": 10,
        "duration_ms": 5000,
    }
    assert payload["store"] is False


def test_bad_queue_model_response_fails_closed():
    bad = SimpleNamespace(
        status="completed",
        output=[
            SimpleNamespace(
                type="function_call",
                name="submit_queue_analysis",
                arguments=json.dumps(
                    {
                        "hypotheses": [],
                        "limitations": ["x"],
                        "recommended_checks": ["y"],
                    }
                ),
            )
        ],
    )
    with pytest.raises(AgentFailure, match="invalid_report"):
        parse_queue_response(bad)
