"""The weekly brief: what your outreach did in the last 7 days and what to change, in plain words, from your own numbers only.

Everything is counted from the messages the app really sent and the replies that really came back. A group (a channel, a sector, a town, a campaign)
is only ranked when at least MIN_GROUP different businesses were reached, so a lucky 2 of 3 never becomes advice. When there is too little to compare,
it says so instead of guessing. It only reads; nothing is sent to anyone but you.
"""
from datetime import datetime, timedelta

from util import now

DAYS = 7
MIN_GROUP = 20            # businesses reached before a group is compared with the rest
MAX_LESSONS = 3
NOT_A_REPLY = ("auto", "bounce", "optout")   # automatic answers, bounces and opt-outs are not interest


def _pct(a: int, b: int) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


def _cohort(conn, start: str, end: str) -> list:
    """One row per (business, message channel, campaign) reached in [start, end): did anyone there answer for real, and was it hot or warm."""
    return [dict(r) for r in conn.execute(
        """SELECT m.lead_id, m.channel, m.campaign_id, COALESCE(c.name, 'Single messages') AS campaign, l.sector, l.town,
                  EXISTS(SELECT 1 FROM messages i WHERE i.lead_id=m.lead_id AND i.direction='in' AND i.grade NOT IN ('auto','bounce','optout') AND i.created_at >= m.sent_at) AS replied,
                  EXISTS(SELECT 1 FROM messages i WHERE i.lead_id=m.lead_id AND i.direction='in' AND i.grade IN ('hot','warm') AND i.created_at >= m.sent_at) AS warm,
                  EXISTS(SELECT 1 FROM messages i WHERE i.lead_id=m.lead_id AND i.direction='in' AND i.grade='optout' AND i.created_at >= m.sent_at) AS optout
           FROM messages m JOIN leads l ON l.id=m.lead_id LEFT JOIN campaigns c ON c.id=m.campaign_id
           WHERE m.direction='out' AND m.status='sent' AND m.sent_at >= ? AND m.sent_at < ?""", (start, end))]


def _totals(rows: list) -> dict:
    leads = {r["lead_id"] for r in rows}
    rep = {r["lead_id"] for r in rows if r["replied"]}
    warm = {r["lead_id"] for r in rows if r["warm"]}
    out = {r["lead_id"] for r in rows if r["optout"]}
    return {"messages": len(rows), "reached": len(leads), "replied": len(rep), "warm": len(warm), "optouts": len(out), "reply_rate": _pct(len(rep), len(leads))}


def _groups(rows: list, key: str) -> list:
    by = {}
    for r in rows:
        name = (r.get(key) or "").strip()
        if name:
            by.setdefault(name, []).append(r)
    out = []
    for name, g in by.items():
        t = _totals(g)
        out.append({"name": name, "reached": t["reached"], "replied": t["replied"], "warm": t["warm"], "reply_rate": t["reply_rate"], "ranked": t["reached"] >= MIN_GROUP})
    out.sort(key=lambda x: (-x["ranked"], -x["reply_rate"], -x["reached"], x["name"]))
    return out


def _moved(conn, start: str, end: str, status: str) -> int:
    return conn.execute("SELECT COUNT(DISTINCT lead_id) FROM events WHERE kind='status' AND ts >= ? AND ts < ? AND detail LIKE ?", (start, end, "% → " + status + "%")).fetchone()[0]


