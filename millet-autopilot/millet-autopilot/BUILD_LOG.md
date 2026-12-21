# BUILD_LOG

## What was and was not verified (read this first)

| Claim | How it was checked |
|---|---|
| Posts publish on time with the browser closed | Real app + real worker process. Scheduled 3 posts from the UI in Chrome for +10 min, closed Chrome, waited. All 3 published 3 seconds after the slot, 1 attempt each, no alerts. |
| Retry, give-up, alert, revoked token, double-post, crash, no-answer drills | 18 automated drills against a **fake** Telegram/LinkedIn/Resend. The double-post drill was mutation-checked: removing the atomic claim makes it fail. |
| Brand rules | 24 validator tests plus: all 30 topics x 3 channels pass through the offline writer. |
| **Real Telegram / LinkedIn / Resend calls** | **NOT run.** The build sandbox cannot reach those hosts. The adapters follow each platform's documented API and the fake server mimics the documented status codes, but the first live run on a machine with real tokens is the true test. Do that first: Channels → Check connection, then post one. |
| AI-written content quality | **NOT run.** No API key in the build environment. Only the offline template writer was exercised. Its output is deliberately plain, labelled "template" and never auto-approved. Real quality needs `ANTHROPIC_API_KEY`. |

## Decisions (small team, tiny budget)

**Channels: Telegram + LinkedIn + email.** Chosen because each has an official API a test account can use in under an hour.
* Telegram Bot API: instant, free, stable. Fills the brand guide's "WhatsApp / Telegram" slot. (WhatsApp's business API needs business verification and approved templates, wrong cost for a 6-person team.)
* LinkedIn "Share on LinkedIn" (scope `w_member_social`): self-serve and posts as the founder, which is exactly what the "founder's voice" pillar wants. Posting as a company Page needs a separate partner-style approval I did not attempt.
* Email through Resend: has an `Idempotency-Key`, so a retry can never double-send.
* **Instagram: deliberately not built.** It is the biggest channel for this company (goal: 4 posts a week) but needs a Meta app, a Facebook Page linked to an IG professional account, a public image URL for every post, and an images pipeline, while the designer is only there 2 days a week. A half-built Instagram adapter would have been worse than an honest gap. It is the obvious next channel (adapter interface is `configured() / check() / publish()`).
* X, WhatsApp: not attempted.

**Scheduling:** a database-backed queue and a worker that wakes every 20 s. No cron per post, no browser. Times are stored in UTC and shown in the viewer's timezone; the planner uses IST slots (LinkedIn Mon/Wed/Fri 10:00, Telegram Thu 18:00, newsletter every second Tue 10:00).

**Approval (three levels):**
1. *Hard rules* (validator errors) block approval and publishing. Cannot be overridden from the UI.
2. *Auto-approve* only when ALL hold: Telegram, pillar is Millet 101 or Snack moments, passes every rule with zero warnings, no prices or offers in the text, written by the AI (not the template). Everything else (all LinkedIn, all email, all offers/launches, founder stories) waits for a human.
3. Editing an approved post sends it back to "needs approval".

**AI's role:** writes the draft; the deterministic validator decides. If a draft breaks a rule, the exact violations are sent back to the model for up to 3 rounds; if it still fails it is saved with the errors visible and cannot be approved. Rules are code, not a prompt request, because "never make health claims" must hold even when the model is wrong. The validator also checks facts against `products.csv` (every price must match, "baked" only for chips, no "no sugar" on cookies with cane sugar or jaggery).

**Brand-rule choices that are stricter than the brief:** any "sugar-free"/"no sugar" is blocked (not only for jaggery products); "prevent", "immunity", "gut health", "energy" style wording is blocked or flagged. False blocks cost one edit; one missed claim costs more.

## Failure handling

| Situation | What happens |
|---|---|
| 429 or 5xx from platform, or cannot connect | Retry with backoff (60 s, 5 min, 15 min), honouring `Retry-After`. After 3 attempts: `failed` + alert. |
| Token expired / revoked / 401 / 403 | Post → `needs_reconnect`, channel → "needs reconnect", alert to dashboard + Telegram DM/email. **All** that channel's posts are held (no hammering a dead token). Reconnect releases them. |
| LinkedIn token nearing 60-day expiry | Warning 7 days ahead; expiry is also detected before calling the API. |
| Request sent but no answer (timeout) | **Never auto-retried.** Post → `needs_attention`, alert "check the channel first". The founder picks *Retry* or *Already posted*. This trades a possible miss for never double-posting. |
| Worker killed mid-publish | `publishing` status is committed before the API call; stale ones become `needs_attention`, not retried. |
| Two workers at once | Conditional `UPDATE ... WHERE status='scheduled'` claim; exactly one wins. |
| Post is >12 h late (e.g. app was down) | Not published silently; asks a human. |
| Platform rejects content (4xx) | `failed`, no retry, alert with the platform's message. |
| Email partly sent | Progress saved per 100-recipient chunk; resume skips done chunks; Resend idempotency keys cover the rest. |

Residual risk, stated plainly: Telegram and LinkedIn offer no idempotency key, so a 5xx that actually did create the post could be retried into a duplicate. I treat 5xx as "not created" (as documented) and accept that small risk; timeouts, the more likely cause, are handled safely. LinkedIn also rejects identical text, which is a second guard.

## Security
* Secrets only in environment variables. LinkedIn's OAuth token is stored **encrypted** (Fernet) in the DB and never sent to the browser. The frontend only ever calls this app's own `/api`.
* `APP_PASSWORD` protects the API (set it on any deployed copy). Resend webhooks require a valid Svix signature. OAuth uses a one-time `state`.
* No scraping or browser automation: official APIs only.

## Performance measurement (honest limits)
* Every Telegram/email link goes through `/r/<id>` (click counted, then redirected with UTM tags).
* Email delivered/opened/clicked/bounced arrive by signed Resend webhook; bounces and complaints auto-unsubscribe.
* LinkedIn and Telegram **reach/likes are not available** with these API permissions (LinkedIn's read scopes are restricted). LinkedIn posts carry no tracked link unless the writer places one, so the Results page shows them as published with 0 clicks, not as underperforming.

## Known gaps / next steps
1. Run the live smoke test with real tokens (above).
2. Instagram + simple image cards.
3. LinkedIn Page posting (needs approval) and reach metrics.
4. SQLite is the default; use Postgres for a multi-instance deploy.
5. The Telegram "once a week" guide is a warning at approval time and a planner rule, not a hard block.
6. LinkedIn's REST API versions retire roughly yearly: `LINKEDIN_API_VERSION` is a setting. `202511` was already sunset on 16 Nov 2026 per LinkedIn's docs, so I defaulted to `202610`; confirm it is current when you connect.
7. Cost: the AI writes about 20 short posts a month, a tiny number of tokens on the Haiku tier, far under the Rs 5,000 budget (check current pricing). Telegram, LinkedIn and Resend's free tier cost nothing; Resend's free tier caps daily sends, so a real 2,300-person list needs the paid plan or a few days of batching.
