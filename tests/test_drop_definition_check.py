from gameops.scenarios.drop_definition_check import compare_pickup


def test_only_committed_pickup_with_known_version_is_compared():
    event = {
        "EventType": "ItemPickupCommitted",
        "MonsterDefinitionId": 1,
        "ItemDefinitionId": 20001,
        "DropTableVersion": 1,
    }
    definitions = {(1, 1): {20001}}
    assert compare_pickup(event, definitions)["status"] == "allowed"
    assert (
        compare_pickup(dict(event, ItemDefinitionId=20002), definitions)["status"]
        == "unexpected"
    )
    assert (
        compare_pickup(dict(event, DropTableVersion=2), definitions)["status"]
        == "unknown"
    )
    assert (
        compare_pickup(dict(event, MonsterDefinitionId=None), definitions)["status"]
        == "unknown"
    )
    assert (
        compare_pickup(dict(event, EventType="ItemPickupRejected"), definitions)[
            "status"
        ]
        == "not_applicable"
    )
