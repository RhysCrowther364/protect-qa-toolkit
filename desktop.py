"""
Desktop App Launcher for RWS Protect — Quality Assessment Toolkit.
Starts FastAPI/Uvicorn on a free localhost port and opens a dedicated Edge/Chrome
app window. Closing the app window cleanly shuts down the local server.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
BASE_DIR = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parent
APP_DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(BASE_DIR))) / "ProtectQAToolkit"
LOG_FILE = APP_DATA_DIR / "desktop.log"


def _init_logging_streams() -> None:
    """pythonw.exe sets sys.stdout and sys.stderr to None, which crashes uvicorn/logging."""
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log_fh = open(LOG_FILE, "w", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_fh
        if sys.stderr is None:
            sys.stderr = log_fh


def _show_error(msg: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(0, msg, "RWS Protect QA Toolkit", 0x10)
    except Exception:
        pass


def _ensure_dependencies() -> None:
    required = ["fastapi", "uvicorn", "lxml", "openpyxl", "regex", "multipart", "pydantic", "keyring"]
    missing = []
    for mod in required:
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        req_file = BASE_DIR / "requirements.txt"
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "-r", str(req_file)],
            cwd=str(BASE_DIR),
        )


def _find_free_port(preferred: int = 8000) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_server(url: str, timeout_sec: float = 20.0) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


def _find_app_browser() -> str | None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return shutil.which("msedge") or shutil.which("chrome")


def main() -> None:
    _init_logging_streams()
    os.chdir(BASE_DIR)

    try:
        if not FROZEN:
            _ensure_dependencies()

        import uvicorn
        from backend.main import app
        from backend.pass2_service import APP_VERSION

        port = _find_free_port(8000)
        url = f"http://127.0.0.1:{port}"
        app_url = f"{url}/?v={APP_VERSION}"

        # log_config=None avoids uvicorn's default formatter calling isatty() on None
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None)
        server = uvicorn.Server(config)

        t = threading.Thread(target=server.run, daemon=True)
        t.start()

        if not _wait_for_server(f"{url}/api/categories", timeout_sec=20.0):
            raise RuntimeError(f"Local server failed to start on {url}.\n\nCheck log:\n{LOG_FILE}")

        browser = _find_app_browser()
        if browser:
            profile_dir = APP_DATA_DIR / "browser-profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            # Clear stale HTTP disk cache on launch while preserving localStorage (@rws.com login)
            for cache_sub in (profile_dir / "Default" / "Cache", profile_dir / "Default" / "Code Cache"):
                if cache_sub.exists():
                    shutil.rmtree(cache_sub, ignore_errors=True)
            proc = subprocess.Popen(
                [
                    browser,
                    f"--app={app_url}",
                    f"--user-data-dir={profile_dir}",
                    "--window-size=1440,920",
                    "--no-first-run",
                    "--no-default-browser-check",
                ]
            )
            proc.wait()
            server.should_exit = True
            t.join(timeout=3.0)
        else:
            webbrowser.open(app_url)
            while t.is_alive():
                time.sleep(1.0)
    except Exception:
        err = traceback.format_exc()
        print(err, file=sys.stderr)
        _show_error(f"Could not start Protect QA Toolkit:\n\n{err}\nLog saved to: {LOG_FILE}")


if __name__ == "__main__":
    main()
