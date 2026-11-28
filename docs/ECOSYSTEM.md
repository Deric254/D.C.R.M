# The dericBI ecosystem: how your systems know about each other

Goal: your systems (CRM, website and Health Check, Business Reality Engine, and the business systems) work as one family without any of them
being written around another. No system's code names another system. Each one only (1) publishes a small **capability card** and (2) keeps
a list of addresses. A new system is a new address; a system that is off just shows "not reachable".

## The capability card (contract `dericbi.ecosystem/1`)
A small JSON file every system publishes. Only `contract`, `id` and `name` are required.

```json
{ "contract": "dericbi.ecosystem/1", "id": "bre", "name": "Business Reality Engine", "version": "1.0",
  "role": "what it is, in a few words",
  "offers": ["alerts", "forecast"], "accepts": ["events.webhook", "files.upload"], "health": "/api/health/" }
```
`offers` and `accepts` are plain strings. Any system may invent new ones; nobody needs a central list. Unknown fields are kept and ignored.

A card may also carry `"handoffs": {"licence.issue": "/master?issue_to={name}&ref={ref}"}`: a ready-made link (a plain path on that same system, `{name}` and `{ref}` filled in by the opener) that another system can show its owner. Anything that is not a plain path is dropped. Opening it sends nothing; it only fills a form that the owner still submits. The CRM shows it as a button on a won lead (`{ref}` is the lead's permanent reference, the same on any copy of the CRM database, kept on the licence only so alerts can be matched back).
A card may also list `"feeds": {"advisor.alerts": "/api/advisor/alerts"}`: a place another system may read from, under that system's own rules.
Cards hold no secrets and no business data.

## Where each card lives (the CRM tries these three paths in order)
1. `/.well-known/dericbi.json`   2. `/dericbi.json`   3. `/api/ecosystem/card`

| System | Kind | Card at | Reachable at |
|---|---|---|---|
| Website and Health Check | static site | `/.well-known/dericbi.json`, `/dericbi.json` | the public site |
| Portfolio | static site | `/.well-known/dericbi.json`, `/dericbi.json` | the public site |
| Business Reality Engine | hosted, many businesses | `/api/ecosystem/card` | its own address; no database needed for the card |
| CRM | desktop (yours only) | `/api/ecosystem/card` | needs sign-in; for display |
| Inventory Control | desktop, per customer | `/api/ecosystem/card` | `http://127.0.0.1:47615` while it runs (any free port only if that one is taken) |
| Imara Links | desktop, per customer | `/api/ecosystem/card` | `http://127.0.0.1:9000` while it runs (any free port only if that one is taken) |
| smePro | desktop and phone, per customer | none yet | `http://127.0.0.1:8080` while it runs |
| Pharmacy ERP | desktop, per customer | none, on purpose | a fresh free port each start, chosen so it can never clash with another app |

The cards are the truth; this table can lag behind them.

The desktop programs that publish a card serve it from a plain data file (Inventory Control: `src/ecosystem.json`; Imara Links: `backend/ecosystem.json`). Edit the file to change what the card says, no code. If the file is missing or broken the address answers 404 and nothing else is affected. The card is served without sign-in and without a licence, because it holds no data and other systems need to find the app before it is licensed.

A desktop program has no public web address, so it can only be reached while it is running, on the same computer. That is why a card only matters for the programs on your own machine. Customers' copies run on their own computers and are never reached from outside; they stay fully independent.

## In the CRM
Settings > Data and backups > **Your other systems**: add a name and address, press Add and check. It shows reachable or not, what the
system is, and what it offers and accepts. Owner only. Nothing is sent to those systems from the CRM.

## Rules for adding the next system
- Publish a card. Do not edit another system to know about yours.
- Capabilities are strings; add one when you add a feature.
- A system that is missing, down, or on a newer card version must never break another: show it in words and carry on.
- When data starts to flow (next step), it goes through each system's own existing door (for example BRE's per-connector webhook token) with
  a retry queue, so a down system never loses or blocks anything.

