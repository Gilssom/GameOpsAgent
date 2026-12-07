"""Compare a committed loot pickup with its versioned monster drop definition.

Callers supply a verified definition snapshot. Missing or malformed evidence is
unknown, not an accusation or a successful check.
"""

# Temporary isolated-test baseline, not a production drop-table service.
ISOLATED_DUSK_V1 = {(1, 1): frozenset({20001})}


def compare_pickup(event, definitions):
    if event.get("EventType") != "ItemPickupCommitted":
        return {"status": "not_applicable", "reason": "not_committed_pickup"}
    fields = ("MonsterDefinitionId", "ItemDefinitionId", "DropTableVersion")
    values = [event.get(field) for field in fields]
    if any(type(value) is not int or value <= 0 for value in values):
        return {"status": "unknown", "reason": "missing_event_definition"}
    monster_id, item_id, version = values
    allowed = definitions.get((monster_id, version))
    if not isinstance(allowed, (set, frozenset)) or any(
        type(item) is not int or item <= 0 for item in allowed
    ):
        return {"status": "unknown", "reason": "definition_unavailable"}
    return {
        "status": "allowed" if item_id in allowed else "unexpected",
        "monster_id": monster_id,
        "item_id": item_id,
        "drop_table_version": version,
    }
