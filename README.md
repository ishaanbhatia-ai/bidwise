# Bidwise · freelance copilot

Finds freelance work, scores it against your profile, prices it above your floor, and drafts the proposal. **You** press send.

| Piece | How |
|---|---|
| Portal profiles | Your CV → a ready-to-paste profile for 10 portals (Upwork, Fiverr, LinkedIn, Freelancer.com, Toptal, Contra, Braintrust, Arc.dev, Wellfound, Gun.io), each in that portal's style and length limits, with a sign-up checklist. Limits and the rate floor are enforced in code. |
| Job intake | Freelancer.com public projects API (daily Vercel Cron + button) · paste any job-alert email and every job in it is extracted · add a job by hand. Deduped by source id or link. |
| Scoring | Gemini returns a typed analysis: fit 0-100, matches, gaps, scam red flags, price (never below your minimums), proposal, questions to ask. |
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
