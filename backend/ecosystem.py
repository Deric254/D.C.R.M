"""The ecosystem: how this app knows about your other systems without being tied to any of them.

Every system of yours publishes a small "capability card" (JSON) that says who it is and what it offers or accepts. This app keeps a list of
addresses, reads each card when asked, and shows what it found. Nothing about any other system is written into this code: a new system is
just a new address, and a system that is missing or down only shows as "not reachable". Nothing is sent to those systems from here.

Contract "dericbi.ecosystem/1" (every field except contract, id and name is optional; unknown fields are kept and ignored):
  { "contract": "dericbi.ecosystem/1", "id": "bre", "name": "Business Reality Engine", "version": "1.0",
    "role": "what it is, in a few words", "offers": ["capability", ...], "accepts": ["capability", ...], "health": "/api/health/" }
Capabilities are plain strings such as "events.ingest" or "lead.capture"; any system may invent new ones.
"""
import hashlib
import json
import re
import secrets
from datetime import datetime
from urllib.parse import quote, urlsplit

import requests

import db
from util import now

CONTRACT = "dericbi.ecosystem/1"
CARD_PATHS = ("/.well-known/dericbi.json", "/dericbi.json", "/api/ecosystem/card")   # tried in order
MAX_BYTES = 64 * 1024


def my_card() -> dict:
    s = db.get_settings()
    return {"contract": CONTRACT, "id": "crm", "name": (s.get("sender_name") or "DericBI") + " CRM", "role": "finds businesses, reaches them, tracks replies and leads",
            "offers": ["leads.list", "replies.list"], "accepts": ["lead.capture"]}


def clean_url(raw: str) -> str:
    u = (raw or "").strip().rstrip("/")
    parts = urlsplit(u)
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.username or parts.password:
        raise ValueError("Give the address of the system, starting with https:// (no password in it).")
    return u


def list_links() -> list:
    with db.db() as conn:
        return [dict(r) for r in conn.execute("SELECT id, name, url, added_at FROM ecosystem_links ORDER BY id")]


def add_link(name: str, url: str) -> dict:
    url = clean_url(url)
    name = (name or "").strip()[:60] or urlsplit(url).netloc
    with db.db() as conn:
        if conn.execute("SELECT 1 FROM ecosystem_links WHERE url=?", (url,)).fetchone():
            raise ValueError("That system is already in the list.")
        if conn.execute("SELECT COUNT(*) FROM ecosystem_links").fetchone()[0] >= 30:
            raise ValueError("That is plenty of systems (30). Remove one first.")
        cur = conn.execute("INSERT INTO ecosystem_links (name, url, added_at) VALUES (?,?,?)", (name, url, now()))
        return {"id": cur.lastrowid, "name": name, "url": url}


def remove_link(link_id: int) -> None:
    with db.db() as conn:
        conn.execute("DELETE FROM ecosystem_links WHERE id=?", (link_id,))


def read_card(url: str, get=None) -> dict:
    """Fetch and validate one system's card. Always returns a dict with ok True/False and a plain-words 'say'; never raises."""
    get = get or (lambda u: requests.get(u, timeout=8, allow_redirects=False, headers={"Accept": "application/json"}, stream=True))
    try:
        base = clean_url(url)
    except ValueError as e:
        return {"ok": False, "stage": "address", "say": str(e)}
    saw_reply = False
    for path in CARD_PATHS:
        try:
            r = get(base + path)
        except Exception as e:   # noqa: BLE001  (any network trouble is reported in words)
            return {"ok": False, "stage": "reach", "say": "Could not reach it (" + type(e).__name__ + "). It may be off, asleep, or the address is wrong."}
        saw_reply = True
        code = getattr(r, "status_code", 0)
        if code != 200:
            continue
        try:
            raw = _body(r)
            if len(raw) > MAX_BYTES:
                return {"ok": False, "stage": "card", "say": "Its card is too large to be a real one."}
            card = json.loads(raw)
        except Exception:   # noqa: BLE001
            continue
        if not isinstance(card, dict) or card.get("contract", "").split("/")[0] != CONTRACT.split("/")[0] or not card.get("id") or not card.get("name"):
            continue
        if str(card.get("contract")) != CONTRACT:
            return {"ok": True, "stage": "done", "newer": True, "card": _tidy(card), "say": f"Reached {card.get('name')}. It speaks a different version of the format ({card.get('contract')}), so only the basics are shown."}
        return {"ok": True, "stage": "done", "card": _tidy(card), "say": f"{card['name']} is reachable."}
    return {"ok": False, "stage": "card", "say": ("It answers, but has no capability card yet. Add the card file to that system (see the ecosystem notes) and check again." if saw_reply else "No answer.")}


