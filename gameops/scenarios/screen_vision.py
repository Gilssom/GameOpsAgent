"""Explicit, one-attempt visual review of a user-verified isolated PIE screenshot."""

import base64
import io
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from PIL import Image

from gameops.investigations.agent_runtime import AgentFailure
from gameops.scenarios import screen_evidence


def _prepared_image(image_bytes, *, focus=False):
    # Re-encode locally to strip metadata; never log or persist the transmitted payload.
    screen_evidence._inspect_image(image_bytes)
    with Image.open(io.BytesIO(image_bytes)) as image:
        image = image.convert("RGB")
        image.thumbnail((2048, 2048) if focus else (1024, 1024))
        result = io.BytesIO()
        image.save(result, format="JPEG", quality=85)
    return result.getvalue()


def _payload(image_bytes, *, focus=False):
    encoded = base64.b64encode(_prepared_image(image_bytes, focus=focus)).decode(
        "ascii"
    )
    return {
        "model": "gpt-6-luna",
        "store": False,
        "max_output_tokens": 512,
        "instructions": (
            "Review a manually selected screenshot from an isolated game test. "
            "Return JSON only with arrays visible_observations, limitations, recommended_checks, "
            "each containing 1-3 concise Korean strings. Describe only what is visibly present. "
            "Do not infer a player identity, intent, misconduct, server root cause, "
            "item acquisition, or exact event time from a still image. "
            "Do not recommend automatic sanctions. "
            "Pay special attention to any pickup prompt and item name shown in the image. "
            "Transcribe item text only if genuinely legible; otherwise state that it is unreadable. "
            "Never infer a drop-table violation from the image."
        ),
        "input": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": "격리 시험 게임 화면에 보이는 내용과 확인 한계를 설명하세요.",
                    },
                    {
                        "type": "input_image",
                        "image_url": "data:image/jpeg;base64," + encoded,
                        "detail": "high" if focus else "low",
                    },
                ],
            }
        ],
    }


def _parse(response):
    if getattr(response, "status", None) != "completed":
        raise ValueError("incomplete response")
    raw = getattr(response, "output_text", None)
    if not isinstance(raw, str) or len(raw) > 6000:
        raise ValueError("invalid response")
    report = json.loads(raw)
    keys = {"visible_observations", "limitations", "recommended_checks"}
    if not isinstance(report, dict) or set(report) != keys:
        raise ValueError("invalid response")
    for entries in report.values():
        if (
            not isinstance(entries, list)
            or not 1 <= len(entries) <= 3
            or any(
                not isinstance(v, str) or not v.strip() or len(v) > 400 for v in entries
            )
        ):
            raise ValueError("invalid response")
    return report


