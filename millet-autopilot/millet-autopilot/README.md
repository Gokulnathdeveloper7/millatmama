# Millet Mama marketing autopilot

Plans, writes, gets approval for, and publishes content to **Telegram, LinkedIn and email** on schedule, with the founder checking in for a few minutes a day.

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env        # fill in the keys you have; see "Get the test accounts" below
uvicorn app.main:app --port 8000     # also starts the background worker
# open http://localhost:8000
```

The worker runs inside the web process (`RUN_WORKER_IN_API=true`) and ticks every 20s. It does not need a browser to be open.
For a sleeping free host, set `RUN_WORKER_IN_API=false`, run `python -m app.scheduler` as a second always-on process, or ping `POST /api/tick` (header `X-Cron-Secret`) every minute from cron-job.org.
Deploy as **one instance** on any host that does not sleep (Railway, Fly, a small VPS). Point `DATABASE_URL` at Postgres if you want more than one.

## Get the test accounts (about 30 minutes in total)

1. **Telegram:** talk to @BotFather, `/newbot`, copy the token. Create a public test channel, add the bot as an **admin** with "post messages". Set `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID=@yourchannel`. For failure alerts, send `/start` to your bot and set `ALERT_TELEGRAM_CHAT_ID` to your chat id.
2. **LinkedIn:** create a developer app (it needs a LinkedIn Page, make a dummy one). Under Products add **Share on LinkedIn** and **Sign In with LinkedIn using OpenID Connect**. Add your redirect URL under Auth. Set the client id/secret, start the app, open **Channels → Connect LinkedIn**. It posts as the member who connects, so use a test profile.
3. **Email:** create a Resend account, make an API key. Without a verified domain Resend only delivers to your own account email, which is fine for testing. Add that address in **Channels → Newsletter list**. Optional: add a webhook to `/webhooks/resend` for opens and clicks.
4. **Claude API key** (console.anthropic.com) into `ANTHROPIC_API_KEY`. Without it you only get plain template drafts.

Then **Channels → Check connection** on each card. All three should go green.

## How a founder uses it

* **This month:** calendar of everything planned, colour by status. **Plan this month** fills it (3 LinkedIn/week, 1 Telegram/week, 1 newsletter/fortnight, pillar mix from `content_pillars.csv`, the Ragi Choco launch placed in the week before 15 Jan).
* **Create:** pick a topic or type one, choose channels, Generate. Each draft is checked against the brand rules.
* **Review:** everything that needs a human, problems first. Edit, Approve & schedule, Reject.
* **Results:** what went out, what failed and why, link clicks, email opens, best performers.
* **Channels:** connection health, LinkedIn reconnect, subscriber list.

## Tests

```bash
python -m pytest tests -q         # 50 tests, ~3s, no real accounts needed
```

`tests/test_failure_drills.py` runs the worker against a fake Telegram/LinkedIn/Resend (`tests/fake_platform.py`) and proves: retry on 5xx, backoff, give-up + alert, revoked/expired token stops and holds the queue and recovers on reconnect, 8 simultaneous workers never double-post, a platform that never answers is **not** retried, a crashed worker's post is flagged not re-sent, email resumes without re-sending chunks.
`scripts/demo_browser.py` drives the real UI with Chrome (create, approve, schedule +10 min, close the browser).

See `BUILD_LOG.md` for decisions, what was tested live and what was not.
