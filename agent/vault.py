"""
vault.py: folders + CRM → a searchable graph.

Every note is a node, every [[wikilink]] an edge. CRM leads become nodes too, so
notes that mention a client by [[Name]] link straight to the CRM record. The CRM
is the client list; there is no separate one.

    python agent/vault.py           # index and print counts + top hubs
"""
from __future__ import annotations

import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data  # noqa: E402

WIKILINK = re.compile(r"\[\[([^\]\|#]+)(?:#[^\]\|]*)?(?:\|[^\]]*)?\]\]")
FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
TOKEN = re.compile(r"[a-z0-9$][a-z0-9$'&+.-]*[a-z0-9]|[a-z0-9]")
STOP = set("""a an and are as at be but by for from has have i in is it its of on or
that the this to was were will with you your we our they them he she do does did so
if not no yes can what who when where why how about me my""".split())
FOLDER_TYPES = {"people": "person", "clients": "client", "calls": "log", "meetings": "meeting",
                "ideas": "idea", "goals": "goal", "offers": "offer", "playbooks": "playbook",
                "reviews": "review", "suburbs": "suburb", "industries": "industry",
                "memory": "memory"}


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


def _stem(t: str) -> str:
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is")):
        return t[:-1]
    return t


def tokens(s: str) -> list[str]:
    out = []
    for t in TOKEN.findall(s.lower().replace("\u2019", "'")):
        t = re.sub(r"'(s|re|ll|ve|d|t)?$", "", t)   # what's -> what, we're -> we
        if t and t not in STOP:
            out.append(_stem(t))
    return out


@dataclass
class Node:
    id: str
    title: str
    type: str
    source: str            # file path, or crm:<id>
    text: str
    meta: dict = field(default_factory=dict)
    links: list[str] = field(default_factory=list)   # raw link targets
    degree: int = 0