def _body(r) -> bytes:
    if hasattr(r, "iter_content"):
        out = b""
        for chunk in r.iter_content(8192):
            out += chunk
            if len(out) > MAX_BYTES:
                break
        return out
    return r.content


def _tidy(card: dict) -> dict:
    def strs(v, n=40):
        return [str(x)[:60] for x in v[:n]] if isinstance(v, list) else []
    return {"id": str(card.get("id"))[:40], "name": str(card.get("name"))[:80], "version": str(card.get("version") or "")[:20], "role": str(card.get("role") or "")[:160],
            "offers": strs(card.get("offers")), "accepts": strs(card.get("accepts")), "handoffs": _handoffs(card.get("handoffs")), "feeds": _handoffs(card.get("feeds"))}


def _handoffs(v) -> dict:
    """Links or feeds a system offers ("what" -> a path on that system; a link may hold {name} and {ref}). Only plain relative paths are kept, so a card can
    never point the owner's browser, or this app, at another website."""
    out = {}
    if isinstance(v, dict):
        for k, p in list(v.items())[:10]:
            if isinstance(k, str) and isinstance(p, str) and p.startswith("/") and not p.startswith("//") and "\\" not in p and len(p) <= 200 and ":" not in p.split("?")[0]:
                out[k[:40]] = p
    return out


def overview(get=None) -> dict:
    links = list_links()
    return {"me": my_card(), "systems": [dict(l, **read_card(l["url"], get)) for l in links], "alert_feed": db.get_internal("eco_pull_last")}


FEED = "advisor.alerts"
FEED_MAX_BYTES = 256 * 1024


def feed_key() -> str:
    """This app's own key for reading alert feeds. Made up here the first time it is needed and kept like a password; the owner never sees or types
    it. It reaches another system only inside the link for opening that system from a won lead (see view-leads.js), which pairs the two."""
    key = db.get_settings().get("advisor_feed_key")
    if not key:
        key = secrets.token_urlsafe(32)
        db.set_internal("advisor_feed_key", key)
    return key


