from gameops.scenarios.casebook import build_cases


def test_cases_show_evidence_and_detection_boundaries():
    cases = {case["rule"]: case for case in build_cases()}
    assert set(cases) == {"reconnect_frequency", "duplicate_reward", "pickup_frequency"}
    assert all(case["source"] == "합성 시험" for case in cases.values())
    assert (
        cases["reconnect_frequency"]["count"],
        cases["reconnect_frequency"]["end_seconds"],
    ) == (4, 45)
    assert cases["duplicate_reward"]["grant_ids"] == ["grant-1", "grant-2"]
    assert (
        cases["pickup_frequency"]["count"],
        cases["pickup_frequency"]["end_seconds"],
    ) == (100, 49.5)
    assert all(len(set(case["event_ids"])) == case["count"] for case in cases.values())