class Vault:
    def __init__(self) -> None:
        self.nodes: dict[str, Node] = {}
        self.edges: list[tuple[str, str]] = []
        self.by_title: dict[str, str] = {}
        self.skipped: list[tuple[str, str]] = []
        self.unresolved: Counter = Counter()
        self.warnings: list[str] = []
        self._postings: dict[str, dict[str, int]] = {}
        self._len: dict[str, int] = {}

    # ── build ──
    def build(self) -> "Vault":
        for path, root, text, err in data.iter_documents():
            if err:
                self.skipped.append((str(path), err))
                continue
            self._add_file(Path(path), Path(root), text)
        try:
            self._add_crm(data.crm())
        except data.Unavailable as e:
            self.warnings.append(str(e))
        self._add_memories()
        self._link()
        self._index()
        return self

    def _add_file(self, path: Path, root: Path, text: str) -> None:
        meta: dict = {}
        m = FRONTMATTER.match(text)
        if m:
            for line in m.group(1).splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip().lower()] = v.strip()
            text = text[m.end():]
        rel = path.relative_to(root)
        folder = rel.parts[0].lower() if len(rel.parts) > 1 else ""
        typ = meta.get("type") or FOLDER_TYPES.get(folder) or ("pdf" if path.suffix.lower() == ".pdf" else "note")
        title = path.stem
        nid = f"file:{rel.as_posix()}"
        self.nodes[nid] = Node(nid, title, typ.lower(), str(path), text, meta,
                               [t.strip() for t in WIKILINK.findall(text)])
        self.by_title.setdefault(norm(title), nid)
        for alias in meta.get("aliases", "").strip("[]").split(","):
            if alias.strip():
                self.by_title.setdefault(norm(alias), nid)

    def _add_memories(self) -> None:
        """Facts Harmz asked JARVIS to keep. Linked to the people, clients and offers they name."""
        import memory
        names = {n.title: n for n in self.nodes.values()
                 if n.type in ("person", "client", "lead", "company", "offer", "goal", "playbook") and len(n.title) >= 3}
        for m in memory.memories():
            words = m["text"].split()
            title = " ".join(words[:7]) + ("…" if len(words) > 7 else "")
            links = [t for t in names if re.search(rf"(?<![\w]){re.escape(t)}(?![\w])", m["text"], re.I)]
            nid = f"memory:{m['file']}"
            self.nodes[nid] = Node(nid, title, "memory", m["path"], m["text"], {"date": m["date"]}, links)

    def _add_crm(self, crm: dict) -> None:
        calls = defaultdict(list)
        for n in crm.get("notes", []):
            calls[n["lead_id"]].append(n)
        for l in crm.get("leads", []):
            hist = sorted(calls[l["id"]], key=lambda n: n["created_at"])
            lines = [f"Status: {l['status']}. Contact: {l.get('contact_person') or 'unknown'}.",
                     f"Location: {l.get('location') or 'unknown'}. Website: {l.get('website_status') or 'unknown'}.",
                     f"Phone: {l.get('phone') or '-'}. Email: {l.get('email') or '-'}.",
                     f"Last call: {(l.get('last_call') or 'never')[:10]} ({l.get('call_outcome') or '-'}). "
                     f"Next follow-up: {l.get('next_follow_up') or '-'}."]
            lines += [f"- {n['created_at'][:10]} {n['outcome']}: {n['content']}" for n in hist]
            nid = f"crm:{l['id']}"
            typ = "client" if l["status"] == "closed" else "lead"
            self.nodes[nid] = Node(nid, l["name"], typ, nid, "\n".join(lines),
                                   {k: v for k, v in l.items() if k != "id"},
                                   [l["location"]] if l.get("location") else [])
            self.by_title[norm(l["name"])] = nid   # CRM wins: it is the source of truth

    def _link(self) -> None:
        seen = set()
        for nid, node in self.nodes.items():
            for target in node.links:
                tid = self.by_title.get(norm(target))
                if not tid:
                    self.unresolved[target] += 1
                    continue
                if tid == nid:
                    continue
                key = (nid, tid) if nid < tid else (tid, nid)
                if key in seen:
                    continue
                seen.add(key)
                self.edges.append((nid, tid))
                self.nodes[nid].degree += 1
                self.nodes[tid].degree += 1
        self.adj: dict[str, list[str]] = defaultdict(list)
        for a, b in self.edges:
            self.adj[a].append(b)
            self.adj[b].append(a)

    def _index(self) -> None:
        for nid, n in self.nodes.items():
            toks = tokens(n.title) * 3 + tokens(n.text)
            self._len[nid] = len(toks) or 1
            for t, c in Counter(toks).items():
                self._postings.setdefault(t, {})[nid] = c
        self._avg = sum(self._len.values()) / max(1, len(self._len))

    # ── query ──
    def search(self, query: str, k: int = 5) -> list[dict]:
        """BM25 over titles (weighted 3x) and text. Returns best k with snippets."""
        q = tokens(query)
        N = len(self.nodes) or 1
        scores: Counter = Counter()
        for t in q:
            post = self._postings.get(t)
            if not post:
                continue
            idf = math.log(1 + (N - len(post) + 0.5) / (len(post) + 0.5))
            for nid, tf in post.items():
                dl = self._len[nid]
                scores[nid] += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * dl / self._avg))
        out = []
        for nid, s in scores.most_common(k):
            n = self.nodes[nid]
            out.append({"id": nid, "title": n.title, "type": n.type, "source": n.source,
                        "score": round(s, 3), "snippet": self.snippet(n, q)})
        return out

    def snippet(self, n: Node, q: list[str], width: int = 220) -> str:
        body = re.sub(r"^\s*#\s+.*$", "", n.text, count=1, flags=re.M)        # drop title heading
        body = WIKILINK.sub(lambda m: m.group(1), body).replace("**", "")
        body = re.sub(r"\s+", " ", body).strip()
        low = body.lower()
        pos = min((low.find(t) for t in q if low.find(t) >= 0), default=0)
        start = max(0, pos - 60)
        return ("…" if start else "") + body[start:start + width] + ("…" if start + width < len(body) else "")

    def hubs(self, k: int = 10) -> list[Node]:
        return sorted(self.nodes.values(), key=lambda n: (-n.degree, n.title))[:k]

    def shortest_path(self, a: str, b: str) -> list[str]:
        if a not in self.nodes or b not in self.nodes:
            return []
        prev, frontier = {a: None}, [a]
        while frontier:
            nxt = []
            for x in frontier:
                for y in self.adj.get(x, []):
                    if y not in prev:
                        prev[y] = x
                        if y == b:
                            path = [b]
                            while prev[path[-1]] is not None:
                                path.append(prev[path[-1]])
                            return path[::-1]
                        nxt.append(y)
            frontier = nxt
        return [a] if a == b else []

    def graph_json(self) -> dict:
        return {"nodes": [{"id": n.id, "title": n.title, "type": n.type, "degree": n.degree}
                          for n in self.nodes.values()],
                "edges": [[a, b] for a, b in self.edges],
                "mode": data.MODE, "warnings": self.warnings}


def summary(v: Vault) -> str:
    out = [f"JARVIS index · mode: {data.MODE.upper()} · company: {data.COMPANY}",
           "Roots: " + "; ".join(str(r) for r in data.vault_roots()), ""]
    counts = Counter(n.type for n in v.nodes.values())
    out.append(f"{len(v.nodes)} nodes, {len(v.edges)} edges")
    out += [f"  {t:<10} {c:>4}" for t, c in counts.most_common()]
    out += ["", "Top 10 hubs:"]
    out += [f"  {i + 1:>2}. {n.title:<34} {n.type:<9} {n.degree} links"
            for i, n in enumerate(v.hubs(10))]
    if v.unresolved:
        out += ["", f"Unresolved links: {sum(v.unresolved.values())} "
                f"(e.g. {', '.join(t for t, _ in v.unresolved.most_common(5))})"]
    if v.skipped:
        out += ["", f"Skipped {len(v.skipped)} files:"] + [f"  {p}: {r}" for p, r in v.skipped[:10]]
    out += [f"! {w}" for w in v.warnings]
    return "\n".join(out)


if __name__ == "__main__":
    import time
    t = time.time()
    v = Vault().build()
    print(summary(v))
    print(f"\nIndexed in {(time.time() - t) * 1000:.0f} ms")
