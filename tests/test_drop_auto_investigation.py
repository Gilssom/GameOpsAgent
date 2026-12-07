import json
import sqlite3
from types import SimpleNamespace

from gameops.scenarios.drop_auto_investigation import (
    build_request,
    enqueue,
    process_one,
)


class FakeModel:
    def __init__(self, fail=False):
        self.calls = 0
        self.fail = fail

    def _send(self, payload):
        self.calls += 1
        data = json.loads(payload["input"])
        assert {
            "source_type",
            "confirmed_pickup_count",
            "unexpected_definition_count",
        }.issubset(data)
        assert set(data) <= {
            "source_type",
            "confirmed_pickup_count",
            "unexpected_definition_count",
            "previous_role_findings",
        }
        if self.calls > 1:
            assert "previous_role_findings" in data
        if self.fail:
            raise RuntimeError("sensitive provider error")
        return SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "hypotheses": ["드랍 설정 불일치 가능성"],
                    "limitations": ["격리 시험"],
                    "recommended_checks": ["서버 설정 확인"],
                    "handoff": {
                        "hypotheses": ["mapping_or_linkage"],
                        "limitations": ["insufficient_evidence"],
                        "recommended_checks": ["definition_version"],
                    },
                }
            ),
        )


def test_duplicate_and_failure_never_retry():
    conn = sqlite3.connect(":memory:")
    event = {"event_key": "a" * 64}
    enqueue(conn, [event, event])
    model = FakeModel()
    assert process_one(conn, model) == "completed"
    saved = json.loads(
        conn.execute("SELECT report FROM test_drop_investigations").fetchone()[0]
    )
    assert saved["workflow"] == "langgraph_isolated_v2"
    assert len(saved["observed_facts"]) == 1
    assert len(saved["hypotheses"]) == 3
    assert all("드랍 설정 불일치 가능성" in item for item in saved["hypotheses"])
    enqueue(conn, [event])
    assert process_one(conn, model) is None and model.calls == 3
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM test_drop_agent_steps WHERE status='completed'"
        ).fetchone()[0]
        == 3
    )
    enqueue(conn, [{"event_key": "b" * 64}])
    failure = FakeModel(fail=True)
    assert process_one(conn, failure) == "failed"
    assert process_one(conn, failure) is None and failure.calls == 1
    status, error = conn.execute(
        "SELECT status,error_code FROM test_drop_investigations WHERE event_key=?",
        ("b" * 64,),
    ).fetchone()
    assert (status, error) == ("failed", "investigation_failed")
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM test_drop_agent_steps WHERE event_key=? AND status='skipped'",
            ("b" * 64,),
        ).fetchone()[0]
        == 2
    )


def test_request_excludes_identifiers_and_absolute_time():
    request = build_request()
    assert request["store"] is False
    assert json.loads(request["input"]) == {
        "source_type": "isolated_test",
        "confirmed_pickup_count": 1,
        "unexpected_definition_count": 1,
    }


def test_second_role_failure_stops_remaining_roles():
    class SecondFailure(FakeModel):
        def _send(self, payload):
            if self.calls == 1:
                self.calls += 1
                raise RuntimeError("provider unavailable")
            return super()._send(payload)

    conn = sqlite3.connect(":memory:")
    enqueue(conn, [{"event_key": "c" * 64}])
    model = SecondFailure()
    assert process_one(conn, model) == "failed"
    assert model.calls == 2
    states = dict(conn.execute("SELECT role,status FROM test_drop_agent_steps"))
    assert states == {"evidence": "completed", "cause": "failed", "solution": "skipped"}
    assert process_one(conn, model) is None


