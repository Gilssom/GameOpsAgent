"""Current isolated-test characters, presented using the existing local pseudonym."""
import json
import time
from pathlib import Path

import psutil

from gameops.scenarios import isolated_outbox_store as store


def read_online(*, now=None, process_check=None):
    now = time.time() if now is None else now
    path = store.TEST_DIR / "Logs" / "IsolatedOnlinePlayers.json"
    try:
        if path.stat().st_size > 65536:
            return {"status": "unavailable", "players": []}
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or set(data) != {"schema", "utc_ms", "pid", "characters"}:
            raise ValueError("invalid snapshot")
        stamp, pid, ids = data["utc_ms"], data["pid"], data["characters"]
        if data["schema"] != 1 or type(stamp) is not int or type(pid) is not int or pid <= 0:
            raise ValueError("invalid snapshot")
        if not isinstance(ids, list) or len(ids) > 1000 or any(type(n) is not int or n <= 0 for n in ids):
            raise ValueError("invalid character")
        if not -10 <= now - stamp / 1000 <= 12:
            return {"status": "stale", "players": []}
        if process_check is None:
            process = psutil.Process(pid)
            actual = Path(process.exe()).resolve()
            expected = (store.TEST_DIR / "GameServer_moderation.exe").resolve()
            alive = process.is_running() and actual == expected
        else:
            alive = process_check(pid)
        if not alive:
            return {"status": "stale", "players": []}
        key = (store.TEST_DIR / "local_test_key.bin").read_bytes()
        if len(key) < 32:
            raise ValueError("missing key")
        return {"status": "live", "players": sorted({store._digest(key, "actor", n) for n in ids}), "utc_ms": stamp}
    except (OSError, ValueError, TypeError, json.JSONDecodeError, psutil.Error):
        return {"status": "unavailable", "players": []}


def filter_reports(reports, actor):
    return [report for report in reports if report.get("actor") == actor]
