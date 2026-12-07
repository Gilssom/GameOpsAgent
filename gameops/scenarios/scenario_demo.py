"""Three portfolio scenarios using built-in synthetic events only.

This standalone demonstration never reads GameDB, live logs, or player data.
"""

import json
import math
from collections import defaultdict, deque
from pathlib import Path


def fixtures():
    rows = []

    def add(kind, actor, second, **fields):
        rows.append(
            {
                "event_id": f"synthetic-{len(rows) + 1}",
                "kind": kind,
                "actor": actor,
                "second": second,
                **fields,
            }
        )

    for second in (0, 15, 30, 45):
        add("session_authenticated", "demo-reconnect", second)
    add("session_authenticated", "demo-normal", 0)
    add("session_authenticated", "demo-normal", 120)
    add(
        "quest_reward_committed",
        "demo-reward",
        10,
        quest_instance="demo-quest",
        grant_id="grant-1",
    )
    add(
        "quest_reward_committed",
        "demo-reward",
        11,
        quest_instance="demo-quest",
        grant_id="grant-2",
    )
    add(
        "quest_reward_rejected",
        "demo-normal",
        12,
        quest_instance="normal-quest",
        grant_id="rejected-1",
    )
    for second in range(101):
        add(
            "pickup_committed",
            "demo-pickup",
            second / 2,
            pickup_id=f"pickup-{second}",
            quantity=1,
        )
    add("pickup_rejected", "demo-normal", 20, pickup_id="rejected-2", quantity=1)
    return rows + [dict(rows[0])]


def analyze(rows):
    """Evaluate closed 60-second synthetic windows; IDs are never player IDs."""
    unique = {}
    for row in rows:
        if row.get("kind") not in {
            "session_authenticated",
            "quest_reward_committed",
            "quest_reward_rejected",
            "pickup_committed",
            "pickup_rejected",
        }:
            raise ValueError("unsupported event kind")
        if not isinstance(row.get("actor"), str) or not row["actor"].startswith(
            "demo-"
        ):
            raise ValueError("synthetic actors only")
        event_id = row.get("event_id")
        if not isinstance(event_id, str) or not event_id.startswith("synthetic-"):
            raise ValueError("synthetic event IDs only")
        if (
            not isinstance(row.get("second"), (int, float))
            or isinstance(row["second"], bool)
            or not math.isfinite(row["second"])
            or row["second"] < 0
        ):
            raise ValueError("invalid relative time")
        if event_id in unique and unique[event_id] != row:
            raise ValueError("conflicting duplicate event ID")
        unique[event_id] = row

    windows = defaultdict(deque)
    grants = defaultdict(set)
    pickups = defaultdict(set)
    alerts = []
    flagged = set()
    for row in sorted(unique.values(), key=lambda r: (r["second"], r["event_id"])):
        kind, actor, now = row["kind"], row["actor"], row["second"]
        if kind == "quest_reward_committed":
            quest, grant = row.get("quest_instance"), row.get("grant_id")
            if not quest or not grant:
                raise ValueError("reward identifiers required")
            key = (actor, quest)
            grants[key].add(grant)
            flag = ("duplicate_reward", *key)
            if len(grants[key]) > 1 and flag not in flagged:
                alerts.append(
                    {
                        "rule": flag[0],
                        "actor": actor,
                        "count": len(grants[key]),
                        "evidence": "서로 다른 지급 ID",
                    }
                )
                flagged.add(flag)
        elif kind in ("session_authenticated", "pickup_committed"):
            if kind == "pickup_committed":
                pickup = row.get("pickup_id")
                if (
                    not pickup
                    or type(row.get("quantity")) is not int
                    or row["quantity"] < 1
                ):
                    raise ValueError("pickup ID and positive quantity required")
                if pickup in pickups[actor]:
                    continue
                pickups[actor].add(pickup)
            key = (actor, kind)
            window = windows[key]
            while window and now - window[0] > 60:
                window.popleft()
            window.append(now)
            threshold = 4 if kind == "session_authenticated" else 100
            flag = (actor, kind)
            if len(window) >= threshold and flag not in flagged:
                alerts.append(
                    {
                        "rule": "reconnect_frequency"
                        if kind == "session_authenticated"
                        else "pickup_frequency",
                        "actor": actor,
                        "count": len(window),
                        "window_seconds": 60,
                    }
                )
                flagged.add(flag)
    return {
        "source": "synthetic_only",
        "input_events": len(rows),
        "unique_events": len(unique),
        "duplicates_ignored": len(rows) - len(unique),
        "alerts": alerts,
        "note": "합성 시험·임시 기준. 실제 이용자 탐지나 중복 지급을 증명하지 않습니다.",
    }


def main():
    rows = fixtures()
    result = analyze(rows)
    output = Path(__file__).resolve().parents[2] / "outputs" / "scenario_demo"
    output.mkdir(parents=True, exist_ok=True)
    (output / "synthetic_events.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    (output / "synthetic_report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