def test_synthesis_preserves_all_role_outputs_and_separates_facts():
    from gameops.scenarios.drop_auto_investigation import synthesize_reports

    reports = {
        role: {
            field: [f"{role}-{field}"]
            for field in ("hypotheses", "limitations", "recommended_checks")
        }
        for role in ("evidence", "cause", "solution")
    }
    combined = synthesize_reports(reports)
    assert len(combined["observed_facts"]) == 1
    for field in ("hypotheses", "limitations", "recommended_checks"):
        assert len(combined[field]) == 3
        assert all(
            any(f"{role}-{field}" in item for item in combined[field])
            for role in reports
        )
        assert all(item.startswith("[") for item in combined[field])
    assert "evidence" not in combined["observed_facts"][0]


def test_prior_role_handoff_is_bounded_and_graph_uses_it():
    from gameops.scenarios.drop_investigation_graph import approved_handoff

    secret = "PRIVATE123 /private/path actor@example.com"
    previous = {
        "evidence": {
            "hypotheses": ["매핑 문제 " + secret],
            "limitations": ["확인 불가"],
            "recommended_checks": ["버전 확인"],
        }
    }
    safe = approved_handoff(previous)
    assert "mapping_or_linkage" in safe["evidence"]["hypotheses"]
    assert "definition_version" in safe["evidence"]["recommended_checks"]
    assert safe["evidence"]["source"] == "legacy_heuristic"
    assert secret not in json.dumps(safe, ensure_ascii=False)
    request = build_request("cause", previous)
    assert secret not in str(request)
    assert json.loads(request["input"])["previous_role_findings"] == safe


def test_graph_hands_prior_role_categories_to_later_calls():
    class RecordingModel(FakeModel):
        def __init__(self):
            super().__init__()
            self.inputs = []

        def _send(self, payload):
            self.inputs.append(json.loads(payload["input"]))
            return super()._send(payload)

    conn = sqlite3.connect(":memory:")
    enqueue(conn, [{"event_key": "d" * 64}])
    model = RecordingModel()
    assert process_one(conn, model) == "completed"
    assert "previous_role_findings" not in model.inputs[0]
    assert set(model.inputs[1]["previous_role_findings"]) == {"evidence"}
    assert set(model.inputs[2]["previous_role_findings"]) == {"evidence", "cause"}
    assert (
        "mapping_or_linkage"
        in model.inputs[1]["previous_role_findings"]["evidence"]["hypotheses"]
    )


def test_graph_exposes_real_running_stage_to_separate_reader(tmp_path):
    path = tmp_path / "investigations.sqlite3"
    conn = sqlite3.connect(path)
    enqueue(conn, [{"event_key": "e" * 64}])

    class ObservingModel(FakeModel):
        def _send(self, payload):
            with sqlite3.connect(path) as reader:
                states = dict(
                    reader.execute("SELECT role,status FROM test_drop_agent_steps")
                )
            role = ("evidence", "cause", "solution")[self.calls]
            assert states[role] == "running"
            for prior in ("evidence", "cause", "solution")[: self.calls]:
                assert states[prior] == "completed"
            return super()._send(payload)

    assert process_one(conn, ObservingModel()) == "completed"
    conn.close()


def test_model_handoff_preserves_sections_and_blocks_unapproved_text():
    from gameops.scenarios.drop_investigation_graph import (
        approved_handoff,
        valid_handoff,
    )

    handoff = {
        "hypotheses": ["mapping_or_linkage"],
        "limitations": ["insufficient_evidence"],
        "recommended_checks": ["reproduction"],
    }
    assert valid_handoff(handoff)
    assert not valid_handoff({**handoff, "hypotheses": ["private-id-123"]})
    assert not valid_handoff({**handoff, "hypotheses": [{}]})
    report = {
        "hypotheses": ["민감한 문장"],
        "limitations": ["비밀"],
        "recommended_checks": ["경로"],
        "handoff": handoff,
    }
    safe = approved_handoff({"evidence": report})
    assert safe["evidence"]["source"] == "model_selected"
    assert safe["evidence"]["hypotheses"] == ["mapping_or_linkage"]
    assert safe["evidence"]["limitations"] == ["insufficient_evidence"]
    assert safe["evidence"]["recommended_checks"] == ["reproduction"]
    assert "민감한" not in str(safe) and "비밀" not in str(safe)


