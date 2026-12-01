from __future__ import annotations

import os
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def load_local_env() -> bool:
    """
    Load KEY=VALUE pairs from local .env (gitignored) into os.environ
    without overwriting already-set system environment variables.
    Returns True if a .env file was found and loaded.
    """
    if not ENV_PATH.exists():
        return False
    for raw_line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val
    return True
