"""LangGraph orchestration for the isolated unexpected-drop investigation."""

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context


class InvestigationState(TypedDict, total=False):
    reports: dict[str, dict[str, list[str]]]
    failed: bool
    error_code: str
    combined: dict


# Model-selected handoff values are finite and contain no identifiers or raw text.
HANDOFF_CATEGORIES = frozenset(
    {
        "mapping_or_linkage",
        "definition_version",
        "test_data",
        "event_processing",
        "reproduction",
        "insufficient_evidence",
        "timing",
        "unexpected_drop",
        "other",
    }
)
HANDOFF_FIELDS = ("hypotheses", "limitations", "recommended_checks")
_CATEGORY_WORDS = {
    "mapping_or_linkage": ("매핑", "연결", "귀속", "식별"),
    "definition_version": ("버전", "정의"),
    "test_data": ("테스트", "시험", "데이터"),
    "event_processing": ("이벤트", "처리", "기록"),
    "reproduction": ("재현", "반복"),
}


def valid_handoff(value):
    return (
        isinstance(value, dict)
        and set(value) == set(HANDOFF_FIELDS)
        and all(
            isinstance(value[field], list)
            and len(value[field]) <= 3
            and all(
                isinstance(x, str) and x in HANDOFF_CATEGORIES for x in value[field]
            )
            and len(set(value[field])) == len(value[field])
            for field in HANDOFF_FIELDS
        )
    )


def normalize_handoff(value):
    """Accept duplicate/extra valid categories but never accept non-allowlisted data."""
    if not isinstance(value, dict) or set(value) != set(HANDOFF_FIELDS):
        raise ValueError("invalid handoff")
    normalized = {}
    for field in HANDOFF_FIELDS:
        values = value[field]
        if not isinstance(values, list) or len(values) > 32:
            raise ValueError("invalid handoff")
        if any(
            not isinstance(item, str) or item not in HANDOFF_CATEGORIES
            for item in values
        ):
            raise ValueError("invalid handoff")
        normalized[field] = list(dict.fromkeys(values))[:3]
    return normalized


def approved_handoff(reports):
    """Forward model-selected categories by meaning; never forward free text."""
    result = {}
    for role in ("evidence", "cause"):
        report = reports.get(role)
        if report is None:
            continue
        selected = report.get("handoff")
        if valid_handoff(selected):
            result[role] = {
                "source": "model_selected",
                **{field: list(selected[field]) for field in HANDOFF_FIELDS},
            }
            continue
        # Older saved reports lack structured handoffs. Retain a clearly labeled,
        # lossy fallback for compatibility without transmitting any free text.
        fallback = {}
        for field in HANDOFF_FIELDS:
            text = " ".join(report.get(field, []))
            fallback[field] = [
                name
                for name, words in _CATEGORY_WORDS.items()
                if any(word in text for word in words)
            ][:3]
        result[role] = {"source": "legacy_heuristic", **fallback}
    return result


def build_investigation_graph(run_role, finish):
    """No checkpoint, tools, tracing or retry; durable statuses remain in existing SQLite."""
    graph = StateGraph(InvestigationState)

    def node_for(role):
        def node(state: InvestigationState) -> dict[str, Any]:
            prior = state.get("reports", {})
            from gameops.investigations.agent_runtime import AgentFailure

            try:
                report = run_role(role, prior)
            except Exception as exc:  # noqa: BLE001 - no provider data in local error state
                code = (
                    exc.code
                    if isinstance(exc, AgentFailure)
                    else "investigation_failed"
                )
                return {"failed": True, "error_code": code}
            return {"reports": {**prior, role: report}, "failed": False}

        return node

    for role in ("evidence", "cause", "solution"):
        graph.add_node(role, node_for(role))
    graph.add_node("synthesis", lambda state: {"combined": finish(state["reports"])})
    graph.add_edge(START, "evidence")

    def route_to(destination):
        return lambda state: END if state.get("failed") else destination

    for role, following in (
        ("evidence", "cause"),
        ("cause", "solution"),
        ("solution", "synthesis"),
    ):
        graph.add_conditional_edges(
            role,
            route_to(following),
            [following, END],
        )
    graph.add_edge("synthesis", END)
    return graph.compile()


def run_graph(graph):
    # Explicitly prevent LangSmith tracing even if the host environment enables it.
    with tracing_context(enabled=False):
        yield from graph.stream({"reports": {}, "failed": False}, stream_mode="updates")
