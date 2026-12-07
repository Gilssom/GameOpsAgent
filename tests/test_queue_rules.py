import pytest

from gameops.rules.queue_rules import QueuePolicy, candidates, interval


def point(i, fast, slow, *, run=1, line=None, time=None, missing=False):
    data = {} if missing else {"job_wait_us_buckets": [fast, 0, 0, 0, 0, 0, 0, slow]}
    return {
        "id": i,
        "run_id": run,
        "line_number": i if line is None else line,
        "utc_ms": i * 5000 if time is None else time,
        "metrics": data,
    }


def test_two_windows_required_and_repeated_breach_coalesced():
    points = [
        point(1, 0, 0),
        point(2, 90, 10),
        point(3, 180, 20),
        point(4, 270, 30),
        point(5, 370, 30),
        point(6, 460, 40),
        point(7, 550, 50),
    ]
    stats = {}
    result = list(candidates(points, QueuePolicy(), stats))
    assert [
        (x["first_sample_id"], x["previous_sample_id"], x["current_sample_id"])
        for x in result
    ] == [(1, 2, 3), (5, 6, 7)]
    assert result[0]["first"]["slow"] == 10 and result[0]["second"]["total"] == 100
    assert stats["consecutive_pairs"] == 5


def test_missing_reset_gap_and_small_sample_are_unknown():
    policy = QueuePolicy()
    previous = point(1, 100, 10)
    assert interval(previous, point(2, 90, 20), policy) is None
    assert interval(previous, point(2, 190, 20, line=3), policy) is None
    assert interval(previous, point(2, 190, 20, time=30001), policy) is None
    assert interval(previous, point(2, 110, 11), policy) is None
    assert interval(previous, point(2, 190, 20, missing=True), policy) is None
    assert (
        list(
            candidates(
                [previous, point(2, 190, 20, missing=True), point(3, 280, 30)], policy
            )
        )
        == []
    )


def test_separate_runs_never_form_a_pair():
    rows = [point(1, 0, 0), point(2, 90, 10), point(3, 180, 20, run=2)]
    assert list(candidates(rows, QueuePolicy())) == []


def test_policy_validation_and_identity():
    with pytest.raises(ValueError):
        QueuePolicy(slow_percent=0)
    assert QueuePolicy().rule == QueuePolicy().rule
    assert QueuePolicy().rule != QueuePolicy(slow_percent=11).rule