## Alerts from businesses back to the CRM (opt-in, narrow)
Many businesses use the Business Reality Engine; their alerts are theirs. So nothing flows by default:
1. A business only counts if its licence was issued from a CRM lead (the licence carries that lead's number).
2. Its own owner must switch on **Tell my DericBI advisor about serious problems** (Settings; off by default, can be turned off at any time, and says what is shared).
3. Only critical and high alerts that are still open, and only: lead number, business name, severity, the headline, the time. Never records, figures behind it, or explanations. A headline can name a branch or product and contain a percentage ("Westlands sales are down 15%"); the switch says so.
4. Read-only, behind a key the CRM makes up by itself. Nothing is set up by hand: when you open the engine from a won lead, the link carries that key after the `#` (never sent to a server or logged). The engine, once you are signed in as the platform owner, keeps only a hash of it. Until that has happened the feed does not exist (404) and the CRM says "Not connected yet".
5. The CRM asks every 5 minutes (it is a desktop app, so the engine cannot call it). Each alert becomes one follow-up on that lead, once: due today unless one is already due or overdue, and a later planned date that is brought forward is written in the lead's history. "Check alerts now" does it on demand and says in words what happened.

## Not built yet (on purpose)
1. Quiet clients (no data for days) coming back as follow-ups, and anything flowing the other way.
2. Shared fixture files so the Health Check page and BRE read messy files identically.
Each will be off by default and use the cards to decide whether it applies.

## The heartbeat (watch.py)

Every 15 minutes the CRM reads the card of each linked system and looks for campaigns it paused by itself. A system counts as down after two failed looks in a row (a sleeping host wakes on the second); each incident is emailed once to the contact email in Settings, with the plain fix, and one note is sent when the system answers again. If the email cannot go, the alert is kept and retried, and it stays on `GET /api/watch/today` (owner only), which lists what needs you most important first. `POST /api/watch/run` checks now.

It never resumes a campaign and never messages a lead or another system: a logged-out WhatsApp or a refused mail login needs you, and resuming by itself could get a number banned. A campaign that stops again after you pressed Resume counts as a new incident.

The heartbeat also watches the website's lead form. Once a day (every 15 minutes while it is failing) it asks the site's own self-test (`/api/lead-check`, the same one as Grow, Content, Lead capture, Test) whether the settings are present and the mail login works. No test email is sent. Two failed looks in a row make one alert with the reason; one note follows when it works again. With no link or secret saved there is nothing to watch and nothing is reported. This checks what actually breaks (settings and mail login); it does not prove that a real submission reaches your inbox.

## Renewal reminders (feed `advisor.licences`)

A system that issues paid licences may offer the feed `advisor.licences` on its card. It is read with the same key as the alert feed and lists only the licences issued from one of your leads that need a renewal conversation: `expiring` (within 7 days), `grace` (the free grace days) or `read_only`. Each item is a lead reference, the business name, the stage and the dates; no business data. The CRM makes one follow-up per stage (due today, with the sentence in the lead's history), so a client who slides from expiring to grace to read-only gets three reminders, and a renewal that moves the date out starts fresh. The CRM sends nothing to the client by itself; the follow-up is for you to act on. BRE offers this feed. smePro, Pharmacy ERP and Instructor can offer it the same way when their licence code is updated.

## Quiet clients (feed `advisor.quiet`)

For businesses that switched on "Tell my DericBI advisor", BRE lists licensed clients that have recorded nothing for 14 days (`stopped`) or that have recorded nothing since they were set up more than 14 days ago (`never_started`). A future-dated record does not hide a silence; read-only licences are left to the renewal feed. The CRM makes one follow-up per quiet stretch (due today, with the number of days and what to ask), so a client who comes back and goes quiet again is raised again. Only a lead reference, a name, a reason and dates arrive; never what the business recorded. The business can switch it off at any moment.

## People who chose to be contacted (feed `advisor.sellers`)

A linked system (SokoFiti is the first) can offer people who explicitly chose to be contacted by DericBI, for example sellers who run a business. The CRM reads the list every 5 minutes with the same key as the other advisor feeds, and makes one lead per person (source = the linked system's name, sector "Online seller", first follow-up today, a history line saying they chose it). A person already in the CRM (same phone or email) is not duplicated; the existing lead is linked and told. Only a reference, a business name, the contact the person typed for this purpose and dates arrive. An item with no usable phone or email, a bad reference, a bad date or a flag that is not a real true/false is ignored.

When the person withdraws, the lead is marked do not contact and its follow-up is cleared, once. If they choose again later the lead is only told: a do-not-contact stays until you clear it yourself, so a block you set is never undone by a feed. Nothing is ever sent to the linked system.

## The weekly brief (brief.py)

`GET /api/brief` (owner only) and a "This week" line on the Today page. It counts, from the messages the app really sent and the replies that really came back, how many businesses were reached in the last 7 days, how many answered for real (automatic answers, bounces and opt-outs are not interest; opt-outs are counted on their own), how many moved to a meeting or won, and what failed to send. Channels, sectors, towns and campaigns are compared only when at least 20 different businesses were reached, so two lucky replies never become advice; below that it says so in words. Advice is "send more" for a group replying at 1.5 times the overall rate or better, and "change the message or spend the time elsewhere" for one at half or worse (from 40 reached). The same text is emailed once a week, from Monday 07:00 on the first heartbeat after it, to the contact email; a failed email is tried again at the next look, and a week with nothing sent in it or the week before stays quiet.
