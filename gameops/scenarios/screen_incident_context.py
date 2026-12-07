"""Read-only local correlation of an isolated pickup and its test definition."""

import sqlite3
from contextlib import closing

from gameops.scenarios import screen_evidence
from gameops.scenarios.drop_definition_check import ISOLATED_DUSK_V1, compare_pickup

# Display name verified against S1 DefaultGame.ini; not an authoritative item DB.
TEST_ITEM_NAMES = {20003: "최상급 회복 포션"}


def incident_context(event_key):
    if not screen_evidence._known_incident(event_key):
        return {"status": "unknown"}
    db_path = screen_evidence.TEST_DIR / "isolated_pickups.sqlite3"
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
        try:
            row = db.execute(
                "SELECT p.occurred_utc,d.monster_id,d.item_id,d.drop_version "
                "FROM test_pickups p LEFT JOIN test_pickup_definitions d ON d.event_key=p.event_key "
                "WHERE p.event_key=?",
                (event_key,),
            ).fetchone()
        except sqlite3.Error:
            return {"status": "unknown"}
    if not row:
        return {"status": "unknown"}
    occurred, monster, item, version = row
    comparison = compare_pickup(
        {
            "EventType": "ItemPickupCommitted",
            "MonsterDefinitionId": monster,
            "ItemDefinitionId": item,
            "DropTableVersion": version,
        },
        ISOLATED_DUSK_V1,
    )
    if comparison["status"] != "unexpected":
        return {"status": comparison["status"]}
    return {
        **comparison,
        "occurred_utc": occurred,
        "item_name": TEST_ITEM_NAMES.get(item),
    }
