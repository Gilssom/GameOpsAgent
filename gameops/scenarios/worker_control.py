"""Local, explicit controls for the bounded isolated investigation worker."""

import os
import subprocess
import sys
from pathlib import Path

from gameops.scenarios.isolated_outbox_store import TEST_DIR
from gameops.scenarios.worker_visibility import MODULE, worker_detected

ROOT = Path(__file__).resolve().parents[2]
STOP_FILE = TEST_DIR / "drop_worker.stop"
LOCK_FILE = TEST_DIR / "drop_worker.lock"


def start_worker(max_calls):
    if max_calls not in (3, 9):
        raise ValueError("invalid call limit")
    detected = worker_detected()
    if detected is not False:
        raise RuntimeError("worker_running_or_unknown")
    if not (TEST_DIR / "isolated_pickups.sqlite3").is_file():
        raise RuntimeError("isolated_data_unavailable")
    STOP_FILE.unlink(missing_ok=True)
    return subprocess.Popen(
        [sys.executable, "-m", MODULE, "--openai", "--max-calls", str(max_calls)],
        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def request_stop():
    if worker_detected() is not True:
        return False
    STOP_FILE.touch(exist_ok=True)
    return True


def stop_requested():
    return STOP_FILE.is_file()


def acquire_worker_lock():
    """Hold an OS lock for the worker lifetime; releases automatically on crash."""
    import msvcrt
    handle = open(LOCK_FILE, "a+b")
    try:
        handle.seek(0)
        if not handle.read(1):
            handle.write(b"1")
            handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        raise RuntimeError("worker_already_running") from None
    return handle
