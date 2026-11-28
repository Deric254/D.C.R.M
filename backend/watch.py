"""Watch: the heartbeat of the whole setup, so a stopped campaign or a system that went down is never found by accident.

Every 15 minutes (and on demand) it does three things, using only what the app already knows:
  * reads the capability card of every linked system. One failed look is not enough (a sleeping host wakes on the second); two in a row
    is "down", and one alert is made, not one per check. When it answers again, one "back" note is made.
  * looks for campaigns the app paused by itself (logged-out WhatsApp, refused mail login, five failures in a row, ...). Each pause is
    one incident, told once, with the plain fix.
  * emails you the new incidents. If the email cannot go (that is often the broken part), they are kept and tried again next time, and
    they stay on the Today page. Nothing here sends to a lead or to another system, and it never resumes a campaign: a logged-out or
    refused account needs you, and resuming by itself could get a number banned.
"""
import json
import traceback
from datetime import datetime

import db
import ecosystem
from util import now

CHECK_EVERY = 15 * 60     # seconds between looks (used by the sender loop)
DOWN_AFTER = 2            # failed looks in a row before a system counts as down
PENDING_MAX = 50          # undelivered incidents kept; the oldest go first


def _state() -> dict:
    s = db.get_internal("watch_systems")
    return s if isinstance(s, dict) else {}


def check_systems(get=None) -> list:
    """Look at every linked system once. Returns the new incidents ("down" / "back"); the per-system state is kept for the Today page."""
    old, new, events = _state(), {}, []
    for link in ecosystem.list_links():
        res = ecosystem.read_card(link["url"], get)
        prev = old.get(link["url"]) or {}
        row = {"name": link["name"], "ok": bool(res.get("ok")), "say": res.get("say", ""), "fails": 0, "since": prev.get("since") or now(), "alerted": False, "checked": now()}
        if row["ok"]:
            if prev.get("alerted"):
                events.append({"kind": "back", "key": "back:" + link["url"] + ":" + now(), "what": f"{link['name']} is answering again.", "fix": ""})
            if prev.get("ok") is False:
                row["since"] = now()
        else:
            row["fails"] = int(prev.get("fails") or 0) + 1
            if prev.get("ok") is not False:
                row["since"] = now()          # the first failed look starts the clock
            row["alerted"] = bool(prev.get("alerted"))
            if row["fails"] >= DOWN_AFTER and not row["alerted"]:
                row["alerted"] = True
                events.append({"kind": "down", "key": "down:" + link["url"] + ":" + row["since"], "what": f"{link['name']} is not answering since {row['since']}. {row['say']}",
                               "fix": "Check that it is switched on and online. A free demo host can take a minute to wake up."})
        new[link["url"]] = row
    db.set_internal("watch_systems", new)
    return events


def _fix_for(reason: str) -> str:
    r = (reason or "").lower()
    if "logged out" in r or "whatsapp" in r:
        return "Open Settings, link WhatsApp again by scanning the code, then press Resume on the campaign. It does not restart by itself, so the number is not put at risk."
    if "login" in r or "password" in r or "smtp" in r or "email" in r or "mail" in r:
        return "Open Settings, check the email account (use an app password), then press Resume."
    if "sms" in r or "balance" in r or "phone" in r:
        return "Check the SMS phone or its balance in Settings, then press Resume."
    return "Read the reason, fix it in Settings, then press Resume on the campaign."


