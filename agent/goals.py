"""
goals.py: daily / weekly / monthly goals, tracked against the CRM and calendar.

Goals come from memory/goals.md. Numbers come from the CRM, never invented:
anything that is a snapshot (not "this period") or rests on a draft price says so.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta

import data
import memory

PERIODS = {"day": "Daily", "week": "Weekly", "month": "Monthly"}
LINE = re.compile(r"^\s*[-*]\s+(?:\[( |x|X)\]\s+)?(.+?)\s*$")
METRIC = re.compile(r"\{(\w+)\}")
NUMBER = re.compile(r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(k)?", re.I)


def period_range(period: str, today: date | None = None) -> tuple[date, date, str, str]:
    """(start, end inclusive, key, label)"""
    t = today or data.today()
    if period == "day":
        return t, t, f"day:{t.isoformat()}", t.strftime("%a %d %b").upper()
    if period == "week":
        s = t - timedelta(days=t.weekday())
        e = s + timedelta(days=6)
        wk = t.isocalendar()
        return s, e, f"week:{wk[0]}-W{wk[1]:02d}", f"WEEK {wk[1]} · {s.strftime('%d %b').upper()}–{e.strftime('%d %b').upper()}"
    s = t.replace(day=1)
    e = (s + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return s, e, f"month:{t:%Y-%m}", t.strftime("%B %Y").upper()


def parse(text: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {k: [] for k in PERIODS}
    current = None
    heads = {v.lower(): k for k, v in PERIODS.items()}
    for raw in text.splitlines():
        h = re.match(r"^\s*##\s+(\w+)", raw)
        if h:
            current = heads.get(h.group(1).lower())
            continue
        m = LINE.match(raw)
        if not current or not m:
            continue
        box, body = m.group(1), m.group(2)
        metric = METRIC.search(body)
        label = METRIC.sub("", body).strip()
        g = {"id": hashlib.sha1(f"{current}|{label}".encode()).hexdigest()[:10], "text": label,
             "metric": metric.group(1).lower() if metric else None, "manual": box is not None,
             "fixed_done": (box or "").lower() == "x"}
        if g["metric"]:
            n = NUMBER.search(label)
            g["target"] = (float(n.group(1).replace(",", "")) * (1000 if n.group(2) else 1)) if n else None
        out[current].append(g)
    return out


def _in(iso: str | None, s: date, e: date) -> bool:
    return bool(iso) and s.isoformat() <= iso[:10] <= e.isoformat()


def metrics(crm: dict, s: date, e: date) -> dict[str, tuple[float, str]]:
    """value, qualifier. Qualifier is shown under every number."""
    notes, leads = crm["notes"], crm["leads"]
    clients = sum(1 for l in leads if l["status"] == "closed")
    price = data.PLAN_PRICE_DRAFT
    return {
        "calls": (sum(1 for n in notes if _in(n["created_at"], s, e)), "calls logged in the CRM this period"),
        "interested": (sum(1 for n in notes if n["outcome"] == "Interested" and _in(n["created_at"], s, e)),
                       "calls marked Interested this period"),
        "new_leads": (sum(1 for l in leads if _in(l["created_at"], s, e)), "leads added this period"),
        "hot": (sum(1 for l in leads if l["status"] == "hot"), "hot right now (snapshot, not this period)"),
        "clients": (clients, "closed in CRM right now (snapshot)"),
        "mrr": (clients * price, f"{clients} clients × ${price}/mo DRAFT price, not agreed; not cash received"),
    }


def report(period: str) -> dict:
    if period not in PERIODS:
        period = "day"
    s, e, key, label = period_range(period)
    goals = parse(memory.read_goals())[period]
    done_ids = set(memory.goal_progress().get(key, []))
    warnings: list[str] = []
    try:
        crm = data.crm()
        m = metrics(crm, s, e)
    except data.Unavailable as ex:
        crm, m = None, {}
        warnings.append(str(ex))

    items = []
    for g in goals:
        it = {"id": g["id"], "text": g["text"], "manual": g["manual"]}
        if g["metric"]:
            if g["metric"] not in METRICS_KNOWN:
                it.update(value=None, note=f"unknown metric {{{g['metric']}}}")
            elif g["metric"] in m:
                v, q = m[g["metric"]]
                t = g.get("target")
                it.update(value=v, target=t, note=q, pct=min(1.0, v / t) if t else None,
                          money=g["metric"] == "mrr")
            else:
                it.update(value=None, note="CRM not connected")
        else:
            it["done"] = g["fixed_done"] or g["id"] in done_ids
        items.append(it)

    catchups = []
    try:
        cal = data.calendar(days=(e - data.today()).days + 1) if not data.DEMO else data.calendar()
        for ev in sorted(cal, key=lambda x: x["start"]):
            if _in(ev["start"], s, e):
                catchups.append({"when": ev["start"], "title": ev["title"], "with": ev.get("with", "")})
    except data.Unavailable as ex:
        warnings.append(str(ex))

    follow = {"due": [], "overdue": []}
    if crm:
        today = data.today().isoformat()
        rank = {"hot": 0, "follow-up": 1, "contacted": 2, "new": 3}
        open_leads = [l for l in crm["leads"] if l["status"] != "closed" and l.get("next_follow_up")]
        open_leads.sort(key=lambda l: (rank.get(l["status"], 9), l["next_follow_up"], l["name"]))
        for l in open_leads:
            row = {"id": f"crm:{l['id']}", "name": l["name"], "status": l["status"], "date": l["next_follow_up"]}
            if l["next_follow_up"] < today and period == "day":
                follow["overdue"].append(row)
            elif _in(l["next_follow_up"], max(s, data.today()), e):
                follow["due"].append(row)

    return {"period": period, "label": label, "start": s.isoformat(), "end": e.isoformat(),
            "goals": items, "catchups": catchups, "followups": follow, "warnings": warnings,
            "file": str(memory.goals_file().relative_to(data.ROOT)) if data.ROOT in memory.goals_file().parents else "memory/goals.md"}


METRICS_KNOWN = {"calls", "interested", "new_leads", "hot", "clients", "mrr"}


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(report(sys.argv[1] if len(sys.argv) > 1 else "day"), indent=1)[:3000])
