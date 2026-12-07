from gameops.web.dashboard_ui import latest_run_points, packet_rate, source_label


def point(run, ms, counter):
    return {"run_id": run, "utc_ms": ms, "metrics": {"recv_packets_total": counter}}


def test_packet_rate_does_not_bridge_runs_resets_or_gaps():
    assert packet_rate([point(1, 1000, 10), point(1, 6000, 20)]) == 2
    assert packet_rate([point(1, 1000, 10), point(2, 6000, 20)]) is None
    assert packet_rate([point(1, 1000, 20), point(1, 6000, 10)]) is None
    assert packet_rate([point(1, 1000, 10), point(1, 17000, 20)]) is None
    assert len(latest_run_points([point(1, 1000, 10), point(2, 6000, 20)])) == 1


def test_alert_source_label_distinguishes_test_data():
    assert source_label({"source_kind": "live", "synthetic": True}) == "합성"
    assert source_label({"source_kind": "live", "isolated_test": True}) == "격리 시험"
    assert source_label({"source_kind": "replay"}) == "과거 재생"


def test_investigation_sections_separate_facts_and_escape_content():
    from gameops.web.dashboard_ui import _investigation_sections

    report = {"observed_facts": ["확정 1건"], "hypotheses": ["<script>가능성</script>"]}
    rendered = _investigation_sections(report, summary=True)
    assert "확인된 사실" in rendered and "원인 후보" in rendered
    assert "<script>" not in rendered and "&lt;script&gt;" in rendered
    assert "분석 의견" in _investigation_sections({"hypotheses": ["의견"]})
    assert "확인된 사실" not in _investigation_sections(
        {"hypotheses": ["기존 기록"]}, summary=True
    )
