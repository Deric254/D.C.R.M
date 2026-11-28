"""Today screen with the heartbeat panel, in real Chromium. Run: python tests/ui_watch.py [screenshot_dir]"""
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import authkit  # noqa: E402
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="shots-"))
SHOTS.mkdir(parents=True, exist_ok=True)
PORT = 8792
BASE = f"http://127.0.0.1:{PORT}"
DATA = tempfile.mkdtemp(prefix="dericbi-ui-watch-")
SESSION = authkit.Session(BASE)
# A test copy with no owner key set (the real key belongs to the owner's build), so the owner account can be made with just a name and password.
LAUNCH = ("import sys, runpy; sys.path.insert(0, r'%s'); import owner_key; owner_key.OWNER_PUBLIC_KEY = ''; "
          "sys.argv = ['main.py', '--port', '%d', '--data-dir', r'%s']; runpy.run_path(r'%s', run_name='__main__')"
          % (ROOT / "backend", PORT, DATA, ROOT / "backend" / "main.py"))
server = subprocess.Popen([sys.executable, "-c", LAUNCH], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
try:
    for _ in range(60):
        try:
            SESSION.call("GET", "/health"); break
        except Exception:
            time.sleep(0.25)
    else:
        raise SystemExit("server didn't start: " + server.stdout.read())
    SESSION.sign_in()
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(); ctx = b.new_context(viewport={"width": 1100, "height": 800}); ctx.add_cookies(SESSION.cookies())
        page = ctx.new_page(); errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/#/today"); page.wait_for_selector("#watch-panel")
        txt = page.inner_text("#watch-panel")
        assert "Nothing needs you right now" in txt and "no linked systems" in txt, txt                       # calm start
        page.screenshot(path=str(SHOTS / "today-calm.png"))
        c = sqlite3.connect(Path(DATA) / "dericbi_crm.sqlite3")                                                 # a campaign the app stopped by itself
        c.execute("INSERT INTO campaigns(name, channel, body, status, last_error, created_at) VALUES('Pharmacies','whatsapp','hi','paused','WhatsApp was logged out','2026-11-21 10:00:00')")
        c.commit(); c.close()
        c = sqlite3.connect(Path(DATA) / "dericbi_crm.sqlite3")                                                 # a week of outreach: 4 reached, 1 replied
        from datetime import datetime, timedelta
        when = (datetime.now() - timedelta(days=1)).isoformat(sep=" ", timespec="seconds")
        for i in range(4):
            lid = c.execute("INSERT INTO leads(name, name_key, source, status, created_at, updated_at) VALUES(?, ?, 'manual', 'new', ?, ?)", (f"Shop {i}", f"shop {i}", when, when)).lastrowid
            c.execute("INSERT INTO messages(lead_id, direction, channel, status, created_at, sent_at) VALUES(?, 'out', 'email', 'sent', ?, ?)", (lid, when, when))
            if i == 0:
                c.execute("INSERT INTO messages(lead_id, direction, channel, status, grade, created_at) VALUES(?, 'in', 'email', 'received', 'warm', ?)", (lid, datetime.now().isoformat(sep=" ", timespec="seconds")))
        c.commit(); c.close()
        page.click("[data-watch-run]"); page.wait_for_function("document.querySelector('#watch-panel').innerText.includes('Pharmacies')")
        txt = page.inner_text("#watch-panel")
        assert "WhatsApp was logged out" in txt and "scanning the code" in txt, txt                            # the reason and the plain fix
        assert "This week: reached 4, 1 replied (25%)" in txt and "no advice on what works yet" in txt, txt
        assert "not emailed yet" in txt and "Email isn't set up" in txt, txt                                                               # no mail set up here: said, never silent
        page.screenshot(path=str(SHOTS / "today-stopped.png"))
        for width in (1400, 1100, 390):   # the page must never need sideways scrolling, on a laptop or a phone
            page.set_viewport_size({"width": width, "height": 800}); page.reload(); page.wait_for_selector("#watch-panel")
            over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            inside = page.evaluate("document.querySelector('#watch-panel').getBoundingClientRect().right <= document.querySelector('main').getBoundingClientRect().right + 1")
            assert over <= 0 and inside, (width, over)                                                         # nothing is cut off at the right edge
            page.screenshot(path=str(SHOTS / f"today-{width}.png"))
        assert not errors, errors
        b.close()
    print("OK: Today shows the heartbeat; screenshots in", SHOTS)
finally:
    server.terminate()
