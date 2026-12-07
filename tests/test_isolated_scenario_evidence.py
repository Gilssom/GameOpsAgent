import hashlib

import pytest

from gameops.scenarios.isolated_scenario_evidence import summarize


def test_matches_only_committed_drop_and_deduplicates_event():
    drop = bytes(range(16))
    report = {
        "source": "isolated_test_client_observation",
        "status": "complete",
        "events": [
            {
                "kind": "authentication",
                "outcome": "accepted",
                "observed_utc": "2026-01-01T00:00:00Z",
            },
            {
                "kind": "pickup",
                "outcome": "accepted",
                "drop_digest": hashlib.sha256(drop).hexdigest(),
                "observed_utc": "2026-01-01T00:00:01Z",
            },
        ],
    }
    row = {
        "EventId": "test-id",
        "EventType": "ItemPickupCommitted",
        "DropId": drop.hex(),
    }
    result = summarize(report, [row, row, dict(row, EventType="ItemPickupRejected")])
    assert result["auth_count"] == 1
    assert result["pickup_responses"] == result["pickup_outbox_matches"] == 1
    assert "drop_digest" not in str(result)
    assert (
        summarize(report, [dict(row, DropId=bytes(16).hex())])["pickup_outbox_matches"]
        == 0
    )


def test_unexpected_source_is_rejected():
    with pytest.raises(ValueError, match="unexpected source"):
        summarize({"source": "live", "events": []}, [])
