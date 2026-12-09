"""
data.py: THE ONLY FILE THAT TOUCHES REAL DATA.

Every read of your folders, CRM, inbox and calendar goes through here.
Every config value (demo switch, company name, keys) is read here and nowhere else.

JARVIS_DEMO=1 (default): invented fixtures from data/demo/, safe to screen-record.
JARVIS_DEMO=0           : your real folders, your real CRM.

Nothing in this file writes anywhere, except the Outlook sign-in token in .secrets/. Writes belong to memory.py, which writes
to memory/ only.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = ROOT / "data" / "demo"
DEMO_ANCHOR = date(2026, 12, 9)   # fixtures are written relative to this day

TEXT_EXT = {".md", ".markdown", ".txt"}
PDF_EXT = {".pdf"}
MAX_BYTES = 2 * 1024 * 1024
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", ".obsidian", ".trash"}
# When the folder JARVIS reads is the folder JARVIS lives in, skip its own code.
APP_DIRS = {"agent", "ui", "data", "docs", "memory"}
APP_FILES = {"README.md", "CLAUDE.md"}


class Unavailable(Exception):
    """A data source is not connected. The message is shown on screen as-is."""


# ── config ──────────────────────────────────────────────────────────────────
def _load_env() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if v[:1] in ('"', "'") and v[0] in v[1:]:
            v = v[1:v.index(v[0], 1)]            # quoted: kept exactly, # and all
        else:
            v = re.sub(r"(^|\s+)#.*$", "", v)    # unquoted: "1   # comment" -> "1", "   # comment" -> ""
        os.environ.setdefault(k.strip(), v)


_load_env()

DEMO: bool = os.environ.get("JARVIS_DEMO", "1").strip() != "0"
MODE: str = "demo" if DEMO else "live"
# The company name lives here, and only here. Change it in .env: JARVIS_COMPANY=...
COMPANY: str = os.environ.get("JARVIS_COMPANY", "H&P").strip() or "H&P"
PORT: int = int(os.environ.get("JARVIS_PORT", "7777"))
# Who JARVIS talks to. Casual by default, formal when it's serious or urgent.
USER_CASUAL: str = os.environ.get("JARVIS_USER_CASUAL", "Harmz")
USER_FORMAL: str = os.environ.get("JARVIS_USER_FORMAL", "Mr Singh")
PARTNER: str = os.environ.get("JARVIS_PARTNER", "Prabh")
# Model: none until ANTHROPIC_API_KEY is set. Then this one is used.
MODEL: str = os.environ.get("JARVIS_MODEL", "claude-opus-5-5")
# Draft monthly price used for MRR maths. NOT agreed: every figure built on it says so.
PLAN_PRICE_DRAFT: int = int(os.environ.get("JARVIS_PLAN_PRICE", "149"))


def memory_dir() -> Path:
    """Where JARVIS may write. Demo mode gets its own, so demos never touch real memory."""
    return DEMO_DIR / "memory" if DEMO else ROOT / "memory"


def secret(name: str) -> str | None:
    """Keys for voice/model. Returned to server code only, never to the browser."""
    v = os.environ.get(name, "").strip()
    return v or None


# Brisbane is UTC+10 all year (no daylight saving). A fixed offset needs no tzdata,
# which Windows Python often lacks.
TZ = timezone(timedelta(hours=float(os.environ.get("JARVIS_UTC_OFFSET", "10"))), "AEST")


def now() -> datetime:
    return datetime.now(TZ)


def today() -> date:
    return now().date()


def _shift(iso: str | None) -> str | None:
    """Move a demo fixture date so the demo always looks current."""
    if not iso:
        return iso
    delta = today() - DEMO_ANCHOR
    try:
        if len(iso) == 10:
            return (date.fromisoformat(iso) + delta).isoformat()
        return (datetime.fromisoformat(iso) + delta).isoformat()
    except ValueError:
        return iso


# ── folders ─────────────────────────────────────────────────────────────────
def vault_roots() -> list[Path]:
    if DEMO:
        return [DEMO_DIR / "vault"]
    raw = os.environ.get("JARVIS_FOLDERS", "").strip()
    if raw:
        return [Path(p).expanduser() for p in raw.split(os.pathsep) if p.strip()]
    return [ROOT]   # the folder JARVIS lives in (works under OneDrive-synced Documents too)


def iter_documents():
    """Yield (path, root, text, error) for every readable file in the vault roots.
    Read-only. error is None or a short reason the file was skipped."""
    for root in vault_roots():
        if not root.exists():
            yield root, root, None, "folder not found"
            continue
        is_app_root = root.resolve() == ROOT
        for dirpath, dirnames, filenames in os.walk(root):
            here = Path(dirpath)
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in SKIP_DIRS and not d.startswith(".")
                and not (is_app_root and here.resolve() == ROOT and d in APP_DIRS)
            )
            for name in sorted(filenames):
                p = here / name
                ext = p.suffix.lower()
                if ext not in TEXT_EXT and ext not in PDF_EXT:
                    continue
                if is_app_root and here.resolve() == ROOT and name in APP_FILES:
                    continue
                try:
                    size = p.stat().st_size
                except OSError as e:
                    yield p, root, None, f"unreadable: {e.strerror}"
                    continue
                if size > MAX_BYTES:
                    yield p, root, None, "over 2 MB"
                    continue
                try:
                    if ext in PDF_EXT:
                        text = pdf_text(p.read_bytes())
                        if not text.strip():
                            yield p, root, None, "pdf has no extractable text"
                            continue
                    else:
                        text = p.read_text(encoding="utf-8", errors="replace")
                except OSError as e:
                    yield p, root, None, f"unreadable: {e.strerror}"
                    continue
                yield p, root, text, None


def read_outside(path: str, approved: bool) -> str:
    """Read a file outside the vault. Harmz must approve every single time:
    the caller passes approved=True only after an explicit yes in the UI."""
    if not approved:
        raise PermissionError("Reading outside the JARVIS folder needs your OK first.")
    p = Path(path).expanduser()
    if p.stat().st_size > MAX_BYTES:
        raise Unavailable(f"{p.name} is over 2 MB.")
    if p.suffix.lower() in PDF_EXT:
        return pdf_text(p.read_bytes())
    return p.read_text(encoding="utf-8", errors="replace")


# ── minimal PDF text extraction (stdlib only, best effort) ───────────────────
_STREAM = re.compile(rb"<<(.*?)>>\s*stream\r?\n(.*?)\r?\nendstream", re.S)
_TJ = re.compile(rb"\((?:\\.|[^\\)])*\)\s*Tj|\[(?:.*?)\]\s*TJ|T\*|\bTd\b|\bTD\b|\bET\b", re.S)
_STR = re.compile(rb"\(((?:\\.|[^\\)])*)\)")


def _pdf_unescape(b: bytes) -> str:
    out, i = bytearray(), 0
    esc = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
           b"(": b"(", b")": b")", b"\\": b"\\"}
    while i < len(b):
        c = b[i:i + 1]
        if c == b"\\" and i + 1 < len(b):
            n = b[i + 1:i + 2]
            if n in esc:
                out += esc[n]; i += 2; continue
            m = re.match(rb"[0-7]{1,3}", b[i + 1:i + 4])
            if m:
                out.append(int(m.group(), 8) & 0xFF); i += 1 + len(m.group()); continue
            i += 2; continue
        out += c; i += 1
    return out.decode("latin-1")


def pdf_text(raw: bytes) -> str:
    parts: list[str] = []
    for head, body in _STREAM.findall(raw):
        if b"FlateDecode" in head:
            try:
                body = zlib.decompress(body)
            except zlib.error:
                continue
        elif b"Filter" in head:
            continue
        for m in _TJ.finditer(body):
            tok = m.group()
            if tok in (b"T*", b"Td", b"TD", b"ET"):
                parts.append("\n" if tok == b"ET" else " ")
                continue
            parts.append("".join(_pdf_unescape(s) for s in _STR.findall(tok)))
    text = re.sub(r"[ \t]+", " ", "".join(parts))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


# ── CRM (Supabase: tables `leads` and `notes`, read-only) ────────────────────
def _supabase_get(table: str, token: str, url: str, anon: str) -> list[dict]:
    req = urllib.request.Request(
        f"{url}/rest/v1/{table}?select=*",
        headers={"apikey": anon, "Authorization": f"Bearer {token}"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())


def crm() -> dict:
    """{'leads': [...], 'notes': [...]} in the CRM's own Supabase shape."""
    if DEMO:
        d = json.loads((DEMO_DIR / "crm.json").read_text(encoding="utf-8"))
        for l in d["leads"]:
            for k in ("last_call", "next_follow_up", "created_at"):
                l[k] = _shift(l.get(k))
        for n in d["notes"]:
            n["created_at"] = _shift(n["created_at"])
        return d
    url, anon = secret("SUPABASE_URL"), secret("SUPABASE_ANON_KEY")
    email, pw = secret("SUPABASE_EMAIL"), secret("SUPABASE_PASSWORD")
    if not (url and anon and email and pw):
        raise Unavailable("CRM not connected: add SUPABASE_URL, SUPABASE_ANON_KEY, "
                          "SUPABASE_EMAIL and SUPABASE_PASSWORD to .env")
    url = url.rstrip("/")
    try:
        req = urllib.request.Request(
            f"{url}/auth/v1/token?grant_type=password",
            data=json.dumps({"email": email, "password": pw}).encode(),
            headers={"apikey": anon, "Content-Type": "application/json"},
            method="POST",  # sign-in only; every data call below is GET
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            token = json.loads(r.read().decode())["access_token"]
        return {"leads": _supabase_get("leads", token, url, anon),
                "notes": _supabase_get("notes", token, url, anon)}
    except (urllib.error.URLError, KeyError, ValueError) as e:
        raise Unavailable(f"CRM unreachable: {e}") from e


# ── inbox + calendar (Outlook via Microsoft Graph, read-only) ─────────────────
# One-time setup: docs/SETUP_MICROSOFT.md. Then: python agent/data.py outlook-login
# The ONE file data.py writes is the sign-in token below (never your folders).
MS_SCOPES = "offline_access User.Read Mail.Read Calendars.Read"
TOKEN_FILE = ROOT / ".secrets" / "outlook_token.json"
GRAPH = "https://graph.microsoft.com/v1.0"


def _ms_auth_url(path: str) -> str:
    tenant = secret("MS_TENANT") or "common"
    return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/{path}"


def _post_form(url: str, fields: dict) -> dict:
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except ValueError:
            return {"error": f"http_{e.code}"}


def _save_token(tok: dict) -> None:
    import time
    TOKEN_FILE.parent.mkdir(exist_ok=True)
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 60
    TOKEN_FILE.write_text(json.dumps(tok), encoding="utf-8")
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass


def outlook_login() -> None:
    """Device-code sign-in: prints a code, you enter it at microsoft.com/devicelogin."""
    import time
    cid = secret("MS_CLIENT_ID")
    if not cid:
        raise SystemExit("Add MS_CLIENT_ID=<Application (client) ID> to .env first.")
    r = _post_form(_ms_auth_url("devicecode"), {"client_id": cid, "scope": MS_SCOPES})
    if "device_code" not in r:
        raise SystemExit(f"Microsoft refused the sign-in request: {r.get('error_description') or r.get('error')}")
    print("\n" + r["message"] + "\n")
    interval = int(r.get("interval", 5))
    deadline = time.time() + int(r.get("expires_in", 900))
    while time.time() < deadline:
        time.sleep(interval)
        t = _post_form(_ms_auth_url("token"), {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": cid, "device_code": r["device_code"]})
        err = t.get("error")
        if not err:
            _save_token(t)
            me = _graph("/me?$select=displayName,mail,userPrincipalName")
            print(f"Signed in as {me.get('displayName')} ({me.get('mail') or me.get('userPrincipalName')}).")
            print(f"Token saved to {TOKEN_FILE} (keep it private).")
            return
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval += 5
            continue
        raise SystemExit(f"Sign-in stopped: {t.get('error_description') or err}")
    raise SystemExit("Code expired. Run outlook-login again.")


def _access_token() -> str:
    import time
    if not secret("MS_CLIENT_ID"):
        raise Unavailable("Outlook not connected: add MS_CLIENT_ID to .env (see docs/SETUP_MICROSOFT.md)")
    if not TOKEN_FILE.exists():
        raise Unavailable("Outlook not signed in: run  python agent/data.py outlook-login")
    tok = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    if time.time() < tok.get("expires_at", 0):
        return tok["access_token"]
    t = _post_form(_ms_auth_url("token"), {
        "grant_type": "refresh_token", "client_id": secret("MS_CLIENT_ID"),
        "refresh_token": tok.get("refresh_token", ""), "scope": MS_SCOPES})
    if "access_token" not in t:
        raise Unavailable("Outlook sign-in expired: run  python agent/data.py outlook-login")
    t.setdefault("refresh_token", tok.get("refresh_token"))
    _save_token(t)
    return t["access_token"]


def _graph(path: str) -> dict:
    req = urllib.request.Request(GRAPH + path, method="GET", headers={
        "Authorization": f"Bearer {_access_token()}",
        "Prefer": 'outlook.timezone="E. Australia Standard Time"'})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise Unavailable("Outlook refused access: re-run outlook-login and accept "
                              "Mail.Read + Calendars.Read") from e
        raise Unavailable(f"Outlook error {e.code}") from e
    except urllib.error.URLError as e:
        raise Unavailable(f"Outlook unreachable: {e.reason}") from e


def inbox() -> list[dict]:
    if DEMO:
        msgs = json.loads((DEMO_DIR / "inbox.json").read_text(encoding="utf-8"))
        for m in msgs:
            m["received"] = _shift(m["received"])
        return msgs
    q = ("/me/mailFolders/inbox/messages?$top=25&$orderby=receivedDateTime%20desc"
         "&$select=subject,from,receivedDateTime,isRead,bodyPreview")
    return [{"id": m["id"],
             "from_name": (m.get("from") or {}).get("emailAddress", {}).get("name", ""),
             "from_email": (m.get("from") or {}).get("emailAddress", {}).get("address", ""),
             "subject": m.get("subject") or "(no subject)",
             "body": m.get("bodyPreview", ""),
             "received": m["receivedDateTime"],
             "unread": not m.get("isRead", True)} for m in _graph(q).get("value", [])]


def calendar(days: int = 7) -> list[dict]:
    if DEMO:
        evs = json.loads((DEMO_DIR / "calendar.json").read_text(encoding="utf-8"))
        for e in evs:
            e["start"], e["end"] = _shift(e["start"]), _shift(e["end"])
        return evs
    start = datetime.combine(today(), datetime.min.time())
    end = start + timedelta(days=days)
    q = (f"/me/calendarView?startDateTime={start.isoformat()}&endDateTime={end.isoformat()}"
         "&$top=50&$orderby=start/dateTime&$select=subject,start,end,attendees,organizer")
    out = []
    for e in _graph(q).get("value", []):
        who = ", ".join(a["emailAddress"].get("name", "") for a in e.get("attendees", [])[:4])
        out.append({"id": e["id"], "title": e.get("subject") or "(no title)", "with": who,
                    "start": e["start"]["dateTime"], "end": e["end"]["dateTime"]})
    return out


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "outlook-login":
        outlook_login()
    elif cmd == "outlook-test":
        try:
            print(f"[{MODE}] Calendar, next 7 days: {len(calendar())} events")
            for m in inbox()[:5]:
                print(f"  {'●' if m['unread'] else ' '} {m['from_name']}: {m['subject']}")
        except Unavailable as e:
            raise SystemExit(f"✗ {e}")
    elif cmd == "crm-test":
        try:
            c = crm()
        except Unavailable as e:
            raise SystemExit(f"✗ {e}")
        from collections import Counter
        st = Counter(l["status"] for l in c["leads"])
        print(f"[{MODE}] CRM: {len(c['leads'])} leads, {len(c['notes'])} call notes · "
              + ", ".join(f"{k} {v}" for k, v in st.most_common()))
    else:
        print("usage: python agent/data.py outlook-login | outlook-test | crm-test")
