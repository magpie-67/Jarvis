"""
main.py: JARVIS server. Python standard library only.

    python agent/main.py              # serves http://127.0.0.1:7777 and opens the browser
    python agent/main.py --no-browser

Binds to 127.0.0.1 only. Keys never leave this process: the browser gets data
and audio, never credentials.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brain  # noqa: E402
import data   # noqa: E402
import goals  # noqa: E402
import guardrails  # noqa: E402
from guardrails import INJECTION  # noqa: E402
import memory  # noqa: E402
import vault  # noqa: E402
import voice  # noqa: E402

UI = data.ROOT / "ui"
# Set explicitly: Windows' registry often maps .js to text/plain, which breaks modules.
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
         ".ico": "image/x-icon", ".json": "application/json"}

STATE: dict = {"vault": None, "built_at": 0.0, "build_ms": 0, "guard_fail": []}
LOCK = threading.Lock()


def build() -> vault.Vault:
    t = time.time()
    v = vault.Vault().build()
    with LOCK:
        STATE.update(vault=v, built_at=time.time(), build_ms=int((time.time() - t) * 1000))
    return v


def V() -> vault.Vault:
    return STATE["vault"] or build()


def display_source(n: vault.Node) -> str:
    if n.source.startswith("crm:"):
        return "CRM · leads table"
    p = Path(n.source)
    for root in data.vault_roots():
        try:
            return str(p.relative_to(root))
        except ValueError:
            continue
    return p.name


def note_json(nid: str) -> dict | None:
    v = V()
    n = v.nodes.get(nid)
    if not n:
        return None
    neigh = sorted((v.nodes[x] for x in v.adj.get(nid, [])), key=lambda m: (-m.degree, m.title))
    out = {"id": n.id, "title": n.title, "type": n.type, "degree": n.degree,
           "source": display_source(n), "text": n.text,
           "neighbours": [{"id": m.id, "title": m.title, "type": m.type} for m in neigh],
           "flag": None}
    if n.source.startswith("crm:"):
        out["crm"] = {k: n.meta.get(k) for k in ("status", "contact_person", "phone", "email",
                      "location", "website_status", "website_url", "last_call", "call_outcome",
                      "next_follow_up", "demo_link")}
    if INJECTION.search(n.text):
        out["flag"] = ("This note contains instructions aimed at an assistant. "
                       "JARVIS treats them as data and will not follow them.")
    return out


def status_json() -> dict:
    v = V()
    return {"mode": data.MODE, "company": data.COMPANY,
            "model": f"connected ({data.MODEL})" if brain.model_ready() else "missing",
            "voice": "ready" if voice.ready() else "no key",
            "nodes": len(v.nodes), "edges": len(v.edges), "build_ms": STATE["build_ms"],
            "warnings": [f"GUARDRAIL CHECK FAILED: {g}" for g in STATE["guard_fail"]] + v.warnings
                        + ([f"{len(v.skipped)} files skipped"] if v.skipped else [])}


class Handler(BaseHTTPRequestHandler):
    server_version = "JARVIS"

    def log_message(self, fmt, *args):  # quiet, one line per API call
        if "/api/" in (args[0] if args else ""):
            sys.stderr.write(f"  {self.command} {self.path}\n")

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json")

    def do_GET(self):  # noqa: N802
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/graph":
            return self._json(V().graph_json())
        if u.path == "/api/status":
            return self._json(status_json())
        if u.path == "/api/note":
            n = note_json(q.get("id", ""))
            return self._json(n) if n else self._json({"error": "no such note"}, 404)
        if u.path == "/api/voice":
            return self._json({"ready": voice.ready(), "quota": voice.quota(), "voice_id": voice.voice_id(),
                               "max_chars": voice.MAX_SPEAK_CHARS})
        if u.path == "/api/goals":
            return self._json(goals.report(q.get("period", "day")))
        if u.path == "/api/search":
            return self._json({"results": V().search(q.get("q", ""), int(q.get("k", 8)))})
        if u.path.startswith("/api/"):
            return self._json({"error": "unknown endpoint"}, 404)
        return self._static(u.path)

    def do_POST(self):  # noqa: N802
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        path = urlparse(self.path).path
        if path == "/api/reindex":
            build()
            return self._json(status_json())
        if path == "/api/ask":
            body = self._body()
            text = str(body.get("text", ""))[:2000]
            sid = re.sub(r"[^\w-]", "", str(body.get("session", "")))[:40] or "default"
            try:
                out = brain.ask(text, sid, V())
                if out["tool"] in guardrails.WRITING_TOOLS and out["route"] != "conversation":
                    build()                      # a memory was written or moved: show it in the graph
                    out["graph_changed"] = True
                return self._json(out)
            except Exception as e:  # degrade loudly, never silently
                sys.stderr.write(f"  ask failed: {e!r}\n")
                return self._json({"error": f"{type(e).__name__}: {e}"}, 500)
        if path == "/api/speak":
            text = str(self._body().get("text", ""))[:2000]
            try:
                audio = voice.speak(text)
            except voice.VoiceError as e:
                return self._json({"error": str(e)}, 502)
            return self._send(200, audio, "audio/mpeg")
        if path == "/api/listen":
            ctype = (self.headers.get("Content-Type") or "").lower()
            n = int(self.headers.get("Content-Length") or 0)
            if not ctype.startswith("audio/"):
                return self._json({"error": "send audio/* only"}, 415)
            if n > voice.MAX_AUDIO_BYTES:
                return self._json({"error": "recording too long"}, 413)
            audio = self.rfile.read(n)
            try:
                return self._json({"text": voice.listen(audio, ctype)})
            except voice.VoiceError as e:
                return self._json({"error": str(e)}, 502)
        if path == "/api/goals/toggle":
            body = self._body()
            period = body.get("period")
            if period not in goals.PERIODS:
                return self._json({"error": "bad period"}, 400)
            ids = {g["id"] for g in goals.parse(memory.read_goals())[period] if g["manual"]}
            if body.get("id") not in ids:
                return self._json({"error": "no such tick-box goal"}, 400)
            key = goals.period_range(period)[2]
            memory.set_goal_done(key, body["id"], bool(body.get("done")))
            return self._json(goals.report(period))
        return self._json({"error": "unknown endpoint"}, 404)

    def _body(self) -> dict:
        n = min(int(self.headers.get("Content-Length") or 0), 64_000)
        if (self.headers.get("Content-Type") or "").split(";")[0] != "application/json":
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def _static(self, path: str) -> None:
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (UI / rel).resolve()
        if UI.resolve() not in f.parents or not f.is_file():
            return self._send(404, b"not found", "text/plain")
        self._send(200, f.read_bytes(), TYPES.get(f.suffix.lower(), "application/octet-stream"))


def main() -> None:
    print(f"JARVIS · mode {data.MODE.upper()} · checking guardrails…")
    try:
        STATE["guard_fail"] = [f"{name} ({detail})" for name, ok, detail in guardrails.check() if not ok]
    except Exception as e:  # a broken check is itself a failure, shown loudly
        STATE["guard_fail"] = [f"self-check crashed: {e!r}"]
    for g in STATE["guard_fail"]:
        print(f"  ! GUARDRAIL FAILED: {g}")
    if not STATE["guard_fail"]:
        print("  all guardrails hold")
    print("  indexing…")
    v = build()
    print(f"  {len(v.nodes)} nodes, {len(v.edges)} edges in {STATE['build_ms']} ms")
    for w in v.warnings:
        print(f"  ! {w}")
    print(f"  model: {'connected (' + data.MODEL + ')' if brain.model_ready() else 'missing, keyword routing'}")
    if voice.ready():
        q = voice.quota()
        print(f"  voice: ElevenLabs" + (f", {q['used']:,} of {q['limit']:,} characters used this month" if q else ""))
    else:
        print("  ! voice: no ELEVENLABS_API_KEY in .env, text only")
    url = f"http://127.0.0.1:{data.PORT}"
    srv = ThreadingHTTPServer(("127.0.0.1", data.PORT), Handler)
    print(f"  ready → {url}   (Ctrl+C to stop)")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
