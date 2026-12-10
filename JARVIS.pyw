"""JARVIS as a desktop app: starts the local server with no black window, opens JARVIS in its own
app window (Edge, else Chrome), and stops the server when that window closes.

Double-click this file, or run tools/install_app.py once to get a Start-menu and desktop shortcut
you can pin to the taskbar. `py agent\\main.py` still works exactly as before.

The server's output goes to %LOCALAPPDATA%\\JARVIS\\jarvis.log (overwritten each start), and the app
window keeps its own browser profile in %LOCALAPPDATA%\\JARVIS\\window, so mic permission is asked once.
Neither is in your folders; JARVIS's memory still lives only in memory/."""
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "agent"))
APPDATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".jarvis") / "JARVIS"


def port() -> int:
    import data  # reads .env, so JARVIS_PORT there is honoured
    return data.PORT


def up(url: str) -> bool:
    try:
        with urllib.request.urlopen(url + "/api/status", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


def browser() -> str | None:
    env = os.environ
    for base in (env.get("ProgramFiles(x86)"), env.get("ProgramFiles"), env.get("LOCALAPPDATA")):
        if not base:
            continue
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            if (Path(base) / rel).exists():
                return str(Path(base) / rel)
    return shutil.which("msedge") or shutil.which("chrome") or shutil.which("google-chrome") or shutil.which("chromium")


def start_server() -> None:
    APPDATA.mkdir(parents=True, exist_ok=True)
    log = open(APPDATA / "jarvis.log", "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log
    sys.argv = [sys.argv[0], "--no-browser"]
    import main
    threading.Thread(target=main.main, daemon=True).start()


def run() -> None:
    url = f"http://127.0.0.1:{port()}"
    ours = not up(url)
    if ours:
        start_server()
        for _ in range(240):                 # indexing takes a few seconds on first start
            if up(url):
                break
            time.sleep(0.25)
    exe = browser()
    if not exe:                              # no Edge or Chrome: a normal tab, server runs until you log off
        webbrowser.open(url)
        if ours:
            threading.Event().wait()
        return
    win = subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={APPDATA / 'window'}",
                            "--no-first-run", "--no-default-browser-check", "--window-size=1440,900"])
    win.wait()
    if ours:                                 # the window closed: so does the server
        os._exit(0)


if __name__ == "__main__":
    run()
