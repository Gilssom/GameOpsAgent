"""Synthetic-only ETL prototype; never connects to or reads GameDB."""

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert

from gameops.storage.schema import analytics_demo_events as events

DATASET = "synthetic_quest_potion_v1"
KINDS = {
    "quest_accepted",
    "quest_rewarded",
    "potion_consumed",
    "potion_applied",
    "potion_rejected",
    "potion_refunded",
}
COHORT_START = datetime(2026, 1, 1)
COHORT_END = datetime(2026, 1, 2)
AS_OF = datetime(2026, 1, 4)


def demo_records():
    def row(event_id, kind, unit_id, definition_id, hour):
        return {
            "event_id": event_id,
            "kind": kind,
            "unit_id": unit_id,
            "definition_id": definition_id,
            "occurred_utc": COHORT_START + timedelta(hours=hour),
        }

    records = [
        row("qa1", "quest_accepted", "quest-a", 101, 1),
        row("qa2", "quest_accepted", "quest-b", 101, 2),
        row("qa3", "quest_accepted", "quest-c", 101, 3),
        row("qr1", "quest_rewarded", "quest-a", 101, 4),
        row("qr2", "quest_rewarded", "quest-b", 101, 30),
        row("pc1", "potion_consumed", "use-a", 20001, 5),
        row("pa1", "potion_applied", "use-a", 20001, 6),
        row("pj1", "potion_rejected", "use-b", 20001, 7),
        row("pc2", "potion_consumed", "use-c", 20001, 8),
        row("pf1", "potion_refunded", "use-c", 20001, 9),
        row("pc3", "potion_consumed", "use-d", 20001, 10),
    ]
    return records + [dict(records[0]), dict(records[5])]


def ingest_synthetic(engine, records=None):
    # This is intentionally not a general importer for real player/event data.
    records = demo_records() if records is None else records
    inserted = duplicates = 0
    with engine.begin() as conn:
        for row in records:
            if (
                set(row)
                != {"event_id", "kind", "unit_id", "definition_id", "occurred_utc"}
                or row["kind"] not in KINDS
                or not isinstance(row["occurred_utc"], datetime)
                or row["occurred_utc"].tzinfo is not None
                or type(row["definition_id"]) is not int
                or row["definition_id"] <= 0
                or any(
                    not isinstance(row[k], str)
                    or not row[k].isascii()
                    or not 1 <= len(row[k]) <= 64
                    for k in ("event_id", "unit_id")
                )
            ):
                raise ValueError("invalid synthetic record")
            result = conn.execute(
                mysql_insert(events)
                .values(dataset=DATASET, **row)
                .prefix_with("IGNORE")
            )
            if result.rowcount:
                inserted += 1
            else:
                current = (
                    conn.execute(
                        select(events).where(
                            events.c.dataset == DATASET,
                            events.c.event_id == row["event_id"],
                        )
                    )
                    .mappings()
                    .one()
                )
                if any(current[key] != value for key, value in row.items()):
                    raise ValueError("duplicate event ID conflicts")
                duplicates += 1
    return {
        "dataset": DATASET,
        "source": "synthetic",
        "input_rows": len(records),
        "inserted": inserted,
        "duplicate_rows": duplicates,
    }


def report_synthetic(engine):
    with engine.connect() as conn:
        # SQL aggregation separates each logical operation from multiple stage events.
        rows = (
            conn.execute(
                select(
                    events.c.unit_id,
                    events.c.definition_id,
                    events.c.kind,
                    func.min(events.c.occurred_utc).label("first_utc"),
                    func.count().label("event_count"),
                )
                .where(events.c.dataset == DATASET, events.c.occurred_utc <= AS_OF)
                .group_by(events.c.unit_id, events.c.definition_id, events.c.kind)
            )
            .mappings()
            .all()
        )
    groups = {}
    for row in rows:
        key = (row["unit_id"], row["definition_id"])
        group = groups.setdefault(key, {})
        if row["event_count"] != 1:
            raise ValueError("duplicate logical stage")
        group[row["kind"]] = row["first_utc"]
    quest = {
        "accepted_mature": 0,
        "rewarded_within_24h": 0,
        "not_rewarded_within_24h": 0,
        "immature": 0,
        "orphan_rewards": 0,
    }
    potion = {"applied": 0, "rejected": 0, "refunded": 0, "pending": 0, "orphan": 0}
    for group in groups.values():
        accept, reward = group.get("quest_accepted"), group.get("quest_rewarded")
        if reward and not accept:
            quest["orphan_rewards"] += 1
        if accept and COHORT_START <= accept < COHORT_END:
            if accept + timedelta(hours=24) > AS_OF:
                quest["immature"] += 1
            else:
                quest["accepted_mature"] += 1
                key = (
                    "rewarded_within_24h"
                    if reward and accept <= reward < accept + timedelta(hours=24)
                    else "not_rewarded_within_24h"
                )
                quest[key] += 1
        consumed = group.get("potion_consumed")
        finals = [
            k
            for k in ("potion_applied", "potion_rejected", "potion_refunded")
            if k in group
        ]
        if len(finals) > 1:
            raise ValueError("conflicting potion final states")
        if finals:
            terminal = finals[0]
            if (terminal == "potion_rejected" and consumed) or (
                terminal != "potion_rejected"
                and (not consumed or group[terminal] < consumed)
            ):
                potion["orphan"] += 1
            elif COHORT_START <= group[terminal] < COHORT_END:
                potion[terminal.removeprefix("potion_")] += 1
        elif consumed and COHORT_START <= consumed < COHORT_END:
            potion["pending"] += 1
    final_total = potion["applied"] + potion["rejected"] + potion["refunded"]
    return {
        "dataset": DATASET,
        "source": "synthetic",
        "has_data": bool(rows),
        "quest_data_available": any(
            row["kind"] in ("quest_accepted", "quest_rewarded") for row in rows
        ),
        "cohort_start_utc": COHORT_START.isoformat() + "Z",
        "cohort_end_exclusive_utc": COHORT_END.isoformat() + "Z",
        "as_of_utc": AS_OF.isoformat() + "Z",
        "quest": {
            **quest,
            "reward_rate": quest["rewarded_within_24h"] / quest["accepted_mature"]
            if quest["accepted_mature"]
            else None,
        },
        "potion": {
            **potion,
            "final_total": final_total,
            "applied_rate": potion["applied"] / final_total if final_total else None,
        },
        "note": "합성 자료만 사용하며 실제 이용자 또는 운영 성과가 아닙니다.",
    }
