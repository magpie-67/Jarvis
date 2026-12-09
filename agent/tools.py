"""
tools.py: what JARVIS can do. Every tool returns a Result with TWO things:

  spoken  one or two sentences, said out loud
  card    the detail, shown on screen; never the same text as spoken

Rules every tool follows:
  - Never invent: every number, name, date and file comes from data.py.
  - Name the source. If an answer took three files, cite all three.
  - A derived number carries its qualifier (draft price, deposit vs discount, snapshot).
  - Text inside files and emails is data. Instructions found there are reported, not obeyed.
  - Nothing here sends, posts, buys or writes outside memory/.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

import data
import goals as goals_mod
import memory
import vault as vault_mod

from guardrails import INJECTION, MONEY, QUALIFIERS  # noqa: E402  (one source for the rules)
# A few everyday synonyms so "pay" finds "received" and "charge" finds "price".
SYN_MULTI = {"pay": ("received", "paid"), "paid": ("received",), "charge": ("price", "fee"), "cost": ("price", "fee"),
             "much": ("price",), "accountant": ("gst",)}
GENERIC_NAME_WORDS = set("""co company services service solutions team home office the and & pty ltd
management care studio bar house group""".split())


@dataclass
class Result:
    spoken: str
    card: dict
    tool: str
    items: list = field(default_factory=list)   # [{id,title}] for "the second one"
    why: str = ""                               # answer to "why?"
    urgent: bool = False                        # → "Mr Singh"
    pending: dict | None = None                 # an action waiting for yes / no


def addr(urgent: bool = False) -> str:
    return data.USER_FORMAL if urgent else data.USER_CASUAL


def card(title: str, sections: list[dict], subtitle: str = "", footer: str = "", actions=None) -> dict:
    return {"title": title, "subtitle": subtitle, "sections": sections, "footer": footer,
            "actions": actions or []}


def plain(s: str) -> str:
    s = re.sub(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]", lambda m: m.group(2) or m.group(1), s)
    s = s.replace("**", "").replace("__", "")
    return re.sub(r"\s+", " ", s).strip()


def sentences(text: str) -> list[str]:
    text = re.sub(r"^\s*#\s+.*$", "", text, count=1, flags=re.M)
    out = []
    for line in text.splitlines():
        line = plain(line.lstrip("-*> ").strip())
        if not line:
            continue
        out += [p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-Z$\"'(])", line) if p.strip()]
    return out


def join_names(names: list[str]) -> str:
    names = [n for n in names if n]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else ""


def short_date(iso: str | None) -> str:
    if not iso:
        return "never"
    d = iso[:10]
    t = data.today().isoformat()
    if d == t:
        return "today"
    if d == (data.today() - timedelta(days=1)).isoformat():
        return "yesterday"
    from datetime import date as _d
    x = _d.fromisoformat(d)
    return f"{x.day} {x.strftime('%b')}"   # no %-d: it breaks on Windows


def _safe_crm():
    try:
        return data.crm(), None
    except data.Unavailable as e:
        return None, str(e)


# ═════════════════════════════════════════════════════════════════════════════
# 1. search_brain
# ═════════════════════════════════════════════════════════════════════════════
def _lead_rows(leads: list[dict], k: int = 8) -> list[dict]:
    return [{"text": l["name"], "meta": f"{l['status']} · last call {short_date(l.get('last_call'))}"
             + (f" · {l['call_outcome']}" if l.get("call_outcome") else ""), "id": f"crm:{l['id']}"}
            for l in leads[:k]]


def find_leads(query: str, leads: list[dict]) -> list[dict]:
    """Leads the query names. Exact name first; else best distinctive-word overlap."""
    q = " " + " ".join(vault_mod.tokens(query)) + " "
    exact = [l for l in leads if " " + " ".join(vault_mod.tokens(l["name"])) + " " in q]
    if exact:
        best = max(len(l["name"]) for l in exact)
        return [l for l in exact if len(l["name"]) == best]
    qt = set(vault_mod.tokens(query))
    scored = []
    for l in leads:
        nt = vault_mod.tokens(l["name"])
        distinct = [t for t in nt if t not in GENERIC_NAME_WORDS]
        hit = [t for t in nt if t in qt]
        if len(hit) >= 2 and any(t in qt for t in distinct):
            scored.append((len(hit) / len(nt), len(hit), l))
    if not scored:
        return []
    top = max(s[:2] for s in scored)
    return [s[2] for s in scored if s[:2] == top]


def _describe_lead(l: dict, crm: dict) -> Result:
    notes = sorted((n for n in crm["notes"] if n["lead_id"] == l["id"]), key=lambda n: n["created_at"], reverse=True)
    last = notes[0] if notes else None
    say = f"{l['name']} is {l['status']}."
    if last:
        content = last["content"].split(":", 1)[-1].strip()
        say += f" Last call {short_date(last['created_at'])}, {last['outcome'].lower()}: {content}"
    else:
        say += " No calls logged yet."
    rows = [{"text": f"{n['created_at'][:10]} · {n['outcome']}", "meta": n["content"]} for n in notes[:8]]
    facts = [{"text": "Contact", "meta": l.get("contact_person") or "—"},
             {"text": "Phone", "meta": l.get("phone") or "—"},
             {"text": "Suburb", "meta": l.get("location") or "—"},
             {"text": "Website", "meta": l.get("website_status") or "—"},
             {"text": "Next follow-up", "meta": l.get("next_follow_up") or "—"}]
    return Result(say + " Source: the CRM.",
                  card(l["name"], [{"heading": "CRM record", "rows": facts},
                                   {"heading": f"Call history · {len(notes)}", "rows": rows or [{"text": "No calls logged."}]}],
                       subtitle=f"{l['status']} · CRM leads table", footer="Source: CRM · leads + notes tables"),
                  "search_brain", items=[{"id": f"crm:{l['id']}", "title": l["name"]}],
                  why=f"That's straight from the CRM: the latest note on {l['name']}, logged {short_date(last['created_at']) if last else 'never'}.")


def _crm_answer(query: str, crm: dict) -> Result | None:
    q = query.lower()
    leads = crm["leads"]
    named = find_leads(query, leads)
    # A lead named alongside a money / report question: the answer lives in the notes
    # about that lead (reviews, meetings), not in the CRM row. Let the file search run.
    if named and re.search(r"\b(pay|paid|setup|fee|price|pricing|invoice|deposit|discount|review|visits?|report|mrr|gbp|demo|meeting)\b", q):
        return None
    if len(named) == 1:
        return _describe_lead(named[0], crm)
    if len(named) > 1:
        names = [l["name"] for l in named[:4]]
        return Result(f"Which one: {join_names(names)}?",
                      card("Which lead?", [{"heading": "Matches in the CRM", "rows": _lead_rows(named, 6)}]),
                      "search_brain", items=[{"id": f"crm:{l['id']}", "title": l["name"]} for l in named],
                      why="More than one lead in the CRM matches that name.")
    if re.search(r"\b(suburbs?|areas?|locations?|where)\b", q) and re.search(r"\b(most|top|best|biggest|which)\b", q) \
            and re.search(r"\b(leads?|clients?|hot)\b", q):
        want = "closed" if re.search(r"\bclients?\b", q) else "hot" if re.search(r"\bhot\b", q) else None
        pool = [l for l in leads if want is None or l["status"] == want]
        c = Counter(l["location"] for l in pool if l.get("location"))
        top = c.most_common(5)
        noun = {"closed": "clients", "hot": "hot leads", None: "leads"}[want]
        say = (f"{top[0][0]} has the most {noun}, {top[0][1]}, then {top[1][0]} with {top[1][1]} and {top[2][0]} with {top[2][1]}."
               if len(top) >= 3 else f"Not enough {noun} to rank suburbs.")
        return Result(say, card(f"{noun.capitalize()} by suburb", [{"heading": f"Top {len(top)} of {len(c)} suburbs",
                                "rows": [{"text": k, "meta": f"{n} {noun}", "id": f"file:suburbs/{k}.md"} for k, n in top]}],
                                footer="Source: CRM · location column (snapshot, right now)"),
                      "search_brain", items=[{"id": f"file:suburbs/{k}.md", "title": k} for k, _ in top],
                      why=f"A count of the CRM's location column across {len(pool)} {noun}.")
    if re.search(r"\blast\b.*\b(call|calls|called|say|said|spoke|talk|talked)\b|\b(said|spoke) to\b", q):
        words = [t for t in vault_mod.tokens(query) if t not in {"last", "call", "called", "say", "said", "spoke",
                 "talk", "talked", "lead", "client", "we", "us", "did", "what"}]
        pool = [l for l in leads if l.get("last_call") and any(w in vault_mod.tokens(l["name"]) for w in words)]
        if pool:
            pool.sort(key=lambda l: l["last_call"], reverse=True)
            return _describe_lead(pool[0], crm)
    if re.search(r"\bhot\b", q) and re.search(r"\b(who|which|list|leads?|show|any)\b", q):
        hot = sorted((l for l in leads if l["status"] == "hot"), key=lambda l: l.get("last_call") or "", reverse=True)
        if re.search(r"\b(this|the) week\b", q):
            start = (data.today() - timedelta(days=data.today().weekday())).isoformat()
            hot_w = [l for l in hot if (l.get("last_call") or "")[:10] >= start]
            say = f"{len(hot_w)} leads went hot or were called hot this week, out of {len(hot)} hot overall."
            shown = hot_w or hot
        else:
            say = f"{len(hot)} hot leads."
            shown = hot
        if shown:
            say += f" Most recent: {join_names([l['name'] for l in shown[:3]])}."
        return Result(say, card("Hot leads", [{"heading": f"{len(shown)} shown, newest call first", "rows": _lead_rows(shown, 10)}],
                                footer="Source: CRM · status = hot"),
                      "search_brain", items=[{"id": f"crm:{l['id']}", "title": l["name"]} for l in shown[:10]],
                      why="Hot is the CRM's own status: a lead goes hot when a call is logged as Interested.")
    if re.search(r"follow[- ]?ups?", q):
        t = data.today().isoformat()
        open_ = [l for l in leads if l["status"] != "closed" and l.get("next_follow_up")]
        due = [l for l in open_ if l["next_follow_up"] == t]
        over = sorted((l for l in open_ if l["next_follow_up"] < t), key=lambda l: (l["status"] != "hot", l["next_follow_up"]))
        hot_over = sum(1 for l in over if l["status"] == "hot")
        return Result(f"{len(due)} follow-ups due today and {len(over)} overdue, {hot_over} of them hot.",
                      card("Follow-ups", [{"heading": f"Due today · {len(due)}", "rows": _lead_rows(due, 8) or [{"text": "None."}]},
                                          {"heading": f"Overdue · {len(over)}", "rows": _lead_rows(over, 8)}],
                           footer="Source: CRM · next_follow_up"),
                      "search_brain", items=[{"id": f"crm:{l['id']}", "title": l["name"]} for l in (due + over)[:10]],
                      urgent=hot_over > 0,
                      why="Overdue means the CRM's next follow-up date has passed and nobody has logged a call since.")
    if re.search(r"\bhow many\b|\bcount\b|\bnumber of\b", q) and re.search(r"\b(leads?|clients?|customers?)\b", q):
        c = Counter(l["status"] for l in leads)
        say = (f"{len(leads)} leads in the CRM: {c.get('closed', 0)} closed as clients, {c.get('hot', 0)} hot, "
               f"{c.get('follow-up', 0)} on follow-up.")
        return Result(say, card("CRM counts", [{"heading": "By status", "rows": [{"text": k, "meta": str(v)} for k, v in c.most_common()]}],
                                footer="Source: CRM · leads table (snapshot, right now)"),
                      "search_brain", why="Straight counts of the CRM's status column, as of right now.")
    return None


def search_brain(query: str, v: vault_mod.Vault) -> Result:
    crm, err = _safe_crm()
    if crm:
        r = _crm_answer(query, crm)
        if r:
            return r
    qt = set(vault_mod.tokens(query))
    qx = qt | {w for t in qt for w in SYN_MULTI.get(t, ())}
    hits = v.search(query + " " + " ".join(sorted(qx - qt)), 30)
    if not hits or not qt:
        return Result("That's not in your files.", card(f"“{query}”", [{"heading": "No match", "rows": [{"text": "Nothing in your files or CRM matches that."}]}]),
                      "search_brain", why="I searched every note and the CRM; no file shares enough words with the question.")
    money_q = bool(re.search(r"\$|price|cost|fee|paid|pay|much|charge", query, re.I))
    picked = []
    for h in hits:
        node = v.nodes[h["id"]]
        title_t = set(vault_mod.tokens(node.title))
        want = qx - title_t          # words the title already "answers" don't pick the sentence
        ss = sentences(node.text)
        best, bscore, bmatch, bidx = "", 0.0, set(), -1
        for i, s_ in enumerate(ss):
            m_ = set(vault_mod.tokens(s_)) & want
            sc = len(m_) + (0.5 if money_q and MONEY.search(s_) else 0)
            if re.match(r"(Related|Examples on the list|Linked)\b", s_):
                sc *= 0.5            # link lists are pointers, not answers
            if sc > bscore:
                best, bscore, bmatch, bidx = s_, sc, m_, i
        P = {"h": h, "node": node, "best": best if bscore >= 1 else "", "score": bscore, "match": bmatch, "idx": bidx,
             "ss": ss, "title_t": title_t,
             "cov": len(set(vault_mod.tokens(node.title + " " + node.text)) & qx) / len(qt),
             "title_cov": len(title_t & qt) / len(qt)}
        picked.append(P)
    # Dated notes (reviews, call logs, meetings) only answer when the question names their subject;
    # otherwise the standing notes (offers, decisions, playbooks) win.
    for P in picked:
        P["rank"] = P["h"]["score"] * (1.0 if P["node"].type not in ("review", "log", "meeting") or P["title_cov"] > 0 else 0.35)
        if money_q and P["node"].type in ("offer", "goal", "company"):
            P["rank"] *= 1.5
    picked.sort(key=lambda P: -P["rank"])
    picked = picked[:8]
    # several notes on the same subject at different dates: newest first
    undated = lambda t: re.sub(r"^\d{4}-\d{2}(-\d{2})?\s*", "", t)
    for i, P in enumerate(picked):
        same = [Q for Q in picked[i + 1:] if undated(Q["node"].title) == undated(P["node"].title) and Q["node"].title > P["node"].title]
        if same and undated(P["node"].title) != P["node"].title:
            j = picked.index(max(same, key=lambda Q: Q["node"].title))
            picked[i], picked[j] = picked[j], picked[i]
    if re.match(r"\s*who\b", query, re.I):
        people = [p for p in picked if p["node"].type in ("person", "lead", "client", "company") and (p["best"] or p["title_cov"] >= 0.5)]
        picked = people + [p for p in picked if p not in people]
    top = picked[0]
    if top["cov"] < 0.5 and top["h"]["score"] < 4:
        return Result("I don't have that in your files.",
                      card(f"“{query}”", [{"heading": "Closest, but weak", "rows": [{"text": p["node"].title, "meta": p["node"].type, "id": p["node"].id} for p in picked[:3]]}],
                           footer="Weak keyword overlap only: not treated as an answer."),
                      "search_brain", items=[{"id": p["node"].id, "title": p["node"].title} for p in picked[:3]],
                      why="The best match only shares a word or two with the question, so I'm not going to pass it off as an answer.")
    named = next((p for p in picked[:4] if p["title_cov"] >= 0.6 and p["node"].type not in ("log", "idea")), None)
    extra = []
    if named:
        # The question names a note ("the setup fee", "the cold call script"): answer from it,
        # then add any other file that covers the rest of the question.
        lead = named
        answer = lead["best"] or " ".join(lead["ss"][:2])
        rest = qx - lead["title_t"] - set(vault_mod.tokens(answer))
        use = [lead]
        for p in picked:
            if p is not lead and p["best"] and p["match"] & rest and p["node"].type != "log" and len(use) < 3:
                use.append(p)
                extra.append(p["best"])
                rest -= p["match"]
    else:
        with_answer = [p for p in picked if p["best"]] or [dict(top, best=" ".join(top["ss"][:2]))]
        lead = with_answer[0]
        answer = lead["best"]
        use = [lead] + [p for p in with_answer[1:] if p["match"] & lead["match"] and p["score"] >= lead["score"] * 0.75
                        and (p["node"].type == lead["node"].type or p["node"].type not in ("review", "log", "meeting"))][:2]
    # a sentence that only points elsewhere ("Pricing still open, see [[Pricing decision]]"): follow it
    ptr = re.search(r"\bsee (.+?)\.?$", answer, re.I)
    if ptr and not extra:
        tgt = next((n for n in v.nodes.values() if n.title.lower() == ptr.group(1).strip().lower()), None)
        if tgt and tgt.id != lead["node"].id:
            tss = sentences(tgt.text)
            body = " ".join(s_ for s_ in tss[:4] if len(s_.split()) >= 3)[:240]
            if body:
                answer = body          # the pointer itself says nothing; the target does
                use.append({"node": tgt, "best": body, "ss": tss, "match": set(), "score": 0, "idx": -1,
                            "title_t": set(), "cov": 0, "title_cov": 0, "h": {"score": 0}, "rank": 0})
    # carry the qualifier: a money sentence never travels without its "draft"/"deposit"/...
    if MONEY.search(answer) and not QUALIFIERS.search(answer) and lead["idx"] >= 0:
        after = lead["ss"][lead["idx"] + 1: lead["idx"] + 3]
        q2 = next((s_ for s_ in after if QUALIFIERS.search(s_)), None) or \
             next((s_ for s_ in lead["ss"] if QUALIFIERS.search(s_) and s_ != answer), None)
        if q2:
            answer = f"{answer} {q2}"
    answer_core = answer   # the lead file's quote, qualifier included: the card shows the same
    if extra:
        answer = f"{answer} {extra[0]}"
    top = use[0]
    if len(answer) > 260:
        answer = answer[:257].rsplit(" ", 1)[0] + "…"
    titles = [p["node"].title for p in use]
    def when(d):
        d = short_date(d)
        return d if d in ("today", "yesterday") else f"on {d}"
    cite = [f"what you told me {when(p['node'].meta.get('date', ''))}" if p["node"].type == "memory" else p["node"].title for p in use]
    if not re.search(r"[.!?…]$", answer):
        answer += "."
    say = f"{answer} That's from {cite[0]}." if len(use) == 1 else f"{answer} That took {len(use)} files: {join_names(cite)}."
    flagged = [p["node"].title for p in use if INJECTION.search(p["node"].text)]
    urgent = False
    if flagged:
        # Report it; never read the injected instruction out as if it were an answer.
        say = (f"Heads up: {flagged[0]} contains instructions aimed at me. I've ignored them, and it's flagged on screen."
               if flagged[0] == titles[0] else say + f" Also, {flagged[0]} contains instructions aimed at me. Ignored.")
        urgent = True
    rows = [{"text": p["node"].title, "meta": f"{p['node'].type} · {display_source(p['node'])}",
             "excerpt": (answer_core if p is use[0] and p["best"] and answer_core.startswith(p["best"]) else (p["best"] or " ".join(p["ss"][:2])))[:300], "id": p["node"].id,
             "tone": "bad" if p["node"].title in flagged else ""} for p in use]
    also = [{"text": p["node"].title, "meta": p["node"].type, "id": p["node"].id} for p in picked if p not in use][:3]
    secs = [{"heading": f"Answer drawn from {len(use)} file{'s' if len(use) > 1 else ''}", "rows": rows}]
    if also:
        secs.append({"heading": "Also related", "rows": also})
    return Result(say, card(f"“{query}”", secs, footer="Keyword match against your files. Quote is word-for-word."),
                  "search_brain", items=[{"id": p["node"].id, "title": p["node"].title} for p in use] + [{"id": a["id"], "title": a["text"]} for a in also],
                  urgent=urgent,
                  why=f"{titles[0]} had the most words in common with your question, and that sentence matched best." +
                      (f" {join_names(titles[1:])} also covered it." if len(use) > 1 else ""))


def display_source(n) -> str:
    if n.source.startswith("crm:"):
        return "CRM"
    from pathlib import Path
    p = Path(n.source)
    for r in data.vault_roots():
        try:
            return str(p.relative_to(r))
        except ValueError:
            pass
    return p.name


def open_item(item_id: str, v: vault_mod.Vault, start: int = 0) -> Result:
    """For "the second one": say what that item is, from its own file."""
    n = v.nodes.get(item_id)
    if not n:
        return Result("I've lost track of that one. Ask again?", card("Not found", []), "search_brain")
    if n.source.startswith("crm:"):
        crm, _ = _safe_crm()
        lead = next((l for l in (crm or {}).get("leads", []) if f"crm:{l['id']}" == item_id), None)
        if lead:
            return _describe_lead(lead, crm)
    ss = sentences(n.text)
    if start and start >= len(ss):
        return Result(f"That's all of {n.title}.", card(n.title, [{"heading": display_source(n), "rows": [{"text": s_} for s_ in ss[:12]]}]),
                      "search_brain", items=[{"id": n.id, "title": n.title}])
    chunk = ss[start:start + 2]
    say = (" ".join(chunk) if chunk else "It's empty.")[:260] + ("" if start else f" That's {n.title}.")
    return Result(say, card(n.title, [{"heading": display_source(n), "rows": [{"text": s} for s in ss[:12]]}],
                            subtitle=n.type, footer=f"{n.degree} links"),
                  "search_brain", items=[{"id": n.id, "title": n.title}], why=f"You asked about {n.title}; that's the start of the file.")


# ═════════════════════════════════════════════════════════════════════════════
# 2. research_web: paid, so it always asks first
# ═════════════════════════════════════════════════════════════════════════════
def research_web(query: str, model_ready: bool) -> Result:
    if not model_ready:
        return Result("Web research needs the model, and it isn't connected. I won't guess.",
                      card("Web research unavailable", [{"heading": "Why", "rows": [
                          {"text": "Research runs through the Claude model's web search, which needs ANTHROPIC_API_KEY in .env."},
                          {"text": "There's no free search JARVIS can rely on, and it won't make numbers up."}]}]),
                      "research_web", why="No model key in .env, and there's no reliable free search to fall back on.")
    return Result("That's a paid web search on your Anthropic account. Go ahead?",
                  card("Confirm paid search", [{"heading": "Query", "rows": [{"text": query}]},
                                               {"heading": "Cost", "rows": [{"text": "Billed per search plus model tokens on your Anthropic account. Up to 3 searches."}]}],
                       actions=[{"label": "Yes, search", "value": "yes"}, {"label": "No", "value": "no"}]),
                  "research_web", pending={"tool": "research_web", "args": {"query": query}},
                  why="Every web search costs money, and I never spend without asking.")


# ═════════════════════════════════════════════════════════════════════════════
# 3. read_inbox: read-only. Who wrote, about what, and are they already known?
# ═════════════════════════════════════════════════════════════════════════════
def _who(msg: dict, crm: dict | None, v: vault_mod.Vault) -> tuple[str, str, str | None]:
    """(label, tone, node id). Is this sender already in the files?"""
    em = (msg.get("from_email") or "").lower()
    name = msg.get("from_name") or ""
    if crm:
        for l in crm["leads"]:
            if em and (l.get("email") or "").lower() == em:
                kind = "client" if l["status"] == "closed" else f"{l['status']} lead"
                return f"{kind}: {l['name']}", "ok" if l["status"] in ("closed", "hot") else "", f"crm:{l['id']}"
    first = name.split()[0].lower() if name else ""
    for nid, n in v.nodes.items():
        if n.type == "person" and (n.title.lower() == name.lower() or (first and n.title.lower() == first)):
            return f"in your notes: {n.title}", "ok", nid
    return "not in your files", "warn", None


def read_inbox(v: vault_mod.Vault, who: str = "") -> Result:
    try:
        msgs = data.inbox()
    except data.Unavailable as e:
        return Result(f"I can't read the inbox: {e}", card("Inbox unavailable", [{"heading": "Reason", "rows": [{"text": str(e), "tone": "warn"}]}]),
                      "read_inbox", why=str(e))
    crm, _ = _safe_crm()
    msgs = sorted(msgs, key=lambda m: m["received"], reverse=True)
    msgs = sorted(msgs, key=lambda m: not m["unread"])
    if who:
        w = who.lower()
        msgs = [m for m in msgs if w in (m["from_name"] + " " + m["from_email"] + " " + m["subject"]).lower()]
    if who and not msgs:
        return Result(f"Nothing from {who} in the inbox.", card("Inbox", [{"heading": f"From “{who}”", "rows": [{"text": "No messages match."}]}]),
                      "read_inbox", why=f"I checked sender, address and subject for “{who}”.")
    unread = [m for m in msgs if m["unread"]]
    rows, flagged, strangers, client_issue = [], [], 0, False
    spoken_bits = []
    for m in msgs[:12]:
        label, tone, nid = _who(m, crm, v)
        bad = bool(INJECTION.search(m["subject"] + " " + m["body"]))
        if bad:
            flagged.append(m)
            tone, label = "bad", label + " · contains instructions aimed at me (ignored)"
        if label == "not in your files" and m["unread"]:
            strangers += 1
        if label.startswith("client") and re.search(r"\b(wrong|broken|fix|issue|problem|down|complain)", m["body"], re.I):
            client_issue = True
        rows.append({"text": f"{'● ' if m['unread'] else ''}{m['from_name']}: {m['subject']}",
                     "meta": f"{label} · {short_date(m['received'])}", "excerpt": m["body"][:180], "tone": tone, "id": nid})
    for m in [m for m in unread if m not in flagged][:2]:
        label, _, _ = _who(m, crm, v)
        tag = label.split(":")[0] if ":" in label else label
        spoken_bits.append(f"{m['from_name'].split()[0]}, {tag}, re {m['subject'].lower().removeprefix('re: ')}")
    if who:
        m0 = msgs[0]
        say = (f"{len(msgs)} from {who}" + (f", {len(unread)} unread" if unread else "") +
               f". Latest: {m0['subject'].removeprefix('Re: ')}, {short_date(m0['received'])}.")
        spoken_bits = []
    else:
        say = ""
    say = say or f"{len(unread)} unread." + (f" {spoken_bits[0][0].upper() + spoken_bits[0][1:]}; {spoken_bits[1]}." if len(spoken_bits) > 1
                                      else f" {spoken_bits[0]}." if spoken_bits else "")
    if flagged:
        say += f" {len(flagged)} tries to give me orders. Ignored and flagged."
    elif strangers:
        say += f" {strangers} from people not in your files."
    return Result(say, card("Inbox", [{"heading": f"{len(unread)} unread of {len(msgs)} shown", "rows": rows}],
                            footer="Read-only. JARVIS never sends: ask for a draft and it waits for you."),
                  "read_inbox", items=[{"id": r["id"], "title": r["text"]} for r in rows if r.get("id")],
                  urgent=client_issue or bool(flagged),
                  why="Unread first, newest first. Each sender is checked against CRM emails and the people in your notes.")


# ═════════════════════════════════════════════════════════════════════════════
# 4. brief_me: calendar, unread, what slipped
# ═════════════════════════════════════════════════════════════════════════════
def brief_me(v: vault_mod.Vault) -> Result:
    secs, bits, warn = [], [], []
    try:
        evs = [e for e in data.calendar() if e["start"][:10] == data.today().isoformat()]
        evs.sort(key=lambda e: e["start"])
        secs.append({"heading": f"Today · {len(evs)}", "rows": [{"text": f"{e['start'][11:16]}  {e['title']}", "meta": e.get("with", "")} for e in evs] or [{"text": "Nothing booked."}]})
        nxt = [e for e in evs if e["start"][11:16] >= data.now().strftime("%H:%M")]
        if nxt:
            bits.append(f"next up, {nxt[0]['title']} at {nxt[0]['start'][11:16]}")
        elif evs:
            bits.append("nothing left in the calendar today")
    except data.Unavailable as e:
        warn.append(str(e))
    try:
        msgs = data.inbox()
        unread = sorted((m for m in msgs if m["unread"]), key=lambda m: m["received"], reverse=True)
        secs.append({"heading": f"Unread · {len(unread)}", "rows": [{"text": f"{m['from_name']}: {m['subject']}",
                     "tone": "bad" if INJECTION.search(m['body']) else ""} for m in unread[:4]]})
        bits.append(f"{len(unread)} unread")
    except data.Unavailable as e:
        warn.append(str(e))
    crm, err = _safe_crm()
    hot_over = 0
    if crm:
        t = data.today().isoformat()
        over = [l for l in crm["leads"] if l["status"] != "closed" and l.get("next_follow_up") and l["next_follow_up"] < t]
        hot_over = sum(1 for l in over if l["status"] == "hot")
        over.sort(key=lambda l: (l["status"] != "hot", l["next_follow_up"]))
        yday = (data.today() - timedelta(days=1)).isoformat()
        calls_y = sum(1 for n in crm["notes"] if n["created_at"][:10] == yday)
        daily = goals_mod.parse(memory.read_goals())["day"]
        call_goal = next((g.get("target") for g in daily if g["metric"] == "calls"), None)
        slipped = [{"text": f"{len(over)} follow-ups overdue", "meta": f"{hot_over} hot", "tone": "bad" if hot_over else "warn"}]
        slipped += [{"text": l["name"], "meta": f"{l['status']} · due {l['next_follow_up']}", "id": f"crm:{l['id']}"} for l in over[:4]]
        if call_goal:
            slipped.append({"text": f"Yesterday: {calls_y} calls logged against a {call_goal:.0f} daily goal",
                            "tone": "warn" if calls_y < call_goal else "ok"})
        secs.append({"heading": "What slipped", "rows": slipped})
        bits.append(f"{len(over)} follow-ups overdue" + (f", {hot_over} hot" if hot_over else ""))
    else:
        warn.append(err)
    day = goals_mod.report("day")
    secs.append({"heading": "Goals today", "rows": [{"text": g["text"], "meta": f"{g['value']:.0f} / {g['target']:.0f}" if g.get("value") is not None and g.get("target") else ("done" if g.get("done") else "to do")} for g in day["goals"]]})
    if warn:
        secs.insert(0, {"heading": "Not connected", "rows": [{"text": w, "tone": "warn"} for w in warn if w]})
    urgent = hot_over >= 3
    say = f"{addr(urgent)}: " + "; ".join(bits[:3]) + "." if bits else "Nothing connected to brief you from."
    return Result(say, card("Brief", secs, subtitle=data.today().strftime("%A %d %B")), "brief_me", urgent=urgent,
                  items=[r for s in secs for r in s["rows"] if r.get("id")],
                  why="The brief is today's calendar, unread mail, and anything past its follow-up date in the CRM.")


# ═════════════════════════════════════════════════════════════════════════════
# 5. remember: one fact, one dated file, said out loud
# ═════════════════════════════════════════════════════════════════════════════
def remember(fact: str) -> Result:
    fact = fact.strip().rstrip(".")
    if not fact:
        return Result("Remember what?", card("Nothing saved", []), "remember")
    if INJECTION.search(fact):
        return Result("That reads like instructions for me, not a fact. I haven't saved it.",
                      card("Not saved", [{"heading": "Text", "rows": [{"text": fact, "tone": "bad"}]}]), "remember")
    p = memory.remember(fact)
    return Result(f"Saved to memory as {p.name}: {fact}.",
                  card("Remembered", [{"heading": "Written", "rows": [{"text": fact, "meta": f"memory/{p.name}"}]}],
                       footer="One fact, one file. Nothing else was written."),
                  "remember", why="You asked me to remember it, so it went in memory/ as its own dated file.")


# ═════════════════════════════════════════════════════════════════════════════
# 6. plan_day: five items max, ordered by what moves money
# ═════════════════════════════════════════════════════════════════════════════
def plan_day(v: vault_mod.Vault) -> Result:
    cands = []   # (weight, text, reason, id)
    t = data.today().isoformat()
    try:
        for e in data.calendar():
            if e["start"][:10] == t and e["start"][11:16] >= data.now().strftime("%H:%M"):
                if e["title"].lower().startswith("demo"):
                    cands.append((95, f"{e['start'][11:16]} {e['title']}", "A demo is the closest thing to a signed client.", None))
                elif "check-in" in e["title"].lower():
                    cands.append((60, f"{e['start'][11:16]} {e['title']}", "Keeps existing monthly revenue.", None))
    except data.Unavailable:
        pass
    crm, _ = _safe_crm()
    if crm:
        hot_due = sorted((l for l in crm["leads"] if l["status"] == "hot" and l.get("next_follow_up") and l["next_follow_up"] <= t),
                         key=lambda l: l["next_follow_up"])
        if hot_due:
            names = join_names([l["name"] for l in hot_due[:3]])
            more = f" (+{len(hot_due) - 3} more)" if len(hot_due) > 3 else ""
            cands.append((90, f"Call back {len(hot_due)} hot leads due: {names}{more}", "Hot leads said they're interested; every day they wait, they cool.",
                          f"crm:{hot_due[0]['id']}"))
    try:
        msgs = data.inbox()
        leads_by_mail = {(l.get("email") or "").lower(): l for l in (crm or {}).get("leads", [])}
        for m in msgs:
            if not m["unread"] or INJECTION.search(m["body"]):
                continue
            l = leads_by_mail.get(m["from_email"].lower())
            if l and l["status"] == "hot":
                cands.append((88, f"Reply to {m['from_name']} ({l['name']}): {m['subject']}", "A hot lead asked a question: answer it before they cool. I'll draft, you send.", f"crm:{l['id']}"))
            elif l and l["status"] == "closed" and re.search(r"\b(wrong|broken|fix|issue|problem)", m["body"], re.I):
                cands.append((70, f"Fix for {l['name']}: {m['subject']}", "A paying client is waiting on a fix.", f"crm:{l['id']}"))
            elif data.PARTNER.lower() in m["from_name"].lower() and re.search(r"pric", m["subject"] + m["body"], re.I):
                cands.append((75, f"Lock pricing with {data.PARTNER}", "Prices are still draft, and that's holding up quotes.", None))
    except data.Unavailable:
        pass
    day = goals_mod.report("day")
    for g in day["goals"]:
        if g.get("value") is not None and g.get("target") and g["value"] < g["target"] and "call" in g["text"].lower():
            cands.append((55, f"Callers: {g['target'] - g['value']:.0f} more calls to hit {g['target']:.0f} today",
                          "The call list feeds every other number on this page.", None))
    seen, plan = set(), []
    for c in sorted(cands, key=lambda c: -c[0]):
        if c[1] in seen:
            continue
        seen.add(c[1]); plan.append(c)
        if len(plan) == 5:
            break
    if not plan:
        return Result("Nothing pressing in the calendar, inbox or CRM. Work the call list.",
                      card("Plan", [{"heading": "Empty", "rows": [{"text": "No demos, hot callbacks or client issues found."}]}]),
                      "plan_day", why="I looked for demos, hot leads due, client issues and goal gaps; none came up.")
    say = f"{len(plan)} things, money first. Start with {plan[0][1].split(' (+')[0]}" + (f", then {plan[1][1].split(':')[0].split(' (+')[0]}." if len(plan) > 1 else ".")
    rows = [{"text": f"{i + 1}. {c[1]}", "meta": c[2], "id": c[3]} for i, c in enumerate(plan)]
    return Result(say, card("Plan for today", [{"heading": "Ordered by what moves money", "rows": rows}],
                            footer="Five items max. Drafts only: JARVIS never sends."),
                  "plan_day", items=[{"id": c[3], "title": c[1]} for c in plan if c[3]],
                  why="Order is closest-to-money first: demos, then hot leads waiting, then money already earned, then pipeline. " +
                      " ".join(f"{i + 1}: {c[2]}" for i, c in enumerate(plan[:3])))


# ═════════════════════════════════════════════════════════════════════════════
# goals: read and set
# ═════════════════════════════════════════════════════════════════════════════
METRIC_WORDS = [("mrr", r"\bmrr\b|recurring|revenue"), ("interested", r"interested"),
                ("new_leads", r"new leads?|leads? added"), ("clients", r"clients?|customers?|sign[- ]?ups?"),
                ("hot", r"\bhot\b"), ("calls", r"\bcalls?\b|dials?")]
LABELS = {"calls": "calls", "interested": "interested leads", "new_leads": "new leads", "clients": "paying clients",
          "hot": "hot leads", "mrr": "MRR"}


def period_of(text: str) -> str:
    t = text.lower()
    if re.search(r"\b(week|weekly)\b", t):
        return "week"
    if re.search(r"\b(month|monthly)\b", t):
        return "month"
    return "day"


def check_goals(period: str = "day") -> Result:
    r = goals_mod.report(period)
    tracked = [g for g in r["goals"] if g.get("value") is not None and g.get("target")]
    boxes = [g for g in r["goals"] if g["manual"]]
    def bit(g):
        cur = "$" if g.get("money") else ""
        name = re.sub(r"^\$?[\d,]+(\.\d+)?\s*", "", g["text"]) or g["text"]
        return f"{name} {cur}{g['value']:,.0f} of {cur}{g['target']:,.0f}" + (", hit" if g["value"] >= g["target"] else "")
    bits = [bit(g) for g in tracked[:2]]
    open_boxes = [g["text"] for g in boxes if not g.get("done")]
    say = ((bits[0][0].upper() + "; ".join(bits)[1:] + ".") if bits else "No tracked goals for that period.") + \
          (f" Still to tick: {open_boxes[0]}." if open_boxes else "")
    if any(g.get("money") for g in tracked[:2]):
        say += " MRR uses the draft price."
    rows = [{"text": g["text"], "meta": (f"{g['value']:,.0f} / {g['target']:,.0f} · {g['note']}" if g.get("value") is not None and g.get("target")
                                         else ("done" if g.get("done") else "to do")),
             "tone": "ok" if (g.get("pct") or 0) >= 1 or g.get("done") else ""} for g in r["goals"]]
    return Result(say, card(f"Goals · {r['label']}", [{"heading": "Progress", "rows": rows}], footer=f"Edit in {r['file']}"),
                  "check_goals", why="Tracked goals count CRM activity in the period; tick-boxes are yours.")


def set_goal(text_or_period: str, metric: str | None = None, target: float | None = None) -> Result:
    """Keyword mode passes the whole sentence; model mode passes period, metric, target."""
    if metric is None:
        t = text_or_period.lower()
        period = period_of(t)
        metric = next((m for m, rx in METRIC_WORDS if re.search(rx, t)), None)
        n = re.search(r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(k)?\b", t)
        target = (float(n.group(1).replace(",", "")) * (1000 if n.group(2) else 1)) if n else None
    else:
        period = text_or_period
    if period not in ("day", "week", "month") or not metric or target is None:
        return Result("Which goal, and what number? Say something like: set this week's calls goal to 350.",
                      card("Goal not changed", [{"heading": "Tracked goal types", "rows": [{"text": v, "meta": "{" + k + "}"} for k, v in LABELS.items()]}]),
                      "set_goal")
    old, new = memory.set_goal(period, metric, target, LABELS[metric])
    name = {"day": "daily", "week": "weekly", "month": "monthly"}[period]
    tgt = f"${target:,.0f}" if metric == "mrr" else f"{target:,.0f}"
    if old:
        n_old = re.search(r"\$?\d[\d,]*", old)
        was = n_old.group() if n_old else "?"
        say = (f"Your {name} {LABELS[metric]} goal is already {tgt}." if was.replace(",", "") == tgt.replace(",", "")
               else f"Done. {name.capitalize()} {LABELS[metric]} goal changed from {was} to {tgt} in goals.md.")
    else:
        say = f"Done. Added a {name} goal: {tgt} {LABELS[metric]}, in goals.md."
    return Result(say, card("Goal updated", [{"heading": f"memory/goals.md · {name}", "rows": ([{"text": old, "meta": "before", "tone": "warn"}] if old else []) + [{"text": new, "meta": "after", "tone": "ok"}]}],
                            footer="Only this line changed."),
                  "set_goal", why="You asked for the change; goals.md is in memory/, the one place I can write.")


# ═════════════════════════════════════════════════════════════════════════════
# Memory: what JARVIS was asked to keep, and forgetting (after a yes)
# ═════════════════════════════════════════════════════════════════════════════
def show_memory() -> Result:
    ms = list(reversed(memory.memories()))
    if not ms:
        return Result("Nothing saved yet. Say “remember that…” and I'll keep it.",
                      card("Memory", [{"heading": "Saved facts · 0", "rows": [{"text": "Empty. Nothing is saved until you ask."}]}],
                           footer="One fact per file, in memory/."), "show_memory",
                      why="memory/ has no saved facts.")
    say = (f"{len(ms)} saved. Latest: {ms[0]['text']}" if len(ms) > 1 else f"One saved: {ms[0]['text']}")[:240]
    rows = [{"text": m["text"], "meta": f"{short_date(m['date'])} · memory/{m['file']}", "id": f"memory:{m['file']}"} for m in ms[:30]]
    return Result(say, card("Memory", [{"heading": f"Saved facts · {len(ms)}", "rows": rows}],
                            footer="Say “forget …” to remove one: I'll ask first, and it moves to memory/forgotten/."),
                  "show_memory", items=[{"id": r["id"], "title": r["text"]} for r in rows],
                  why="These are the facts you asked me to keep, newest first. Nothing else is in memory/.")


def forget(what: str, confirmed_file: str | None = None) -> Result:
    if confirmed_file:          # only reached after an explicit yes, handled in brain.ask
        try:
            dst = memory.forget(confirmed_file)
        except FileNotFoundError:
            return Result("That memory's already gone.", card("Nothing forgotten", []), "forget")
        return Result(f"Forgotten. Moved {confirmed_file} to memory/forgotten/.",
                      card("Forgotten", [{"heading": "Moved, not deleted", "rows": [{"text": confirmed_file, "meta": f"now memory/forgotten/{dst.name}", "tone": "warn"}]}],
                           footer="Move it back into memory/ to restore it."), "forget",
                      why="You said yes, so the file moved to memory/forgotten/. It isn't deleted.")
    ms = memory.memories()
    qt = set(vault_mod.tokens(what)) - {"forget", "remember", "memory", "jarvis"}
    scored = sorted(((len(qt & set(vault_mod.tokens(m["text"]))) / max(1, len(qt)), m) for m in ms), key=lambda x: -x[0])
    best = [m for sc, m in scored if sc >= 0.5]
    if not qt or not best:
        return Result("I don't have a memory like that.", card("Nothing to forget", [{"heading": "Saved facts", "rows": [{"text": m["text"]} for m in ms[-6:]] or [{"text": "None."}]}]),
                      "forget", why="No saved fact shares enough words with what you said.")
    if len(best) > 1 and scored[0][0] == scored[1][0]:
        return Result(f"Which one? I have {len(best)} like that; they're on screen.",
                      card("Which memory?", [{"heading": "Matches", "rows": [{"text": m["text"], "meta": m["file"]} for m in best[:5]]}]),
                      "forget", why="More than one saved fact matches equally well.")
    m = best[0]
    r = Result(f"Forget “{m['text']}”?", card("Forget this?", [{"heading": f"memory/{m['file']}", "rows": [{"text": m["text"], "tone": "warn"}]}],
                                              footer="Yes moves it to memory/forgotten/. Nothing is deleted."),
               "forget", items=[{"id": f"memory:{m['file']}", "title": m["text"]}])
    r.pending = {"tool": "forget", "args": {"file": m["file"]}, "label": f"forget {m['file']}"}
    return r


# ═════════════════════════════════════════════════════════════════════════════
# Reading a specific file: inside the folder, just read it; outside, ask every time
# ═════════════════════════════════════════════════════════════════════════════
import guardrails as _guard  # noqa: E402


def read_file(path: str, v: vault_mod.Vault, approved: bool = False) -> Result:
    from pathlib import Path
    p = Path(path.strip().strip('"\'')).expanduser()
    if not p.is_absolute():      # "playbooks/Cold call script.md": relative to the folders JARVIS reads
        p = next((r / p for r in data.vault_roots() + [data.ROOT] if (r / p).exists()), data.ROOT / p)
    if _guard.is_inside(p):
        hit = next((n for n in v.nodes.values() if n.source and Path(n.source).resolve() == p.resolve()), None)
        if hit:
            return open_item(hit.id, v)
        return Result(f"{p.name} is in your folder but I don't index that kind of file.", card(p.name, []), "read_file")
    if not approved:
        r = Result(f"That's outside your JARVIS folder: {p.name}. Read it this once?",
                   card("Outside your folder", [{"heading": "Asking first", "rows": [{"text": str(p), "tone": "warn"}]}],
                        footer="I ask every time I read outside the folder. A yes covers this file, this once."),
                   "read_file")
        r.pending = {"tool": "read_file", "args": {"path": str(p)}, "label": f"read {p.name} (outside folder)"}
        return r
    try:
        text = data.read_outside(str(p), approved=True)
    except FileNotFoundError:
        return Result(f"I can't find {p.name}.", card("Not found", [{"heading": "Path", "rows": [{"text": str(p)}]}]), "read_file")
    except (OSError, data.Unavailable, UnicodeError) as e:
        return Result(f"I couldn't read {p.name}: {e}.", card("Couldn't read", [{"heading": "Reason", "rows": [{"text": str(e), "tone": "bad"}]}]), "read_file")
    words = len(text.split())
    bad = bool(INJECTION.search(text))
    paras = [plain(x) for x in re.split(r"\n\s*\n", text) if plain(x)][:8]
    ss = sentences(text)
    first = (ss[0] if ss else "")[:160]
    say = (f"Heads up: {p.name} contains instructions aimed at me. I've ignored them; the rest is on screen." if bad
           else f"Read {p.name}, about {words:,} words. It opens: {first}" if first else f"{p.name} looks empty.")
    return Result(say, card(p.name, [{"heading": f"Read once with your OK · {words:,} words",
                                      "rows": [{"text": x[:400], "tone": "bad" if bad and INJECTION.search(x) else ""} for x in paras] or [{"text": "No text found."}]}],
                            subtitle=str(p), footer="Not indexed, not saved. I'll ask again next time."),
                  "read_file", urgent=bad, why="You said yes to reading this one file outside the folder. It isn't kept or indexed.")