def build(conn, today: datetime = None) -> dict:
    """The brief for the 7 days up to now, with the 7 days before for comparison."""
    end_dt = today or datetime.now()
    start_dt, prev_dt = end_dt - timedelta(days=DAYS), end_dt - timedelta(days=2 * DAYS)
    fmt = lambda d: d.isoformat(sep=" ", timespec="seconds")
    end, start, prev = fmt(end_dt), fmt(start_dt), fmt(prev_dt)
    rows, before = _cohort(conn, start, end), _cohort(conn, prev, start)
    cur, old = _totals(rows), _totals(before)
    failed = [dict(r) for r in conn.execute(
        "SELECT substr(error, 1, 70) AS why, COUNT(*) AS n FROM messages WHERE direction='out' AND status='failed' AND created_at >= ? AND created_at < ? AND error<>'' GROUP BY why ORDER BY n DESC LIMIT 3", (start, end))]
    failed_n = conn.execute("SELECT COUNT(*) FROM messages WHERE direction='out' AND status='failed' AND created_at >= ? AND created_at < ?", (start, end)).fetchone()[0]
    groups = {k: _groups(rows, k) for k in ("channel", "sector", "town", "campaign")}
    lessons = []
    overall = cur["reply_rate"]
    told = set()      # the same businesses seen as a sector and as a campaign are advice once, not twice
    for kind in ("sector", "town", "channel", "campaign"):
        for g in [x for x in groups[kind] if x["ranked"]]:
            if len(lessons) >= MAX_LESSONS:
                break
            if (g["reached"], g["replied"]) in told:
                continue
            if g["replied"] >= 2 and overall > 0 and g["reply_rate"] >= 1.5 * overall:
                told.add((g["reached"], g["replied"]))
                lessons.append({"kind": "more", "group": kind, "name": g["name"],
                                "say": f"{_title(kind, g['name'])}: {g['replied']} of {g['reached']} replied ({g['reply_rate']}%), against {overall}% overall. Send more there."})
            elif g["reached"] >= 2 * MIN_GROUP and overall > 0 and g["reply_rate"] <= overall / 2:
                told.add((g["reached"], g["replied"]))
                lessons.append({"kind": "less", "group": kind, "name": g["name"],
                                "say": f"{_title(kind, g['name'])}: only {g['replied']} of {g['reached']} replied ({g['reply_rate']}%), against {overall}% overall. Change the message or spend the time elsewhere."})
            elif g["reached"] >= 2 * MIN_GROUP and cur["replied"] > 0 and g["replied"] == 0:
                told.add((g["reached"], g["replied"]))
                lessons.append({"kind": "less", "group": kind, "name": g["name"], "say": f"{_title(kind, g['name'])}: nobody replied out of {g['reached']}. Change the message or spend the time elsewhere."})
    if failed_n:
        why = "; ".join(f"{x['n']}× {x['why']}" for x in failed)
        lessons.append({"kind": "trouble", "group": "failed", "name": "", "say": f"{failed_n} message{'s' if failed_n != 1 else ''} failed to send ({why}). Fix the cause in Settings."})
    if cur["reached"] == 0:
        say = "Nothing was sent this week, so there is nothing to compare."
    elif cur["reached"] < MIN_GROUP:
        say = f"Only {cur['reached']} business{'es' if cur['reached'] != 1 else ''} reached this week. Groups are compared from {MIN_GROUP} onwards, so there is no advice on what works yet."
    elif not [x for x in lessons if x["kind"] != "trouble"]:
        say = "Nothing stands out yet: every group is replying about as well as the rest."
    else:
        say = ""
    meetings, won = _moved(conn, start, end, "meeting"), _moved(conn, start, end, "won")
    return {"from": start[:10], "to": end[:10], "this_week": cur, "last_week": old, "meetings": meetings, "won": won, "failed": failed_n,
            "groups": groups, "lessons": lessons, "say": say, "min_group": MIN_GROUP, "made": now()}


def _title(kind: str, name: str) -> str:
    return {"sector": f"{name} businesses", "town": f"{name}", "channel": f"{name}", "campaign": f"Campaign \"{name}\""}[kind]


def as_text(b: dict) -> str:
    """The same brief as a short plain email."""
    c, o = b["this_week"], b["last_week"]
    delta = lambda a, z: ("up " + str(a - z)) if a > z else (("down " + str(z - a)) if a < z else "the same")
    lines = [f"Your week, {b['from']} to {b['to']}", "",
             f"Reached {c['reached']} businesses ({delta(c['reached'], o['reached'])} on last week). {c['replied']} replied ({c['reply_rate']}%), {c['warm']} of them hot or warm. "
             f"{b['meetings']} moved to a meeting, {b['won']} won." + (f" {c['optouts']} asked not to be contacted." if c["optouts"] else "")]
    if b["say"]:
        lines += ["", b["say"]]
    if b["lessons"]:
        lines += ["", "What to do:"] + ["- " + x["say"] for x in b["lessons"]]
    return "\n".join(lines) + "\n"
