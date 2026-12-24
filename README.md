# Bidwise · freelance copilot

Finds freelance work, scores it against your profile, prices it above your floor, and drafts the proposal. **You** press send.

| Piece | How |
|---|---|
| Portal profiles | Your CV → a ready-to-paste profile for 10 portals (Upwork, Fiverr, LinkedIn, Freelancer.com, Toptal, Contra, Braintrust, Arc.dev, Wellfound, Gun.io), each in that portal's style and length limits, with a sign-up checklist. Limits and the rate floor are enforced in code. |
| Job intake | Freelancer.com public projects API (daily Vercel Cron + button) · paste any job-alert email and every job in it is extracted · add a job by hand. Deduped by source id or link. |
| Scoring | Gemini returns a typed analysis: fit 0-100, matches, gaps, scam red flags, price (never below your minimums), proposal, questions to ask. |
| Find the person | Pulls poster, role and company from the post (never guesses a name), researches the company with Gemini's Google Search grounding, lists emails/links already in the post and search links, and drafts a LinkedIn note (≤280 chars), DM, cold email and follow-up. Flags when a marketplace post should be answered on-platform. |
| Negotiate | Paste the client's reply: their position, your leverage, risks (off-platform payment, unpaid tests), a strategy, a counter that never goes below your minimum, and 3 replies. Each round and the reply you sent are kept as history for the next round. |
| Upwork official API | OAuth2 connect (`UPWORK_CLIENT_ID`, `UPWORK_CLIENT_SECRET`, callback `/api/accounts/upwork/callback`; scopes "Common Entities - Read-Only Access" and "Read marketplace Job Postings"), encrypted tokens, `marketplaceJobPostingsSearch` with your keywords, daily via Vercel Cron, with a core-fields fallback if optional fields aren't permitted. |
| Follow-ups | Sent proposals with no reply get a nudge after 3 days and a last one 7 days later (each adds one new idea, not "just checking in"), then a prompt to close them. Logged in the job's thread. |
| Learning from wins | New proposals are written with up to 3 of your proposals that won or got replies as style examples (structure and tone, never their facts). Insights show reply and win rates by fit score, type of work and portal. |
| Pipeline | ready → sent → replied → won/lost, with reply rate, win rate and earnings per source. |

**Deliberately not automated:** account creation and sending applications or messages. Upwork, LinkedIn and others ban automated applying and scraping; a human send keeps accounts safe and proposals better.

## Stack
FastAPI on Vercel (Python), Neon Postgres (tables prefixed `bw_`, so it can share a free database), Gemini via `google-genai` with Pydantic response schemas, one static HTML front end.

## Environment
`DATABASE_URL` (or `POSTGRES_URL`), `GEMINI_API_KEY`, `BIDWISE_PASSWORD`, optional `SESSION_SECRET`, `CRON_SECRET`, `BIDWISE_MODEL`, `BIDWISE_MAX_ANALYSES` (default 8 per import, to protect the free Gemini quota).

## Develop
```
pip install -e ".[dev]"
DATABASE_URL=postgresql://... pytest -q
uvicorn app.main:app --reload
```