def note_resume(conn, cid: int) -> None:
    """Called when you press Resume, with the connection already open there. Counting resumes makes "stopped again after you resumed it" a new
    incident even when the reason is word for word the same."""
    row = conn.execute("SELECT value FROM settings WHERE key='watch_resumes'").fetchone()
    try:
        n = json.loads(row["value"]) if row else {}
    except ValueError:
        n = {}
    n = n if isinstance(n, dict) else {}
    n[str(cid)] = int(n.get(str(cid)) or 0) + 1
    conn.execute("INSERT INTO settings(key, value) VALUES('watch_resumes', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(n),))


def check_campaigns() -> list:
    """Campaigns the app paused by itself (a pause you press leaves no reason). Each one is told once; when you resume it and it stops again, it is told again."""
    with db.db() as conn:
        rows = conn.execute("SELECT id, name, channel, last_error FROM campaigns WHERE status='paused' AND last_error<>'' ORDER BY id").fetchall()
    told = db.get_internal("watch_paused")
    told = told if isinstance(told, list) else []
    resumes = db.get_internal("watch_resumes")
    resumes = resumes if isinstance(resumes, dict) else {}
    keys = [f"{r['id']}:{int(resumes.get(str(r['id'])) or 0)}:{r['last_error']}" for r in rows]
    events = [{"kind": "paused", "key": "paused:" + k, "what": f"Campaign \"{r['name']}\" ({r['channel']}) stopped: {r['last_error']}", "fix": _fix_for(r["last_error"])}
              for k, r in zip(keys, rows) if k not in told]
    db.set_internal("watch_paused", keys)      # only the ones still paused are remembered, so a later pause is a new incident
    return events


def _email(events: list, s: dict, send=None) -> None:
    to = (s.get("contact_email") or "").strip()
    if not to:
        raise RuntimeError("No contact email is set (Settings), so alerts cannot be emailed.")
    lines = []
    for e in events:
        lines.append("- " + e["what"] + (("\n  What to do: " + e["fix"]) if e.get("fix") else ""))
    body = "Things that need you (the same list is on the Today page):\n\n" + "\n\n".join(lines) + "\n"
    subject = f"DericBI: {len(events)} thing{'s' if len(events) != 1 else ''} need{'' if len(events) != 1 else 's'} you"
    if send is None:
        import messaging
        send = messaging.send_email
    send(to, subject, body, s)


LEAD_EVERY = 24 * 3600    # the lead form is checked once a day while it is well, every look (15 minutes) while it is not, to confirm it and to notice when it recovers


def check_leadpath(s: dict, post=None) -> list:
    """Is the website's lead form able to take a lead? Asks the site's own self-test (grow.lead_check, no test email sent): are the settings present and does the
    mail login work. That is what actually breaks. Not set up yet is not an incident. A failure is told after two looks in a row, once; one note when it works again."""
    import time
    import grow
    prev = db.get_internal("watch_leadpath")
    prev = prev if isinstance(prev, dict) else {}
    if prev.get("ok", True) and time.time() - float(prev.get("t") or 0) < LEAD_EVERY:
        return []
    res = grow.lead_check(s, False, post)
    if res.get("stage") == "setup":      # no link or secret saved: nothing to watch
        db.set_internal("watch_leadpath", {})      # and no stale state, so it is looked at the moment it is set up
        return []
    ok = bool(res.get("ok"))
    row = {"ok": ok, "fails": 0, "alerted": False, "say": res.get("say", ""), "t": time.time()}
    events = []
    if ok:
        if prev.get("alerted"):
            events.append({"kind": "back", "key": "leadpath-back:" + now(), "what": "The website lead form works again.", "fix": ""})
    else:
        row["fails"] = int(prev.get("fails") or 0) + 1
        row["alerted"] = bool(prev.get("alerted"))
        if row["fails"] >= DOWN_AFTER and not row["alerted"]:
            row["alerted"] = True
            events.append({"kind": "leadpath", "key": "leadpath:" + now(), "what": "The website lead form may not be taking leads: " + row["say"], "fix": "Open Grow, Content, Lead capture and press Test. Leads already received are not lost if the optional store is connected."})
    db.set_internal("watch_leadpath", row)
    return events


def weekly_brief(s: dict, send=None, today: datetime = None) -> str:
    """Email the weekly brief once per week, from Monday 07:00 on, on the first look after that. If the email cannot go it is tried again at the next look.
    A week with nothing sent in it and nothing the week before is skipped quietly. Returns a plain sentence about what happened ("" when nothing was due)."""
    import brief
    t = today or datetime.now()
    year, week, _ = t.isocalendar()
    tag = f"{year}-W{week:02d}"
    if (t.hour < 7 and t.weekday() == 0) or db.get_internal("watch_brief_week") == tag:
        return ""
    with db.db() as conn:
        b = brief.build(conn, t)
    if not b["this_week"]["reached"] and not b["last_week"]["reached"]:
        db.set_internal("watch_brief_week", tag)
        return ""
    try:
        to = (s.get("contact_email") or "").strip()
        if not to:
            raise RuntimeError("No contact email is set (Settings), so the weekly brief cannot be emailed.")
        if send is None:
            import messaging
            send = messaging.send_email
        send(to, f"DericBI: your week, {b['from']} to {b['to']}", brief.as_text(b), s)
    except Exception as e:   # noqa: BLE001
        return "The weekly brief could not be emailed: " + str(e)[:140]
    db.set_internal("watch_brief_week", tag)
    return "Weekly brief emailed."


def run(s: dict = None, get=None, send=None, post=None) -> dict:
    """One full look. Never raises. Returns a plain summary and stores it for the Today page."""
    out = {"at": now(), "new": 0, "emailed": False, "say": ""}
    try:
        s = s or db.get_settings()
        events = check_systems(get) + check_campaigns() + check_leadpath(s, post)
        pending = db.get_internal("watch_pending")
        pending = (pending if isinstance(pending, list) else []) + events
        pending = pending[-PENDING_MAX:]
        out["new"] = len(events)
        if pending:
            try:
                _email(pending, s, send)
                out["emailed"], pending = True, []
                out["say"] = f"{len(events)} new, emailed."
            except Exception as e:   # noqa: BLE001  (a failed alert is kept and shown, never lost)
                out["say"] = f"{len(pending)} waiting to be emailed: {str(e)[:160]}"
        else:
            out["say"] = "All well."
        db.set_internal("watch_pending", pending)
    except Exception as e:   # noqa: BLE001
        traceback.print_exc()
        out["say"] = "The check itself failed: " + str(e)[:160]
    try:
        say = weekly_brief(s or db.get_settings(), send)
        if say:
            out["brief"] = say
    except Exception as e:   # noqa: BLE001
        traceback.print_exc()
        out["brief"] = "The weekly brief failed: " + str(e)[:140]
    db.set_internal("watch_last", out)
    return out


def today() -> dict:
    """The owner's morning answer: what needs you, most important first, and the numbers behind it. Read-only."""
    day = datetime.now().strftime("%Y-%m-%d")
    with db.db() as conn:
        paused = [dict(r) for r in conn.execute("SELECT id, name, channel, last_error FROM campaigns WHERE status='paused' AND last_error<>'' ORDER BY id").fetchall()]
        new_leads = conn.execute("SELECT COUNT(*) FROM leads WHERE archived=0 AND created_at >= datetime('now','localtime','-1 day')").fetchone()[0]
        replies = conn.execute("SELECT COUNT(*) FROM messages WHERE direction='in' AND handled=0").fetchone()[0]
        due = conn.execute("SELECT COUNT(*) FROM leads WHERE archived=0 AND do_not_contact=0 AND status NOT IN ('won','lost') "
                           "AND next_followup<>'' AND substr(next_followup,1,10) <= ?", (day,)).fetchone()[0]
    systems = [{"url": u, **v} for u, v in _state().items()]
    down = [x for x in systems if not x.get("ok") and int(x.get("fails") or 0) >= DOWN_AFTER]
    pending = db.get_internal("watch_pending")
    pending = pending if isinstance(pending, list) else []
    todo = []
    for c in paused:
        todo.append({"kind": "paused", "what": f"Campaign \"{c['name']}\" stopped: {c['last_error']}", "fix": _fix_for(c["last_error"])})
    for x in down:
        todo.append({"kind": "down", "what": f"{x['name']} is not answering since {x['since']}.", "fix": "Check that it is on and online."})
    lp = db.get_internal("watch_leadpath")
    if isinstance(lp, dict) and not lp.get("ok", True) and int(lp.get("fails") or 0) >= DOWN_AFTER:
        todo.append({"kind": "leadpath", "what": "The website lead form may not be taking leads: " + str(lp.get("say") or ""), "fix": "Open Grow, Content, Lead capture and press Test."})
    if replies:
        todo.append({"kind": "replies", "what": f"{replies} repl{'y' if replies == 1 else 'ies'} waiting for you.", "fix": "Open Replies."})
    if due:
        todo.append({"kind": "followups", "what": f"{due} follow-up{'' if due == 1 else 's'} due today or overdue.", "fix": "Open Follow-ups."})
    import brief
    with db.db() as conn:
        b = brief.build(conn)
    week = {"reached": b["this_week"]["reached"], "replied": b["this_week"]["replied"], "reply_rate": b["this_week"]["reply_rate"], "meetings": b["meetings"], "won": b["won"],
            "say": b["say"] or (b["lessons"][0]["say"] if b["lessons"] else "")}
    return {"at": now(), "week": week, "action": todo[0] if todo else {"kind": "none", "what": "Nothing needs you right now.", "fix": ""}, "todo": todo,
            "numbers": {"new_leads_24h": new_leads, "replies_waiting": replies, "followups_due": due, "campaigns_stopped": len(paused),
                        "systems_total": len(systems), "systems_down": len(down)},
            "systems": systems, "unsent_alerts": len(pending), "last_check": db.get_internal("watch_last")}