def pull_alerts(key: str, get=None, card_get=None) -> dict:
    """Ask each linked system that offers the "advisor.alerts" feed for serious alerts from the businesses that chose to share them, and turn each
    new one into a follow-up on the matching lead: due today, with the headline in the lead's history. The key is the one the owner set up on that
    system. Only a headline and a lead reference arrive; nothing is sent from here except the key. Returns a summary in plain words; never raises."""
    get = get or (lambda u, h: requests.get(u, timeout=10, allow_redirects=False, headers=h, stream=True))
    out = {"at": now(), "ok": True, "new": 0, "say": ""}
    if not key:
        out["say"] = "Nothing to check yet: no business has been connected"
        return out
    problems, reached, unpaired = [], 0, []
    for link in list_links():
        card = read_card(link["url"], card_get)
        path = ((card.get("card") or {}).get("feeds") or {}).get(FEED) if card.get("ok") else None
        if not path:
            continue
        cursor_key = "eco_cursor:" + link["url"]
        since = db.get_internal(cursor_key)
        url = link["url"] + path + ("?since=" + quote(since, safe="") if since else "")
        try:
            r = get(url, {"X-Advisor-Key": key, "Accept": "application/json"})
            code = getattr(r, "status_code", 0)
            if code in (401, 403, 404):   # not paired yet (or an older version without the feed): not an error, it connects when a licence is opened from a won lead
                unpaired.append(link["name"])
                continue
            if code != 200:
                problems.append(f"{link['name']} answered {code}")
                continue
            raw = _body_limited(r)
            alerts = json.loads(raw).get("alerts")
            if not isinstance(alerts, list):
                raise ValueError("no list")
        except Exception:   # noqa: BLE001  (any trouble is reported in words)
            problems.append(f"Could not read the alerts from {link['name']}")
            continue
        reached += 1
        newest = since or ""
        for a in alerts[:100]:
            if not isinstance(a, dict):
                continue
            at, aid, ref = str(a.get("at") or "")[:40], str(a.get("id") or "")[:64], str(a.get("ref") or "")
            if at > newest:
                newest = at
            if aid and re.fullmatch(r"[0-9a-f]{32}", ref) and _follow_up(link, aid, ref, str(a.get("severity") or "")[:20], str(a.get("headline") or "")[:200]):
                out["new"] += 1
        if newest and newest != since:
            db.set_internal(cursor_key, newest)
    out["ok"] = not problems
    out["say"] = "; ".join(problems) if problems else (f"{out['new']} new follow-up(s)" if out["new"] else (
        "Checked, nothing new" if reached else (f"Not connected yet: open {', '.join(unpaired)} from a won lead once to connect it" if unpaired else "No linked system offers an alert feed")))
    return out


RENEWAL_FEED = "advisor.licences"
QUIET_FEED = "advisor.quiet"
STAGE_SAY = {"expiring": "runs out on {d} ({n} day{s} left)",
             "grace": "ran out on {d}. They are in the {g} free grace days: full use, with a warning",
             "read_only": "ran out on {d} and the grace days are over. They can read and export but not add data"}
QUIET_SAY = {"stopped": "has recorded nothing since {d} ({n} days). Call to find out why before they drift away",
             "never_started": "was set up on {d} ({n} days ago) and has not recorded anything yet. Offer help to get started"}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _pull_list(feed: str, listkey: str, key: str, handle, get=None, card_get=None) -> dict:
    """Ask each linked system that offers `feed` for its list (read with the same key as the alerts) and give each item to `handle(link, item, body)`, which
    returns True when it made a new follow-up. Not paired yet is not an error. Nonsense answers are reported in words. Never raises."""
    get = get or (lambda u, h: requests.get(u, timeout=10, allow_redirects=False, headers=h, stream=True))
    out = {"at": now(), "ok": True, "new": 0, "say": ""}
    if not key:
        out["say"] = "Nothing to check yet"
        return out
    problems, reached = [], 0
    for link in list_links():
        card = read_card(link["url"], card_get)
        path = ((card.get("card") or {}).get("feeds") or {}).get(feed) if card.get("ok") else None
        if not path:
            continue
        try:
            r = get(link["url"] + path, {"X-Advisor-Key": key, "Accept": "application/json"})
            code = getattr(r, "status_code", 0)
            if code in (401, 403, 404):    # not paired yet (or an older version without the feed)
                continue
            if code != 200:
                problems.append(f"{link['name']} answered {code}")
                continue
            body = json.loads(_body_limited(r))
            items = body.get(listkey)
            if not isinstance(items, list):
                raise ValueError("no list")
        except Exception:   # noqa: BLE001  (any trouble is reported in words)
            problems.append(f"Could not read {listkey} from {link['name']}")
            continue
        reached += 1
        for x in items[:100]:
            if isinstance(x, dict) and handle(link, x, body):
                out["new"] += 1
    out["ok"] = not problems
    out["say"] = "; ".join(problems) if problems else (f"{out['new']} new" if out["new"] else ("Checked, nothing new" if reached else "No linked system offers this"))
    return out


