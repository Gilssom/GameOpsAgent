"""Read the optional local OpenAI key without logging or exporting it."""

import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def openai_api_key(path=None):
    value = os.environ.get("OPENAI_API_KEY", "").strip()
    if value:
        return value
    source = path if path is not None else ENV_FILE
    try:
        for line in source.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() == "OPENAI_API_KEY":
                return value.strip().strip("\"'") or None
    except FileNotFoundError:
        return None
    return None
