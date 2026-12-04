"""
Desktop App Launcher for RWS Protect — Quality Assessment Toolkit.
Starts FastAPI/Uvicorn on a free localhost port and opens a dedicated Edge/Chrome
app window. Closing the app window cleanly shuts down the local server.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _ensure_dependencies() -> None:
    required = ["fastapi", "uvicorn", "lxml", "openpyxl", "regex", "multipart", "pydantic"]
    missing = []
    for mod in required:
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        req_file = BASE_DIR / "requirements.txt"
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "--quiet", "-r", str(req_file)],
            cwd=str(BASE_DIR),
        )


def _find_free_port(preferred: int = 8000) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", preferred)) != 0:
            return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_server(url: str, timeout_sec: float = 15.0) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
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
    os.chdir(BASE_DIR)
    _ensure_dependencies()

    import uvicorn
    from backend.main import app

    port = _find_free_port(8000)
    url = f"http://127.0.0.1:{port}"

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)

    t = threading.Thread(target=server.run, daemon=True)
    t.start()

    _wait_for_server(f"{url}/api/categories", timeout_sec=15.0)

    browser = _find_app_browser()
    if browser:
        profile_dir = Path(os.environ.get("LOCALAPPDATA", str(BASE_DIR))) / "ProtectQAToolkit" / "browser-profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(
            [
                browser,
                f"--app={url}",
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
        webbrowser.open(url)
        try:
            while t.is_alive():
                time.sleep(1.0)
        except KeyboardInterrupt:
            server.should_exit = True


if __name__ == "__main__":
    main()
