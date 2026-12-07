"""Read-only detection of the explicitly launched local test investigation worker."""

from pathlib import Path

import psutil

MODULE = "gameops.scenarios.drop_auto_investigation"


def worker_detected():
    try:
        for proc in psutil.process_iter(["cmdline"]):
            try:
                args = proc.info.get("cmdline") or []
                if (
                    MODULE in args
                    and "--openai" in args
                    and (
                        Path(proc.cwd()).resolve()
                        == Path(__file__).resolve().parents[2]
                    )
                ):
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
    except (OSError, psutil.Error):
        return None
    return False