def _lead_ref(x: dict) -> str:
    ref = str(x.get("ref") or "")
    return ref if re.fullmatch(r"[0-9a-f]{32}", ref) else ""


def pull_renewals(key: str, get=None, card_get=None) -> dict:
    """Paid licences that need a renewal conversation (feed "advisor.licences": running out within a week, in the grace days, or view-only): one follow-up per
    stage on the matching lead, due today. A client who slides from expiring to grace to read-only gets three reminders; a renewal that moves the date out
    starts fresh. Only a lead reference, a name, a stage and dates arrive."""
    def handle(link, x, body):
        ref, stage, expires = _lead_ref(x), str(x.get("stage") or ""), str(x.get("expires") or "")[:10]
        if stage not in STAGE_SAY or not ref or not _DATE.fullmatch(expires):
            return False
        n = x.get("days_left") if isinstance(x.get("days_left"), int) else 0
        grace = body.get("grace_days")
        say = STAGE_SAY[stage].format(d=expires, n=n, s="" if n == 1 else "s", g=grace if isinstance(grace, int) else "")
        name = str(x.get("business") or "")[:80]
        event_id = "lic:" + hashlib.sha1(f"{ref}|{stage}|{expires}".encode()).hexdigest()
        return _follow_up(link, event_id, ref, stage, "", "renewal", f"{link['name']} licence{' for ' + name if name else ''} {say}. Time to ask about the renewal.")
    return _pull_list(RENEWAL_FEED, "licences", key, handle, get, card_get)


def pull_quiet(key: str, get=None, card_get=None) -> dict:
    """Paying clients who have gone quiet (feed "advisor.quiet", only for businesses that chose to share): one follow-up per quiet stretch on the matching lead,
    due today. Only a lead reference, a name, a reason and dates arrive; never what the business recorded."""
    def handle(link, x, body):
        ref, reason, since = _lead_ref(x), str(x.get("reason") or ""), str(x.get("since") or "")[:10]
        if reason not in QUIET_SAY or not ref or not _DATE.fullmatch(since):
            return False
        n = x.get("days_quiet") if isinstance(x.get("days_quiet"), int) else 0
        name = str(x.get("business") or "")[:80]
        event_id = "quiet:" + hashlib.sha1(f"{ref}|{reason}|{since}".encode()).hexdigest()
        return _follow_up(link, event_id, ref, reason, "", "quiet", f"{link['name']}: {name or 'this client'} {QUIET_SAY[reason].format(d=since, n=n)}.")
    return _pull_list(QUIET_FEED, "quiet", key, handle, get, card_get)


SELLER_FEED = "advisor.sellers"
_CONTACT_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[A-Za-z]{2,}$")
_CONTACT_PHONE = re.compile(r"^\+?[0-9]{9,15}$")


