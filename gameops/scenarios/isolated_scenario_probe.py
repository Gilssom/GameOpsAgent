"""Bounded probe of a separately verified test server on localhost:7778 only.

Stores only generated test aliases and server response outcomes, never credentials,
packet payloads, account/character IDs, or production records.
"""

import asyncio
import hashlib
import json
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT.parent / "GameServer" / "Tests"))
from isolated_load import Client, blob, fields, integer, one

HOST, PORT = "127.0.0.1", 7778
OUT = ROOT / "data" / "scenario_isolated_20261116" / "probe_results.json"


async def run():
    actor = "test-" + secrets.token_hex(4)
    account = ("EV" + secrets.token_hex(6)).encode("ascii")
    password = secrets.token_urlsafe(18).encode("ascii")
    name = ("E" + secrets.token_hex(4)).encode("ascii")
    auth = blob(1, account) + blob(2, password)
    events = []
    client = None

    def record(kind, outcome, **evidence):
        events.append(
            {
                "kind": kind,
                "actor": actor,
                "outcome": outcome,
                "observed_utc": datetime.now(UTC).isoformat(),
                **evidence,
            }
        )

    async def connect():
        reader, writer = await asyncio.open_connection(HOST, PORT)
        return Client(reader, writer)

    try:
        client = await connect()
        signup, _ = await client.call(1002, auth, 1003)
        if one(signup, 1) != 1:
            raise RuntimeError("isolated_signup_failed")
        for attempt in range(4):
            if attempt:
                await client.close()
                await asyncio.sleep(0.6)
                client = await connect()
            login, _ = await client.call(1000, auth, 1001)
            if one(login, 1) != 1:
                record("authentication", "rejected")
                raise RuntimeError("isolated_login_failed")
            record("authentication", "accepted")
        created, _ = await client.call(1014, blob(1, name) + integer(2, 1), 1015)
        if one(created, 1) != 1:
            raise RuntimeError("isolated_character_creation_failed")
        char_id = one(fields(one(created, 2, b"")), 1)
        entry, _ = await client.call(
            1004,
            integer(1, char_id) + integer(2, 1) + integer(3, 1) + integer(11, 1),
            1005,
        )
        if not (one(entry, 1) == 1 and one(entry, 4) == 1 and one(entry, 5) == 1):
            raise RuntimeError("isolated_entry_failed")
        player = fields(one(entry, 2, b""))
        position = fields(one(player, 3, b""))
        client.object_id = one(player, 1)
        client.position = tuple(one(position, field, 0.0) for field in (2, 3, 4))
        await client.transfer_to_field()
        await client.move_to((850.0, -280.0, 96.0), 4.0)
        for _ in range(12):
            if not client.queues[1024].empty():
                break
            await client.attack()
            await asyncio.sleep(1.5)
        event = await asyncio.wait_for(client.queues[1024].get(), 3)
        drop = fields(one(event, 1, b""))
        drop_id = one(drop, 1, b"")
        if len(drop_id) != 16 or one(drop, 2) != char_id:
            raise RuntimeError("isolated_drop_not_owned")
        await client.move_to(
            (one(drop, 5, 0.0), one(drop, 6, 0.0), one(drop, 7, 0.0) + 96.0), 1.0
        )
        result, _ = await client.call(
            1026,
            blob(1, drop_id) + blob(2, secrets.token_bytes(16)) + integer(3, 1),
            1027,
        )
        accepted = one(result, 3) == 1
        record(
            "pickup",
            "accepted" if accepted else "rejected",
            drop_digest=hashlib.sha256(drop_id).hexdigest(),
        )
        if not accepted:
            raise RuntimeError("isolated_pickup_rejected")
        removed = await asyncio.wait_for(client.queues[1025].get(), 3)
        if one(removed, 1, b"") != drop_id:
            raise RuntimeError("isolated_drop_removal_mismatch")
        status = "complete"
    except (OSError, TimeoutError, RuntimeError, ValueError) as error:
        status = type(error).__name__
    finally:
        if client:
            await client.close()
    report = {
        "source": "isolated_test_client_observation",
        "status": status,
        "target": "127.0.0.1:7778",
        "events": events,
        "note": "격리 시험 클라이언트가 확인한 응답만 기록; 전체 서버 이벤트 수집이 아닙니다.",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(OUT)
    print(
        json.dumps(
            {
                "source": report["source"],
                "status": status,
                "authentication_accepted": sum(
                    e["kind"] == "authentication" and e["outcome"] == "accepted"
                    for e in events
                ),
                "pickup_accepted": sum(
                    e["kind"] == "pickup" and e["outcome"] == "accepted" for e in events
                ),
            },
            ensure_ascii=True,
        )
    )
    return status == "complete"


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(run()) else 1)
