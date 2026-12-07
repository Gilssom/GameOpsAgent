"""Bounded fake-model tool loop. No LLM provider, shell, or arbitrary SQL."""

from dataclasses import dataclass
from time import monotonic


class AgentFailure(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Action:
    name: str
    args: dict
    analysis: dict | None = None


class ScriptedMockModel:
    """Deterministic test double; it does not reason or call an external model."""

    def next_action(self, history):
        if not history:
            return Action("get_alert", {})
        if len(history) == 1:
            return Action("get_metrics_window", {})
        if len(history) == 2:
            return Action("compare_db_failures", {"window_ref": "window-1"})
        comparison = history[-1]["result"]
        return Action(
            "submit_report",
            {
                "evidence_ref": "comparison-1",
                "delta": comparison["delta"],
                "sample_ids": comparison["sample_ids"],
            },
        )


def run_mock_tool_agent(
    load_alert,
    load_evidence,
    model=None,
    *,
    max_steps=6,
    timeout_seconds=10,
    clock=monotonic,
):
    if not 1 <= max_steps <= 20 or not 0 < timeout_seconds <= 60:
        raise ValueError("invalid agent limits")
    model = model or ScriptedMockModel()
    deadline = clock() + timeout_seconds
    history, trace, evidence = [], [], None

    def check_deadline():
        if clock() >= deadline:
            raise AgentFailure("agent_timeout")

    for _ in range(max_steps):
        check_deadline()
        action = model.next_action(history)
        check_deadline()
        if not isinstance(action, Action) or not isinstance(action.args, dict):
            raise AgentFailure("invalid_action")
        name, args = action.name, action.args
        if name == "get_alert" and not args and not history:
            summary = load_alert()
            result = {
                "alert_id": summary["alert_id"],
                "run_id": summary["run_id"],
                "source_kind": summary["source_kind"],
                "evidence_ref": "alert-1",
            }
        elif (
            name == "get_metrics_window"
            and not args
            and [h["name"] for h in history] == ["get_alert"]
        ):
            evidence = load_evidence()
            ranges = {}
            pair = {}
            by_id = {
                sample.get("sample_id"): sample.get("metrics", {})
                for sample in evidence.get("samples", [])
            }
            for field in (
                "sessions",
                "db_capacity",
                "db_available",
                "login_account_db_empty_total",
                "login_character_db_empty_total",
            ):
                values = [
                    sample["metrics"][field]
                    for sample in evidence.get("samples", [])
                    if field in sample["metrics"]
                    and type(sample["metrics"][field]) is int
                ]
                if values:
                    ranges[field] = {
                        "min": min(values),
                        "max": max(values),
                        "first": values[0],
                        "last": values[-1],
                        "count": len(values),
                    }
                before = by_id.get(evidence.get("previous_sample_id"), {}).get(field)
                after = by_id.get(evidence.get("current_sample_id"), {}).get(field)
                if (
                    type(before) is int
                    and type(after) is int
                    and before >= 0
                    and after >= 0
                ):
                    pair[field] = {"before": before, "after": after}
            result = {
                "evidence_ref": "window-1",
                "sample_count": evidence["sample_count"],
                "truncated": evidence["truncated"],
                "field_coverage": evidence["field_coverage"],
                "metric_ranges": ranges,
                "alert_pair_metrics": pair,
            }
        elif (
            name == "compare_db_failures"
            and args == {"window_ref": "window-1"}
            and [h["name"] for h in history] == ["get_alert", "get_metrics_window"]
        ):
            result = {
                "evidence_ref": "comparison-1",
                "delta": evidence["delta"],
                "sample_ids": [
                    evidence["previous_sample_id"],
                    evidence["current_sample_id"],
                ],
            }
        elif name == "submit_report":
            if [h["name"] for h in history] != [
                "get_alert",
                "get_metrics_window",
                "compare_db_failures",
            ]:
                raise AgentFailure("invalid_report_sequence")
            comparison = history[-1]["result"]
            if (
                set(args) != {"evidence_ref", "delta", "sample_ids"}
                or args["evidence_ref"] != "comparison-1"
                or isinstance(args["delta"], bool)
                or not isinstance(args["delta"], int)
                or args["delta"] != comparison["delta"]
                or not isinstance(args["sample_ids"], list)
                or any(type(item) is not int for item in args["sample_ids"])
                or args["sample_ids"] != comparison["sample_ids"]
            ):
                raise AgentFailure("invalid_report_evidence")
            check_deadline()
            trace.append({"step": len(trace) + 1, "tool": name, "status": "validated"})
            return evidence, trace
        else:
            raise AgentFailure("invalid_tool")
        check_deadline()
        history.append({"name": name, "result": result})
        trace.append(
            {
                "step": len(trace) + 1,
                "tool": name,
                "status": "ok",
                "evidence_ref": result["evidence_ref"],
            }
        )
    raise AgentFailure("agent_step_limit")
