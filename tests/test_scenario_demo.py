import pytest

from gameops.scenarios.scenario_demo import analyze, fixtures


def test_three_synthetic_scenarios_and_replay_deduplication():
    report = analyze(fixtures())
    assert report["source"] == "synthetic_only"
    assert report["duplicates_ignored"] == 1
    assert {alert["rule"] for alert in report["alerts"]} == {
        "reconnect_frequency",
        "duplicate_reward",
        "pickup_frequency",
    }
    assert all(alert["actor"] != "demo-normal" for alert in report["alerts"])


def test_request_retry_is_not_a_second_grant_and_window_expires():
    rows = [
        {
            "event_id": "synthetic-1",
            "kind": "quest_reward_committed",
            "actor": "demo-a",
            "second": 0,
            "quest_instance": "q",
            "grant_id": "g",
        },
        {
            "event_id": "synthetic-2",
            "kind": "quest_reward_committed",
            "actor": "demo-a",
            "second": 1,
            "quest_instance": "q",
            "grant_id": "g",
        },
        *[
            {
                "event_id": f"synthetic-s{i}",
                "kind": "session_authenticated",
                "actor": "demo-a",
                "second": i * 61,
            }
            for i in range(4)
        ],
    ]
    assert analyze(rows)["alerts"] == []


def test_conflicting_duplicate_and_real_actor_are_rejected():
    row = fixtures()[0]
    with pytest.raises(ValueError, match="conflicting"):
        analyze([row, dict(row, second=3)])
    with pytest.raises(ValueError, match="synthetic actors"):
        analyze([dict(row, actor="actual-user")])


def test_pickup_id_deduplication_and_100_boundary():
    rows = [
        {
            "event_id": f"synthetic-{i}",
            "kind": "pickup_committed",
            "actor": "demo-a",
            "second": i / 2,
            "pickup_id": f"p{i}",
            "quantity": 1,
        }
        for i in range(100)
    ]
    assert not analyze(rows[:99])["alerts"]
    assert analyze(rows)["alerts"][0]["count"] == 100
    assert not analyze(rows[:99] + [dict(rows[0], event_id="synthetic-duplicate")])[
        "alerts"
    ]