def pull_sellers(key: str, get=None, card_get=None) -> dict:
    """People in another system who CHOSE to be contacted (feed "advisor.sellers", e.g. SokoFiti sellers who run a business) become leads, once each.
    A person who later withdraws is marked do-not-contact on their lead the next time this runs. Only a reference, a business name, the contact the
    person typed for this purpose and dates arrive. A withdrawal is never undone from here: if they opt in again, the lead is only told, so a
    do-not-contact you set yourself stays until you clear it."""
    import leads as L

    def handle(link, x, body):
        ref, name, since = _lead_ref(x), re.sub(r"\s+", " ", str(x.get("business") or "")).strip()[:80], str(x.get("since") or "")[:10]
        if not ref or not name or not _DATE.fullmatch(since) or not isinstance(x.get("opted_in"), bool):
            return False
        opted = x["opted_in"]
        contact = str(x.get("contact") or "").strip()
        if opted and not (_CONTACT_EMAIL.fullmatch(contact) or _CONTACT_PHONE.fullmatch(contact)):
            return False                                   # no usable contact: nobody to call, so no lead
        event_id = f"seller-{'in' if opted else 'out'}:" + hashlib.sha1(f"{ref}|{since}".encode()).hexdigest()
        with db.db() as conn:
            if conn.execute("INSERT OR IGNORE INTO ecosystem_alerts (system_url, alert_id, seen_at) VALUES (?,?,?)", (link["url"], event_id, now())).rowcount == 0:
                return False
            known = conn.execute("SELECT lead_id FROM ecosystem_leads WHERE system_url=? AND ref=?", (link["url"], ref)).fetchone()
            today = datetime.now().strftime("%Y-%m-%d")
            if not opted:
                if not known:
                    return False                           # withdrew before ever becoming a lead
                conn.execute("UPDATE leads SET do_not_contact=1, next_followup='', updated_at=? WHERE id=?", (now(), known["lead_id"]))
                db.log_event(conn, known["lead_id"], "alert", f"{link['name']}: this person withdrew their choice to be contacted on {since}. Marked do not contact.")
                return True
            if known:
                row = conn.execute("SELECT do_not_contact FROM leads WHERE id=?", (known["lead_id"],)).fetchone()
                note = " Do not contact is still on; clear it on the lead if you want to reach them." if row and row["do_not_contact"] else ""
                db.log_event(conn, known["lead_id"], "alert", f"{link['name']}: this person chose to be contacted again on {since}.{note}")
                return True
            data = {"name": name, "sector": "Online seller", "notes": f"Chose to be contacted by DericBI on {link['name']} ({since})."}
            data["email" if "@" in contact else "phone"] = contact
            res = L.add_lead(conn, data, source=link["name"], merge=True)
            conn.execute("INSERT OR IGNORE INTO ecosystem_leads (system_url, ref, lead_id) VALUES (?,?,?)", (link["url"], ref, res["id"]))
            conn.execute("UPDATE leads SET next_followup=? WHERE id=? AND (next_followup='' OR next_followup>?)", (today, res["id"], today))
            db.log_event(conn, res["id"], "alert", f"{link['name']}: {'new lead, ' if res['created'] else 'already in your CRM, '}this person chose to be contacted by DericBI on {since}.")
            return True
    return _pull_list(SELLER_FEED, "sellers", key, handle, get, card_get)


def _body_limited(r) -> bytes:
    raw = b""
    for chunk in r.iter_content(8192) if hasattr(r, "iter_content") else [r.content]:
        raw += chunk
        if len(raw) > FEED_MAX_BYTES:
            raise ValueError("too large")
    return raw


def _follow_up(link: dict, alert_id: str, lead_uid: str, severity: str, headline: str, kind: str = "alert", text: str = "") -> bool:
    """One alert -> one follow-up, once. An alert for a lead this app does not have is skipped (and remembered, so it is not looked at again).
    `text` replaces the usual history line (the renewal reminders use it)."""
    with db.db() as conn:
        if conn.execute("INSERT OR IGNORE INTO ecosystem_alerts (system_url, alert_id, seen_at) VALUES (?,?,?)", (link["url"], alert_id, now())).rowcount == 0:
            return False
        lead = conn.execute("SELECT id, next_followup FROM leads WHERE uid=?", (lead_uid,)).fetchone()
        if not lead:
            return False
        today = datetime.now().strftime("%Y-%m-%d")
        planned = lead["next_followup"] or ""
        # A follow-up already due today or overdue stays as it is; a later one is brought forward, and the old date is written down so nothing is lost.
        moved = f" (your follow-up of {planned} was brought forward)" if planned > today else ""
        if not planned or planned > today:
            conn.execute("UPDATE leads SET next_followup=? WHERE id=?", (today, lead["id"]))
        db.log_event(conn, lead["id"], kind, (text or f"{link['name']}: {severity} alert, \"{headline}\". Time to call them.") + moved)
        return True
