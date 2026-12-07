import json
from types import SimpleNamespace

import pytest

from gameops.investigations.agent_runtime import AgentFailure, run_mock_tool_agent
from gameops.investigations.openai_contract import build_request, parse_response


def history():
    return [
        {
            "name": "get_alert",
            "result": {
                "alert_id": 918273,
                "run_id": 42,
                "evidence_ref": "alert-1",
                "source_kind": "replay",
                "path": "C:/private/file.log",
            },
        },
        {
            "name": "get_metrics_window",
            "result": {
                "evidence_ref": "window-1",
                "sample_count": 2,
                "truncated": False,
                "field_coverage": {"sessions": 2, "password": 2},
            },
        },
        {
            "name": "compare_db_failures",
            "result": {
                "evidence_ref": "comparison-1",
                "delta": 6,
                "sample_ids": [712345, 712346],
            },
        },
    ]


def response(name, args, status="completed"):
    call = SimpleNamespace(type="function_call", name=name, arguments=json.dumps(args))
    return SimpleNamespace(status=status, output=[call])


def test_request_never_exposes_identifiers_or_unknown_fields():
    payload = build_request(history())
    serialized = json.dumps(payload)
    for secret in ("918273", "712345", "712346", "C:/private", "password", '"run_id"'):
        assert secret not in serialized
    assert '"before"' in serialized and '"after"' in serialized
    assert payload["store"] is False and payload["parallel_tool_calls"] is False


def test_each_request_restricts_the_next_tool_and_rejects_out_of_order():
    h = history()
    expected = (
        "get_alert",
        "get_metrics_window",
        "compare_db_failures",
        "submit_report",
    )
    for index, name in enumerate(expected):
        assert build_request(h[:index])["tool_choice"] == {
            "type": "function",
            "name": name,
        }
    with pytest.raises(AgentFailure, match="invalid_tool"):
        parse_response(response("get_alert", {}), h[:1])


def test_submit_uses_local_sample_ids_and_preserves_verification():
    h = history()
    action = parse_response(
        response(
            "submit_report",
            {
                "evidence_ref": "comparison-1",
                "delta": 6,
                "sample_refs": ["before", "after"],
                "hypotheses": ["연결 경쟁 가능성"],
                "limitations": ["원인 불명"],
                "recommended_checks": ["풀 지표 확인"],
            },
        ),
        h,
    )
    assert action.args["sample_ids"] == [712345, 712346]
    assert "sample_refs" not in action.args


def test_unknown_tool_incomplete_or_bad_reference_rejected():
    with pytest.raises(AgentFailure, match="invalid_tool"):
        parse_response(response("shell", {}), [])
    with pytest.raises(AgentFailure, match="provider_incomplete"):
        parse_response(response("get_alert", {}, status="incomplete"), [])
    with pytest.raises(AgentFailure, match="invalid_report"):
        parse_response(
            response(
                "submit_report",
                {
                    "evidence_ref": "comparison-1",
                    "delta": 6,
                    "sample_refs": ["other", "after"],
                    "hypotheses": ["가능성"],
                    "limitations": ["한계"],
                    "recommended_checks": ["확인"],
                },
            ),
            history(),
        )


def test_history_shape_and_unexpected_types_fail_closed():
    h = history()
    h[1]["result"]["sample_count"] = True
    with pytest.raises(AgentFailure, match="invalid_context"):
        build_request(h)
    with pytest.raises(ValueError):
        build_request([], model="unexpected-model")


def test_missing_metric_is_not_replaced_with_zero():
    h = history()
    h[1]["result"]["field_coverage"] = {}
    h[1]["result"]["metric_ranges"] = {}
    payload = build_request(h[:2])
    sent = json.loads(payload["input"][1]["content"])["prior_tool_results"][1]["result"]
    assert sent["field_coverage"] == {}
    assert sent["metric_ranges"] == {}
    assert "db_available" not in sent["metric_ranges"]


def test_replay_context_is_allowlisted_and_pair_is_separate():
    h = history()
    h[1]["result"]["metric_ranges"] = {
        "sessions": {"min": 0, "max": 50, "first": 0, "last": 50, "count": 2}
    }
    h[1]["result"]["alert_pair_metrics"] = {
        "sessions": {"before": 5, "after": 6},
        "password": {"before": 1, "after": 2},
    }
    payload = build_request(h[:2])
    sent = json.loads(payload["input"][1]["content"])["prior_tool_results"]
    assert sent[0]["result"]["source_type"] == "replay"
    assert sent[1]["result"]["metric_ranges"]["sessions"]["last"] == 50
    assert sent[1]["result"]["alert_pair_metrics"] == {
        "sessions": {"before": 5, "after": 6}
    }
    h[0]["result"]["source_kind"] = "C:/sensitive/log"
    assert (
        json.loads(build_request(h[:1])["input"][1]["content"])["prior_tool_results"][
            0
        ]["result"]["source_type"]
        == "unknown"
    )


def test_four_turn_openai_contract_with_fake_transport_only():
    sent = []

    class FakeContractModel:
        def next_action(self, prior):
            sent.append(build_request(prior))
            if len(prior) == 0:
                wire = response("get_alert", {})
            elif len(prior) == 1:
                wire = response("get_metrics_window", {})
            elif len(prior) == 2:
                wire = response("compare_db_failures", {"window_ref": "window-1"})
            else:
                wire = response(
                    "submit_report",
                    {
                        "evidence_ref": "comparison-1",
                        "delta": 6,
                        "sample_refs": ["before", "after"],
                        "hypotheses": ["연결 경쟁 가능성"],
                        "limitations": ["원인 불명"],
                        "recommended_checks": ["풀 지표 확인"],
                    },
                )
            return parse_response(wire, prior)

    alert = lambda: {"alert_id": 918273, "run_id": 42, "source_kind": "replay"}
    evidence = lambda: {
        "sample_count": 2,
        "truncated": False,
        "field_coverage": {"sessions": 2},
        "samples": [{"metrics": {"sessions": 3}}, {"metrics": {"sessions": 5}}],
        "delta": 6,
        "previous_sample_id": 712345,
        "current_sample_id": 712346,
    }
    value, trace = run_mock_tool_agent(alert, evidence, FakeContractModel())
    assert value["delta"] == 6 and len(trace) == 4 and len(sent) == 4
    final_wire = json.dumps(sent[-1])
    assert "712345" not in final_wire and "918273" not in final_wire
    assert '"model": "gpt-6-luna"' in final_wire


def test_tool_separates_alert_pair_from_full_window():
    from gameops.investigations.agent_runtime import ScriptedMockModel

    captured = []

    class CaptureModel(ScriptedMockModel):
        def next_action(self, prior):
            if len(prior) == 2:
                captured.append(prior[1]["result"])
            return super().next_action(prior)

    alert = lambda: {"alert_id": 1, "run_id": 1, "source_kind": "replay"}
    evidence = lambda: {
        "sample_count": 3,
        "truncated": False,
        "field_coverage": {"sessions": 3},
        "samples": [
            {"sample_id": 1, "metrics": {"sessions": 100}},
            {"sample_id": 2, "metrics": {"sessions": 4}},
            {"sample_id": 3, "metrics": {"sessions": 7}},
        ],
        "delta": 2,
        "previous_sample_id": 2,
        "current_sample_id": 3,
    }
    run_mock_tool_agent(alert, evidence, CaptureModel())
    assert captured[0]["metric_ranges"]["sessions"]["max"] == 100
    assert captured[0]["alert_pair_metrics"]["sessions"] == {"before": 4, "after": 7}
