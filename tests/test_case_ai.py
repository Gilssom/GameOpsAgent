import json
from types import SimpleNamespace

import pytest

from gameops.investigations.agent_runtime import AgentFailure
from gameops.scenarios.case_ai import build_payload, investigate_synthetic


def test_payload_has_only_synthetic_aggregate_and_relative_time():
    payload = build_payload("pickup_frequency")
    data = json.loads(payload["input"])
    assert data == {
        "case_kind": "pickup_frequency",
        "source_type": "synthetic",
        "observed_count": 100,
        "relative_duration_seconds": 49.5,
        "threshold_count": 100,
        "threshold_window_seconds": 60,
    }
    assert payload["store"] is False
    assert not any(
        term in payload["input"]
        for term in ("demo-", "synthetic-", "grant-", "event_id")
    )
    with pytest.raises(ValueError):
        build_payload("anything_else")


def test_fake_model_and_untrusted_responses():
    class FakeModel:
        def _send(self, payload):
            assert payload["store"] is False
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "hypotheses": ["가설"],
                        "limitations": ["한계"],
                        "recommended_checks": ["확인"],
                    }
                ),
            )

    assert investigate_synthetic("duplicate_reward", FakeModel())["hypotheses"] == [
        "가설"
    ]
    fake = FakeModel()
    fake._send = lambda _: SimpleNamespace(status="incomplete", output_text="{}")
    with pytest.raises(AgentFailure):
        investigate_synthetic("duplicate_reward", fake)
    fake._send = lambda _: SimpleNamespace(
        status="completed",
        output_text='{"hypotheses":[],"limitations":[],"recommended_checks":[]}',
    )
    with pytest.raises(AgentFailure):
        investigate_synthetic("duplicate_reward", fake)
