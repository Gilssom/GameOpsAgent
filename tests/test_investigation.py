from gameops.investigations.investigation import default_request_key, mock_report


def test_mock_report_distinguishes_fact_hypothesis_and_missing_data():
    evidence = {
        "source_kind": "replay",
        "before": 3,
        "after": 9,
        "delta": 6,
        "previous_sample_id": 11,
        "current_sample_id": 12,
        "samples": [{"metrics": {"db_capacity": 4}}, {"metrics": {}}],
        "sample_count": 2,
        "field_coverage": {"db_capacity": 1},
        "truncated": False,
    }
    report = mock_report(evidence)
    assert report["observed_facts"]["model_called"] is False
    assert report["observed_facts"]["facts"][0]["increase"] == 6
    assert report["evidence_refs"]["previous_sample_id"] == 11
    assert any("과거 기록" in x for x in report["limitations"])
    assert any("일부 표본" in x for x in report["limitations"])
    assert "확정할 수 없습니다" in report["hypotheses"][0]


def test_default_request_key_is_stable_and_alert_specific():
    assert default_request_key(4) == default_request_key(4)
    assert default_request_key(4) != default_request_key(5)