def _connect():
    db = sqlite3.connect(
        screen_evidence.TEST_DIR / "screen_evidence.sqlite3", timeout=5
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS screen_analyses (event_key TEXT NOT NULL, sha256 TEXT NOT NULL, "
        "status TEXT NOT NULL, report TEXT, created_utc TEXT NOT NULL, finished_utc TEXT, "
        "PRIMARY KEY(event_key,sha256))"
    )
    columns = {row[1] for row in db.execute("PRAGMA table_info(screen_analyses)")}
    if "error_code" not in columns:
        db.execute("ALTER TABLE screen_analyses ADD COLUMN error_code TEXT")
    db.execute(
        "CREATE TABLE IF NOT EXISTS screen_analysis_retry (event_key TEXT NOT NULL, sha256 TEXT NOT NULL, "
        "status TEXT NOT NULL, report TEXT, error_code TEXT, created_utc TEXT NOT NULL, finished_utc TEXT, "
        "PRIMARY KEY(event_key,sha256))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS screen_analysis_focused (event_key TEXT NOT NULL, sha256 TEXT NOT NULL, "
        "status TEXT NOT NULL, report TEXT, error_code TEXT, created_utc TEXT NOT NULL, finished_utc TEXT, "
        "PRIMARY KEY(event_key,sha256))"
    )
    db.commit()
    return db


def analyze_once(event_key, digest, model, *, retry=False, focus=False):
    """Caller must get explicit confirmation that the selected image is safe to send."""
    image = next(
        (x for x in screen_evidence.list_images(event_key) if x["sha256"] == digest),
        None,
    )
    if image is None:
        raise ValueError("image unavailable")
    if retry and focus:
        raise ValueError("unsupported analysis request")
    payload = _payload(image["image"], focus=focus)
    with closing(_connect()) as db:
        if retry:
            old = db.execute(
                "SELECT status FROM screen_analyses WHERE event_key=? AND sha256=?",
                (event_key, digest),
            ).fetchone()
            if old is None or old[0] != "failed":
                return False
        table = (
            "screen_analysis_focused"
            if focus
            else ("screen_analysis_retry" if retry else "screen_analyses")
        )
        with db:
            inserted = db.execute(
                f"INSERT OR IGNORE INTO {table}(event_key,sha256,status,created_utc) VALUES (?,?,'running',?)",
                (event_key, digest, datetime.now(UTC).isoformat()),
            ).rowcount
        if not inserted:
            return False
        try:
            report = _parse(model._send(payload))
        except Exception as exc:  # noqa: BLE001 - no provider payloads or image contents in logs
            allowed = {
                "provider_timeout_uncertain",
                "provider_request_uncertain",
                "provider_usage_unknown",
                "budget_exhausted",
            }
            code = (
                exc.code
                if isinstance(exc, AgentFailure) and exc.code in allowed
                else "invalid_response_or_internal"
            )
            with db:
                db.execute(
                    f"UPDATE {table} SET status='failed',error_code=?,finished_utc=? WHERE event_key=? AND sha256=?",
                    (code, datetime.now(UTC).isoformat(), event_key, digest),
                )
            return False
        with db:
            db.execute(
                f"UPDATE {table} SET status='completed',report=?,finished_utc=? WHERE event_key=? AND sha256=?",
                (
                    json.dumps(report, ensure_ascii=False),
                    datetime.now(UTC).isoformat(),
                    event_key,
                    digest,
                ),
            )
    return True


def read_analysis(event_key, digest):
    if not screen_evidence._known_incident(event_key):
        return None
    path = screen_evidence.TEST_DIR / "screen_evidence.sqlite3"
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='screen_analyses'"
        ).fetchone()
        if not exists:
            return None
        retry_exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='screen_analysis_retry'"
        ).fetchone()
        retry_row = (
            db.execute(
                "SELECT status,report,error_code FROM screen_analysis_retry WHERE event_key=? AND sha256=?",
                (event_key, digest),
            ).fetchone()
            if retry_exists
            else None
        )
        if retry_row:
            return {
                "status": retry_row[0],
                "report": json.loads(retry_row[1]) if retry_row[1] else None,
                "error_code": retry_row[2],
                "retry_used": True,
            }
        columns = {col[1] for col in db.execute("PRAGMA table_info(screen_analyses)")}
        error_column = "error_code" if "error_code" in columns else "NULL"
        row = db.execute(
            f"SELECT status,report,{error_column} FROM screen_analyses WHERE event_key=? AND sha256=?",
            (event_key, digest),
        ).fetchone()
    return (
        {
            "status": row[0],
            "report": json.loads(row[1]) if row[1] else None,
            "error_code": row[2],
            "retry_used": False,
        }
        if row
        else None
    )


def read_focused_analysis(event_key, digest):
    if not screen_evidence._known_incident(event_key):
        return None
    path = screen_evidence.TEST_DIR / "screen_evidence.sqlite3"
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='screen_analysis_focused'"
        ).fetchone():
            return None
        row = db.execute(
            "SELECT status,report,error_code FROM screen_analysis_focused WHERE event_key=? AND sha256=?",
            (event_key, digest),
        ).fetchone()
    return (
        {
            "status": row[0],
            "report": json.loads(row[1]) if row[1] else None,
            "error_code": row[2],
        }
        if row
        else None
    )