def test_invalid_handoff_fails_closed_without_running_next_role():
    class InvalidHandoff(FakeModel):
        def _send(self, payload):
            self.calls += 1
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "hypotheses": ["possible"],
                        "limitations": ["unknown"],
                        "recommended_checks": ["check"],
                        "handoff": {
                            "hypotheses": ["private-id-123"],
                            "limitations": [],
                            "recommended_checks": [],
                        },
                    }
                ),
            )

    conn = sqlite3.connect(":memory:")
    enqueue(conn, [{"event_key": "f" * 64}])
    model = InvalidHandoff()
    assert process_one(conn, model) == "failed"
    assert model.calls == 1
    assert dict(conn.execute("SELECT role,status FROM test_drop_agent_steps")) == {
        "evidence": "failed",
        "cause": "skipped",
        "solution": "skipped",
    }
    assert process_one(conn, model) is None


def test_incomplete_response_is_recorded_and_not_retried():
    class Incomplete:
        calls = 0

        def _send(self, payload):
            self.calls += 1
            assert payload["max_output_tokens"] == 1536
            return SimpleNamespace(status="incomplete", output_text="")

    conn = sqlite3.connect(":memory:")
    enqueue(conn, [{"event_key": "1" * 64}])
    model = Incomplete()
    assert process_one(conn, model) == "failed"
    assert (
        conn.execute("SELECT error_code FROM test_drop_investigations").fetchone()[0]
        == "role_response_incomplete"
    )
    assert process_one(conn, model) is None
    assert model.calls == 1


def test_invalid_handoff_records_specific_error():
    class Invalid:
        def _send(self, _payload):
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "hypotheses": ["a"],
                        "limitations": ["b"],
                        "recommended_checks": ["c"],
                        "handoff": {
                            "hypotheses": ["unsafe-value"],
                            "limitations": [],
                            "recommended_checks": [],
                        },
                    }
                ),
            )

    conn = sqlite3.connect(":memory:")
    enqueue(conn, [{"event_key": "2" * 64}])
    assert process_one(conn, Invalid()) == "failed"
    assert (
        conn.execute("SELECT error_code FROM test_drop_investigations").fetchone()[0]
        == "role_handoff_invalid"
    )


def test_handoff_deduplicates_and_limits_approved_values():
    from gameops.scenarios.drop_investigation_graph import normalize_handoff

    result = normalize_handoff(
        {
            "hypotheses": [
                "mapping_or_linkage",
                "mapping_or_linkage",
                "definition_version",
                "test_data",
                "timing",
            ],
            "limitations": [],
            "recommended_checks": ["reproduction", "reproduction"],
        }
    )
    assert result["hypotheses"] == [
        "mapping_or_linkage",
        "definition_version",
        "test_data",
    ]
    assert result["recommended_checks"] == ["reproduction"]
    import pytest

    with pytest.raises(ValueError):
        normalize_handoff(
            {"hypotheses": ["private-123"], "limitations": [], "recommended_checks": []}
        )


def test_graph_accepts_valid_duplicate_handoffs_without_extra_calls():
    class DuplicateModel(FakeModel):
        def _send(self, payload):
            response = super()._send(payload)
            data = json.loads(response.output_text)
            data["handoff"]["hypotheses"] = ["mapping_or_linkage"] * 2 + [
                "definition_version",
                "test_data",
                "timing",
            ]
            response.output_text = json.dumps(data)
            return response

    conn = sqlite3.connect(":memory:")
    enqueue(conn, [{"event_key": "3" * 64}])
    model = DuplicateModel()
    assert process_one(conn, model) == "completed"
    assert model.calls == 3
    handoff = json.loads(
        conn.execute(
            "SELECT report FROM test_drop_agent_steps WHERE role='evidence'"
        ).fetchone()[0]
    )["handoff"]
    assert handoff["hypotheses"] == [
        "mapping_or_linkage",
        "definition_version",
        "test_data",
    ]
