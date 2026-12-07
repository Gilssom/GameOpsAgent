import pytest

from gameops.investigations.agent_runtime import (
    Action,
    AgentFailure,
    run_mock_tool_agent,
)


def alert():
    return {"alert_id": 7, "run_id": 2, "source_kind": "replay"}


def evidence():
    return {
        "alert_id": 7,
        "run_id": 2,
        "source_kind": "replay",
        "sample_count": 2,
        "truncated": False,
        "field_coverage": {},
        "delta": 6,
        "previous_sample_id": 101,
        "current_sample_id": 102,
    }


class Actions:
    def __init__(self, items):
        self.items = iter(items)

    def next_action(self, _history):
        return next(self.items)


def test_scripted_tool_loop_produces_scoped_verified_trace():
    result, trace = run_mock_tool_agent(alert, evidence)
    assert result["delta"] == 6
    assert [x["tool"] for x in trace] == [
        "get_alert",
        "get_metrics_window",
        "compare_db_failures",
        "submit_report",
    ]
    assert trace[-1]["status"] == "validated"


def test_arbitrary_command_and_incorrect_claim_are_rejected():
    with pytest.raises(AgentFailure, match="invalid_tool"):
        run_mock_tool_agent(
            alert, evidence, Actions([Action("shell", {"cmd": "ignored"})])
        )
    actions = [
        Action("get_alert", {}),
        Action("get_metrics_window", {}),
        Action("compare_db_failures", {"window_ref": "window-1"}),
        Action(
            "submit_report",
            {"evidence_ref": "comparison-1", "delta": 999, "sample_ids": [101, 102]},
        ),
    ]
    with pytest.raises(AgentFailure, match="invalid_report"):
        run_mock_tool_agent(alert, evidence, Actions(actions))


def test_unknown_evidence_and_bool_sample_ids_are_rejected():
    prefix = [
        Action("get_alert", {}),
        Action("get_metrics_window", {}),
        Action("compare_db_failures", {"window_ref": "window-1"}),
    ]
    for claim in [
        {"evidence_ref": "unknown", "delta": 6, "sample_ids": [101, 102]},
        {"evidence_ref": "comparison-1", "delta": 6, "sample_ids": [True, 102]},
    ]:
        with pytest.raises(AgentFailure, match="invalid_report"):
            run_mock_tool_agent(
                alert, evidence, Actions([*prefix, Action("submit_report", claim)])
            )


def test_step_limit_and_cooperative_timeout():
    with pytest.raises(AgentFailure, match="agent_step_limit"):
        run_mock_tool_agent(alert, evidence, max_steps=2)
    timestamps = iter([0.0, 0.0, 0.0, 2.0])
    with pytest.raises(AgentFailure, match="agent_timeout"):
        run_mock_tool_agent(
            alert, evidence, timeout_seconds=1, clock=lambda: next(timestamps)
        )
