"""Locally attach user-selected screenshots to isolated test incidents only."""

import hashlib
import io
import re
import sqlite3
import warnings
from contextlib import closing
from datetime import UTC, datetime

from PIL import Image, UnidentifiedImageError

from gameops.scenarios.isolated_outbox_store import TEST_DIR

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_PER_EVENT = 3
_KEY = re.compile(r"^[0-9a-f]{64}$")


def _known_incident(event_key):
    if not isinstance(event_key, str) or not _KEY.fullmatch(event_key):
        return False
    database = TEST_DIR / "isolated_pickups.sqlite3"
    if not database.is_file():
        return False
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
        return (
            conn.execute(
                "SELECT 1 FROM test_pickups p JOIN test_drop_investigations i ON i.event_key=p.event_key "
                "WHERE p.event_key=? AND i.status='completed'",
                (event_key,),
            ).fetchone()
            is not None
        )


def _inspect_image(data):
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise ValueError("image size invalid")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as im:
                if (
                    im.format not in ("PNG", "JPEG")
                    or getattr(im, "n_frames", 1) != 1
                    or im.width <= 0
                    or im.height <= 0
                    or im.width * im.height > MAX_PIXELS
                ):
                    raise ValueError("unsupported image")
                fmt, width, height = im.format, im.width, im.height
                im.verify()
    except (
        UnidentifiedImageError,
        OSError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ) as exc:
        raise ValueError("invalid image") from exc
    return fmt, width, height


def attach_image(event_key, data):
    """Store an operator-selected image locally; no claim about capture time."""
    if not _known_incident(event_key):
        raise ValueError("unknown isolated incident")
    fmt, width, height = _inspect_image(data)
    digest = hashlib.sha256(data).hexdigest()
    path = TEST_DIR / "screen_evidence.sqlite3"
    with closing(sqlite3.connect(path, timeout=5)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS screen_evidence ("
            "event_key TEXT NOT NULL, sha256 TEXT NOT NULL, attached_utc TEXT NOT NULL, "
            "format TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL, image BLOB NOT NULL, "
            "PRIMARY KEY(event_key,sha256))"
        )
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT 1 FROM screen_evidence WHERE event_key=? AND sha256=?",
            (event_key, digest),
        ).fetchone()
        if existing:
            return False
        if (
            conn.execute(
                "SELECT COUNT(*) FROM screen_evidence WHERE event_key=?", (event_key,)
            ).fetchone()[0]
            >= MAX_PER_EVENT
        ):
            raise ValueError("attachment limit")
        conn.execute(
            "INSERT INTO screen_evidence VALUES(?,?,?,?,?,?,?)",
            (
                event_key,
                digest,
                datetime.now(UTC).isoformat(),
                fmt,
                width,
                height,
                data,
            ),
        )
    return True


def list_images(event_key):
    if not _known_incident(event_key):
        return []
    path = TEST_DIR / "screen_evidence.sqlite3"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT sha256,attached_utc,format,width,height,image FROM screen_evidence WHERE event_key=? ORDER BY attached_utc",
            (event_key,),
        ).fetchall()
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pie_capture_provenance'").fetchone()
        provenance = dict(conn.execute("SELECT sha256,captured_utc FROM pie_capture_provenance WHERE event_key=?", (event_key,)).fetchall()) if exists else {}
    return [
        {
            "sha256": h,
            "attached_utc": at,
            "format": fmt,
            "width": w,
            "height": hgt,
            "image": img,
            "auto_captured_utc": provenance.get(h),
        }
        for h, at, fmt, w, hgt, img in rows
    ]
