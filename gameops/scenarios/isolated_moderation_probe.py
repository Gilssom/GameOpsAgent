"""Explicitly run only against the dedicated isolated server on 127.0.0.1:7778."""

import asyncio
import json
import os
import secrets
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import pymysql

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "GameServer" / "Tests"))
from isolated_load import Client, blob, fields, integer, one


async def run():
    clients, creds, chars = [], [], []
    conn = pymysql.connect(
        host="127.0.0.1",
        port=3306,
        user="game_server",
        password=os.environ["GAMESERVER_DB_PASSWORD"],
        database="S1LootTest_20261001",
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            assert cur.fetchone()[0].lower() == "s1loottest_20261001"
        for _ in range(2):
            reader, writer = await asyncio.open_connection("127.0.0.1", 7778)
            c = Client(reader, writer)
            clients.append(c)
            name = ("MT" + secrets.token_hex(6)).encode()
            pw = secrets.token_urlsafe(20).encode()
            creds.append((name, pw))
            auth = blob(1, name) + blob(2, pw)
            signup, _ = await c.call(1002, auth, 1003)
            assert one(signup, 1) == 1, "signup"
            login, _ = await c.call(1000, auth, 1001)
            assert one(login, 1) == 1, "login"
            made, _ = await c.call(
                1014,
                blob(1, ("M" + secrets.token_hex(4)).encode()) + integer(2, 1),
                1015,
            )
            assert one(made, 1) == 1, "character"
            chars.append(one(fields(one(made, 2, b"")), 1))
        # Simulated local evidence and a completed report; no paid AI call.
        import gameops.scenarios.isolated_moderation as moderation
        from gameops.scenarios.isolated_outbox_store import _digest

        event_id = secrets.token_hex(16).upper()
        key = secrets.token_bytes(32)
        event_key = _digest(key, "event", event_id)
        actor_key = _digest(key, "actor", chars[0])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Logs").mkdir()
            (root / "local_test_key.bin").write_bytes(key)
            (root / "Logs" / "CombatItemOutbox.jsonl").write_text(
                json.dumps(
                    {
                        "EventId": event_id,
                        "CharacterId": chars[0],
                        "EventType": "ItemPickupCommitted",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with closing(sqlite3.connect(root / "isolated_pickups.sqlite3")) as local:
                local.execute(
                    "CREATE TABLE test_pickups (event_key TEXT, actor_key TEXT)"
                )
                local.execute(
                    "CREATE TABLE test_drop_investigations (event_key TEXT, status TEXT)"
                )
                local.execute(
                    "INSERT INTO test_pickups VALUES (?,?)", (event_key, actor_key)
                )
                local.execute(
                    "INSERT INTO test_drop_investigations VALUES (?,?)",
                    (event_key, "completed"),
                )
                local.commit()
            moderation.TEST_DIR = root
            os.environ["S1_TEST_MODERATION_AGENT"] = "1"
            moderation.request_suspension(event_key, actor_key)
            moderation.request_suspension(event_key, actor_key)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT account_id FROM CharacterData WHERE character_id=%s",
                (chars[0],),
            )
            account = cur.fetchone()[0]
            cur.execute(
                "SELECT request_id FROM TestModerationAction WHERE event_key=%s",
                (event_key,),
            )
            rows = cur.fetchall()
            assert len(rows) == 1, "duplicate_action"
            req = rows[0][0]
        conn.commit()
        conn.autocommit(True)
        for _ in range(40):
            await asyncio.sleep(0.25)
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status FROM TestModerationAction WHERE request_id=%s",
                    (req,),
                )
                status = cur.fetchone()[0]
            if status == "applied":
                break
        assert status == "applied", "not_applied"
        await asyncio.sleep(0.5)
        assert clients[0].task.done(), "target_not_disconnected"
        assert not clients[1].task.done(), "control_disconnected"
        reader, writer = await asyncio.open_connection("127.0.0.1", 7778)
        retry = Client(reader, writer)
        clients.append(retry)
        denied, _ = await retry.call(
            1000, blob(1, creds[0][0]) + blob(2, creds[0][1]), 1001
        )
        assert one(denied, 1) != 1, "retry_not_rejected"
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE TestAccountSuspension SET expires_utc=DATE_SUB(UTC_TIMESTAMP(6), INTERVAL 1 SECOND) WHERE account_id=%s",
                (account,),
            )
        reader, writer = await asyncio.open_connection("127.0.0.1", 7778)
        after = Client(reader, writer)
        clients.append(after)
        accepted, _ = await after.call(
            1000, blob(1, creds[0][0]) + blob(2, creds[0][1]), 1001
        )
        assert one(accepted, 1) == 1, "expired_retry_denied"
        stale = secrets.token_bytes(16)
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO TestModerationAction(request_id,event_key,actor_key,character_id,account_id,duration_seconds,reason,status,requested_utc) VALUES (%s,%s,%s,%s,%s,300,%s,'pending',DATE_SUB(UTC_TIMESTAMP(6),INTERVAL 120 SECOND))",
                (
                    stale,
                    secrets.token_hex(32),
                    secrets.token_hex(32),
                    chars[0],
                    account,
                    "test stale",
                ),
            )
        for _ in range(40):
            await asyncio.sleep(0.25)
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status FROM TestModerationAction WHERE request_id=%s",
                    (stale,),
                )
                status = cur.fetchone()[0]
            if status == "expired":
                break
        assert status == "expired" and not after.task.done(), "stale_action_applied"
        print(
            "PASS applied, target disconnected, control unaffected, relogin blocked then allowed after expiry; stale request expired"
        )
    finally:
        for c in clients:
            await c.close()
        conn.close()


if __name__ == "__main__":
    if os.environ.get("S1_ISOLATED_MODERATION_PROBE") != "1":
        raise SystemExit("Explicit isolated test opt-in required")
    asyncio.run(run())
