"""Explicit, isolated-only preparation of administrator moderation requests."""

import json
import os
import re
import secrets
import sqlite3
from contextlib import closing

import pymysql

from gameops.scenarios.isolated_outbox_store import MAX_BYTES, TEST_DIR, _digest

HEX64 = re.compile(r"^[0-9a-f]{64}$")


def resolve_character(data, key, event_key, actor_key):
    """Recover only the uniquely matching test character in memory; do not log it."""
    if (
        len(key) < 32
        or not HEX64.fullmatch(event_key)
        or not HEX64.fullmatch(actor_key)
    ):
        raise ValueError("invalid evidence")
    if len(data) > MAX_BYTES or (data and not data.endswith(b"\n")):
        raise ValueError("incomplete test evidence")
    match = set()
    for line in data.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if (
            not isinstance(event, dict)
            or event.get("EventType") != "ItemPickupCommitted"
        ):
            continue
        source_id = event.get("EventId")
        character = event.get("CharacterId")
        if (
            not isinstance(source_id, str)
            or type(character) is not int
            or character <= 0
        ):
            continue
        try:
            valid_id = len(bytes.fromhex(source_id)) == 16
        except ValueError:
            valid_id = False
        if valid_id and _digest(key, "event", source_id.upper()) == event_key:
            if _digest(key, "actor", character) != actor_key:
                raise ValueError("evidence identity conflict")
            match.add(character)
    if len(match) != 1:
        raise ValueError("test character unavailable or ambiguous")
    return match.pop()


def request_suspension(event_key, actor_key):
    """Queue a five-minute action after a completed report and explicit confirmation."""
    if os.environ.get("S1_TEST_MODERATION_AGENT") != "1":
        raise RuntimeError("test moderation is not enabled")
    if not HEX64.fullmatch(event_key) or not HEX64.fullmatch(actor_key):
        raise ValueError("invalid evidence")
    database = TEST_DIR / "isolated_pickups.sqlite3"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as local:
        row = local.execute(
            "SELECT 1 FROM test_pickups p JOIN test_drop_investigations i ON i.event_key=p.event_key "
            "WHERE p.event_key=? AND p.actor_key=? AND i.status='completed'",
            (event_key, actor_key),
        ).fetchone()
    if row is None:
        raise ValueError("completed investigation required")
    key = (TEST_DIR / "local_test_key.bin").read_bytes()
    source = TEST_DIR / "Logs" / "CombatItemOutbox.jsonl"
    if source.stat().st_size > MAX_BYTES:
        raise ValueError("test evidence too large")
    character = resolve_character(
        source.read_bytes(),
        key,
        event_key,
        actor_key,
    )
    password = os.environ.get("GAMESERVER_DB_PASSWORD")
    if not password:
        raise RuntimeError("test database credential unavailable")
    with pymysql.connect(
        host="127.0.0.1",
        port=3306,
        user="game_server",
        password=password,
        database="S1LootTest_20261001",
        connect_timeout=5,
        read_timeout=5,
        write_timeout=5,
    ) as db:
        with db.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            if str(cur.fetchone()[0]).lower() != "s1loottest_20261001":
                raise RuntimeError("invalid database")
            cur.execute(
                "SELECT account_id FROM CharacterData WHERE character_id=%s",
                (character,),
            )
            accounts = cur.fetchall()
            if len(accounts) != 1 or accounts[0][0] <= 0:
                raise ValueError("test account unavailable")
            request_id = secrets.token_bytes(16)
            cur.execute(
                "INSERT INTO TestModerationAction "
                "(request_id,event_key,actor_key,character_id,account_id,duration_seconds,reason,status,requested_utc) "
                "VALUES (%s,%s,%s,%s,%s,300,%s,'pending',UTC_TIMESTAMP(6)) "
                "ON DUPLICATE KEY UPDATE event_key=event_key",
                (
                    request_id,
                    event_key,
                    actor_key,
                    character,
                    accounts[0][0],
                    "isolated unexpected drop review",
                ),
            )
        db.commit()
    return "요청 기록됨 · 서버 적용 결과 확인 필요"


def read_action(event_key):
    """Return a safe status without exposing test account identity."""
    if os.environ.get("S1_TEST_MODERATION_AGENT") != "1" or not HEX64.fullmatch(
        event_key
    ):
        return None
    password = os.environ.get("GAMESERVER_DB_PASSWORD")
    if not password:
        return None
    with (
        pymysql.connect(
            host="127.0.0.1",
            port=3306,
            user="game_server",
            password=password,
            database="S1LootTest_20261001",
            connect_timeout=5,
            read_timeout=5,
        ) as db,
        db.cursor() as cur,
    ):
        cur.execute("SELECT DATABASE()")
        if str(cur.fetchone()[0]).lower() != "s1loottest_20261001":
            raise RuntimeError("invalid database")
        cur.execute(
            "SELECT status, expires_utc, result_code FROM TestModerationAction WHERE event_key=%s",
            (event_key,),
        )
        row = cur.fetchone()
        return (
            {"status": row[0], "expires_utc": row[1], "result_code": row[2]}
            if row
            else None
        )
