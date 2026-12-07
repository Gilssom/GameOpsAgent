import json

import pytest

from gameops.scenarios.isolated_moderation import resolve_character
from gameops.scenarios.isolated_outbox_store import _digest


def test_resolution_requires_exact_event_and_actor():
    key = b"x" * 32
    event = {
        "EventId": "AB" * 16,
        "CharacterId": 14,
        "EventType": "ItemPickupCommitted",
    }
    data = (json.dumps(event) + "\n").encode()
    event_key = _digest(key, "event", event["EventId"])
    actor = _digest(key, "actor", 14)
    assert resolve_character(data, key, event_key, actor) == 14
    with pytest.raises(ValueError):
        resolve_character(data, key, event_key, _digest(key, "actor", 15))
    with pytest.raises(ValueError):
        resolve_character(data[:-1], key, event_key, actor)
    with pytest.raises(ValueError):
        resolve_character(data, key, "x", actor)
