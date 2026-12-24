"""Bidwise API (FastAPI): profiles for 10 portals, job intake, scoring, pricing and proposals. Serves the web app too."""

import hmac
import os
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from . import ai, auth, db, sources, upwork
from .config import settings
from .portals import PORTALS, SOURCES

ROOT = Path(__file__).resolve().parent.parent
app = FastAPI(title="Bidwise API", docs_url="/api/docs", openapi_url="/api/openapi.json")
authed = [Depends(auth.require)]
STATUSES = ("new", "ready", "sent", "replied", "won", "lost", "skipped")
app.include_router(upwork.router)
app.include_router(upwork.public)


@app.exception_handler(db.NotConfigured)
async def not_configured(_, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return resp


def _num(row, keys=("min_hourly", "target_hourly", "min_fixed", "won_amount")):
    if row:
        for k in keys:
            if row.get(k) is not None:
                row[k] = float(row[k])
    return row


# ---------------------------------------------------------------- health & auth
@app.get("/api/health")
def health():
    ok = False
    if settings.database_url:
        try:
            db.one("SELECT 1")
            ok = True
        except Exception:
            ok = False
    return {"env": settings.env, "database": ok, "gemini_key": settings.gemini_key, "password_set": bool(settings.password),
            "auth_required": settings.auth_required, "model": settings.model}


class Login(BaseModel):
    password: str = Field(max_length=200)


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    if not settings.password:
        raise HTTPException(503, "Set BIDWISE_PASSWORD in Vercel first.")
    if not auth.check_password(request, body.password):
        raise HTTPException(401, "Wrong password.")
    response.set_cookie(auth.COOKIE, auth.make_session(), max_age=auth.TTL, httponly=True, secure=settings.on_vercel, samesite="lax")
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/api/me", dependencies=authed)
def me():
    return {"ok": True}


# ---------------------------------------------------------------- profile
def profile():
    return _num(db.one("SELECT * FROM bw_profile WHERE id=1"))


class ProfileIn(BaseModel):
    cv_text: str = Field(max_length=30000)
    focus: str = Field(default="", max_length=1000)
    keywords: list[str] = Field(default=[], max_length=12)
    min_hourly: float = Field(default=25, ge=1, le=1000)
    target_hourly: float = Field(default=45, ge=1, le=2000)
    min_fixed: float = Field(default=250, ge=1, le=1e6)
    links: dict[str, str] = Field(default={})


@app.get("/api/profile", dependencies=authed)
def get_profile():
    return profile()


@app.put("/api/profile", dependencies=authed)
def put_profile(body: ProfileIn):
    if body.target_hourly < body.min_hourly:
        raise HTTPException(400, "Target rate can't be below your minimum.")
    kws = [k.strip()[:60] for k in body.keywords if k.strip()]
    links = {k[:30]: v[:300] for k, v in body.links.items() if v.strip()}
    db.run("""UPDATE bw_profile SET cv_text=%s, focus=%s, keywords=%s, min_hourly=%s, target_hourly=%s, min_fixed=%s, links=%s, updated_at=now()
              WHERE id=1""", (body.cv_text, body.focus, Jsonb(kws), body.min_hourly, body.target_hourly, body.min_fixed, Jsonb(links)))
    return profile()


def _need_profile():
    p = profile()
    if len((p or {}).get("cv_text", "").strip()) < 200:
        raise HTTPException(409, "Add your CV on the Profile page first (at least a few paragraphs).")
    if not settings.gemini_key:
        raise HTTPException(503, "Add GEMINI_API_KEY in Vercel first.")
    return p


# ---------------------------------------------------------------- portals
@app.get("/api/portals", dependencies=authed)
def portals():
    made = {r["portal"]: r for r in db.all_("SELECT * FROM bw_portal_profiles")}
    return [{"key": k, **v, "profile": made.get(k)} for k, v in PORTALS.items()]


@app.post("/api/portals/{key}/generate", dependencies=authed)
def generate(key: str):
    if key not in PORTALS:
        raise HTTPException(404, "Unknown portal")
    p = _need_profile()
    try:
        out = ai.build_profile(key, p)
    except Exception as e:
        db.log("error", f"Profile for {key} failed: {e}")
        raise HTTPException(502, f"Gemini couldn't write this profile: {str(e)[:200]}") from e
    db.run("""INSERT INTO bw_portal_profiles(portal, content, model) VALUES (%s,%s,%s)
              ON CONFLICT (portal) DO UPDATE SET content=EXCLUDED.content, model=EXCLUDED.model, generated_at=now()""",
           (key, Jsonb(out.model_dump()), settings.model))
    db.log("ok", f"Wrote {PORTALS[key]['name']} profile")
    return db.one("SELECT * FROM bw_portal_profiles WHERE portal=%s", (key,))


class PortalPatch(BaseModel):
    status: str | None = None
    profile_url: str | None = Field(default=None, max_length=300)
    content: dict | None = None


@app.patch("/api/portals/{key}", dependencies=authed)
def patch_portal(key: str, body: PortalPatch):
    cur = db.one("SELECT * FROM bw_portal_profiles WHERE portal=%s", (key,))
    if not cur:
        raise HTTPException(404, "Generate this profile first")
    if body.status and body.status not in ("draft", "live"):
        raise HTTPException(400, "status must be draft or live")
    if body.profile_url and not body.profile_url.startswith("https://"):
        raise HTTPException(400, "Profile link must start with https://")
    content = cur["content"]
    if body.content is not None:
        content = ai.PortalProfile.model_validate({**content, **body.content}).model_dump()
    db.run("UPDATE bw_portal_profiles SET status=COALESCE(%s,status), profile_url=COALESCE(%s,profile_url), content=%s WHERE portal=%s",
           (body.status, body.profile_url, Jsonb(content), key))
    return db.one("SELECT * FROM bw_portal_profiles WHERE portal=%s", (key,))


# ---------------------------------------------------------------- jobs
def analyze(job_id: int, p=None) -> dict:
    job = db.one("SELECT * FROM bw_jobs WHERE id=%s", (job_id,))
    p = p or _need_profile()
    winners = db.all_("""SELECT source, title, proposal, CASE WHEN status='won' THEN 'won' ELSE 'got a reply' END AS outcome
                         FROM bw_jobs WHERE status IN ('won','replied') AND proposal IS NOT NULL AND id<>%s
                         ORDER BY (status='won') DESC, updated_at DESC LIMIT 3""", (job_id,))
    try:
        a = ai.analyze_job(job, p, winners)
    except Exception as e:
        db.run("UPDATE bw_jobs SET error=%s, updated_at=now() WHERE id=%s", (f"Analysis failed: {str(e)[:200]}", job_id))
        return get_job(job_id)
    db.run("""UPDATE bw_jobs SET analysis=%s, score=%s, proposal=%s, price=%s, error=NULL,
              status=CASE WHEN status='new' THEN 'ready' ELSE status END, updated_at=now() WHERE id=%s""",
           (Jsonb(a.model_dump()), a.fit_score, a.proposal, Jsonb(a.price.model_dump()), job_id))
    return get_job(job_id)


class JobIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    description: str = Field(min_length=20, max_length=20000)
    url: str | None = Field(default=None, max_length=600)
    source: str = "manual"
    budget: str | None = Field(default=None, max_length=120)


@app.post("/api/jobs", dependencies=authed)
def add_job(body: JobIn):
    p = _need_profile()
    if body.url and not body.url.startswith(("https://", "http://")):
        raise HTTPException(400, "Link must start with https://")
    jid = sources.insert_job(body.source, body.title, body.description, url=body.url, budget={"text": body.budget} if body.budget else {})
    if not jid:
        raise HTTPException(409, "You've already added this job.")
    return analyze(jid, p)


class TextIn(BaseModel):
    text: str = Field(min_length=40, max_length=40000)


@app.post("/api/jobs/from-text", dependencies=authed)
def from_text(body: TextIn):
    """Paste a job-alert email (Upwork, LinkedIn, Contra...) and every job in it is added and analysed."""
    p = _need_profile()
    found = ai.extract_jobs(body.text)
    added = []
    for j in found:
        jid = sources.insert_job(j.source, j.title, j.description, url=j.url or None, budget={"text": j.budget} if j.budget else {})
        if jid:
            added.append(jid)
    for jid in added[: settings.max_analyses_per_import]:
        analyze(jid, p)
    db.log("ok", f"Pasted alert: {len(found)} jobs found, {len(added)} new")
    return {"found": len(found), "added": len(added), "analysed": min(len(added), settings.max_analyses_per_import)}


def _import(source: str, jobs: list[dict], p) -> dict:
    new = []
    for j in jobs:
        jid = sources.insert_job(source, j["title"], j["description"], url=j["url"], external_id=j["external_id"],
                                 budget=j["budget"], client=j["client"], posted_at=j["posted_at"])
        if jid:
            new.append(jid)
    for jid in new[: settings.max_analyses_per_import]:
        analyze(jid, p)
    db.log("ok", f"{PORTALS[source]['name']}: {len(jobs)} found, {len(new)} new")
    return {"found": len(jobs), "new": len(new), "analysed": min(len(new), settings.max_analyses_per_import)}


def import_upwork() -> dict:
    p = _need_profile()
    return _import("upwork", upwork.search(p["keywords"] or ["AI automation", "chatbot", "python automation"]), p)


@app.post("/api/import/upwork", dependencies=authed)
def import_upwork_route():
    return import_upwork()


def import_freelancer() -> dict:
    p = _need_profile()
    kws = p["keywords"] or ["AI automation", "chatbot", "python automation"]
    jobs = sources.search_freelancer(kws)
    new = []
    for j in jobs:
        jid = sources.insert_job("freelancer", j["title"], j["description"], url=j["url"], external_id=j["external_id"],
                                 budget=j["budget"], client=j["client"], posted_at=j["posted_at"])
        if jid:
            new.append(jid)
    for jid in new[: settings.max_analyses_per_import]:
        analyze(jid, p)
    db.log("ok", f"Freelancer.com: {len(jobs)} found, {len(new)} new")
    return {"found": len(jobs), "new": len(new), "analysed": min(len(new), settings.max_analyses_per_import)}


@app.post("/api/import/freelancer", dependencies=authed)
def import_freelancer_route():
    return import_freelancer()


@app.get("/api/jobs", dependencies=authed)
def list_jobs(status: str | None = None, min_score: int = 0):
    q, args = """SELECT id, source, url, title, budget, status, score, price, error, found_at, posted_at, sent_at,
                        analysis->>'category' AS category, analysis->>'summary' AS summary
                 FROM bw_jobs WHERE COALESCE(score, 0) >= %s""", [min_score]
    if status:
        if status not in STATUSES:
            raise HTTPException(400, "Unknown status")
        q += " AND status=%s"
        args.append(status)
    return db.all_(q + " ORDER BY (status IN ('new','ready')) DESC, score DESC NULLS LAST, found_at DESC LIMIT 300", tuple(args))


@app.get("/api/jobs/{jid}", dependencies=authed)
def get_job(jid: int):
    j = _num(db.one("SELECT * FROM bw_jobs WHERE id=%s", (jid,)))
    if not j:
        raise HTTPException(404, "Job not found")
    return j


class JobPatch(BaseModel):
    status: str | None = None
    proposal: str | None = Field(default=None, max_length=6000)
    notes: str | None = Field(default=None, max_length=4000)
    won_amount: float | None = Field(default=None, ge=0, le=1e7)


@app.patch("/api/jobs/{jid}", dependencies=authed)
def patch_job(jid: int, body: JobPatch):
    get_job(jid)
    data = body.model_dump(exclude_none=True)
    if "status" in data and data["status"] not in STATUSES:
        raise HTTPException(400, "Unknown status")
    if not data:
        raise HTTPException(400, "Nothing to change")
    sets = ", ".join(f"{k}=%s" for k in data)
    extra = ", sent_at=COALESCE(sent_at, now())" if data.get("status") in ("sent", "replied", "won", "lost") else ""
    db.run(f"UPDATE bw_jobs SET {sets}{extra}, updated_at=now() WHERE id=%s", (*data.values(), jid))
    return get_job(jid)


@app.post("/api/jobs/{jid}/analyze", dependencies=authed)
def reanalyze(jid: int):
    get_job(jid)
    return analyze(jid)


@app.get("/api/stats", dependencies=authed)
def stats():
    s = db.one("""SELECT count(*) AS total,
                         count(*) FILTER (WHERE status IN ('new','ready')) AS to_review,
                         count(*) FILTER (WHERE status='ready' AND score >= 70) AS strong,
                         count(*) FILTER (WHERE status IN ('sent','replied','won','lost')) AS sent,
                         count(*) FILTER (WHERE status IN ('replied','won','lost')) AS replied,
                         count(*) FILTER (WHERE status='won') AS won,
                         COALESCE(sum(won_amount) FILTER (WHERE status='won'), 0)::float AS earned,
                         round(avg(score))::int AS avg_score
                  FROM bw_jobs""")
    s["reply_rate"] = round(100 * s["replied"] / s["sent"]) if s["sent"] else None
    s["win_rate"] = round(100 * s["won"] / s["sent"]) if s["sent"] else None
    s["by_source"] = db.all_("""SELECT source, count(*) AS jobs, count(*) FILTER (WHERE status IN ('sent','replied','won','lost')) AS sent,
                                       count(*) FILTER (WHERE status='won') AS won, round(avg(score))::int AS avg_score
                                FROM bw_jobs GROUP BY source ORDER BY jobs DESC""")
    s["profiles"] = db.one("""SELECT count(*) AS made, count(*) FILTER (WHERE status='live') AS live FROM bw_portal_profiles""")
    s["recent"] = db.all_("SELECT at, level, message FROM bw_events ORDER BY id DESC LIMIT 12")
    s["sources"] = SOURCES
    return s


# ---------------------------------------------------------------- find the person
@app.post("/api/jobs/{jid}/contact", dependencies=authed)
def find_contact(jid: int):
    """Who posted it, what the company does (public web search), and outreach drafts. Never guesses names or emails."""
    import re
    from urllib.parse import quote_plus
    job, p = get_job(jid), _need_profile()
    first = ai.find_contact(job, p, "")
    research = ai.research_company(first.company, job["title"]) if first.company else ""
    plan = ai.find_contact(job, p, research) if research else first
    emails = sorted(set(re.findall(ai.EMAIL_RE, job["description"])))[:5]
    links = [u for u in re.findall(r"https?://[^\s)>\]]+", job["description"]) if "upwork.com" not in u][:5]
    who = " ".join(x for x in (plan.poster_name, plan.company) if x)
    search = {}
    if who:
        search["LinkedIn people search"] = "https://www.linkedin.com/search/results/people/?keywords=" + quote_plus(who)
        search["Google"] = "https://www.google.com/search?q=" + quote_plus(f"{who} linkedin")
    if plan.company:
        search["Company website"] = "https://www.google.com/search?q=" + quote_plus(f"{plan.company} official website")
    data = {**plan.model_dump(), "research": research, "emails_in_post": emails, "links_in_post": links, "search_links": search}
    db.run("DELETE FROM bw_messages WHERE job_id=%s AND kind='contact'", (jid,))
    db.run("INSERT INTO bw_messages(job_id, kind, data) VALUES (%s,'contact',%s)", (jid, Jsonb(data)))
    return data


# ---------------------------------------------------------------- negotiation
class ClientMsg(BaseModel):
    text: str = Field(min_length=5, max_length=6000)


@app.get("/api/jobs/{jid}/thread", dependencies=authed)
def thread(jid: int):
    get_job(jid)
    rows = db.all_("SELECT id, kind, text, data, at FROM bw_messages WHERE job_id=%s ORDER BY id", (jid,))
    return {"contact": next((r["data"] for r in rows if r["kind"] == "contact"), None), "messages": [r for r in rows if r["kind"] != "contact"]}


@app.post("/api/jobs/{jid}/negotiate", dependencies=authed)
def negotiate(jid: int, body: ClientMsg):
    job, p = get_job(jid), _need_profile()
    history = db.all_("SELECT kind, text FROM bw_messages WHERE job_id=%s AND kind IN ('client','me') ORDER BY id", (jid,))
    try:
        n = ai.negotiate(job, p, body.text, history)
    except Exception as e:
        raise HTTPException(502, f"Gemini couldn't read this one: {str(e)[:200]}") from e
    with db.conn() as c, c.transaction():
        c.execute("INSERT INTO bw_messages(job_id, kind, text) VALUES (%s,'client',%s)", (jid, body.text))
        c.execute("INSERT INTO bw_messages(job_id, kind, text, data) VALUES (%s,'advice','',%s)", (jid, Jsonb(n.model_dump())))
        if job["status"] in ("new", "ready", "sent"):
            c.execute("UPDATE bw_jobs SET status='replied', sent_at=COALESCE(sent_at, now()), updated_at=now() WHERE id=%s", (jid,))
    return n.model_dump()


class MyMsg(BaseModel):
    text: str = Field(min_length=1, max_length=6000)


@app.post("/api/jobs/{jid}/sent-reply", dependencies=authed)
def sent_reply(jid: int, body: MyMsg):
    """Log the reply you actually sent, so the next round of advice knows the history."""
    get_job(jid)
    db.run("INSERT INTO bw_messages(job_id, kind, text) VALUES (%s,'me',%s)", (jid, body.text))
    return {"ok": True}


# ---------------------------------------------------------------- follow-ups
FOLLOW_AFTER_DAYS = (3, 7)  # first nudge after 3 days, last one 7 days after that; then suggest closing it


@app.get("/api/followups", dependencies=authed)
def followups():
    """Sent proposals with no reply that are due a nudge, plus ones to close out."""
    rows = db.all_("""SELECT id, source, title, url, sent_at, followups, last_followup_at, score, price,
                             EXTRACT(day FROM now() - COALESCE(last_followup_at, sent_at))::int AS waiting
                      FROM bw_jobs WHERE status='sent' AND sent_at IS NOT NULL ORDER BY sent_at""")
    due, close = [], []
    for r in rows:
        if r["followups"] >= len(FOLLOW_AFTER_DAYS):
            if r["waiting"] >= 7:
                close.append(r)
        elif r["waiting"] >= FOLLOW_AFTER_DAYS[r["followups"]]:
            due.append(r)
    return {"due": due, "close": close}


@app.post("/api/jobs/{jid}/followup", dependencies=authed)
def draft_followup(jid: int):
    job, p = get_job(jid), _need_profile()
    if job["status"] != "sent":
        raise HTTPException(409, "Follow-ups are for proposals you've sent that haven't had a reply.")
    days = max(1, int(db.one("SELECT EXTRACT(epoch FROM now() - COALESCE(last_followup_at, sent_at)) / 86400 AS d FROM bw_jobs WHERE id=%s", (jid,))["d"] or 1))
    f = ai.follow_up(job, p, days, job["followups"])
    return {**f.model_dump(), "number": job["followups"] + 1, "days": days}


class FollowSent(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@app.post("/api/jobs/{jid}/followup/sent", dependencies=authed)
def followup_sent(jid: int, body: FollowSent):
    job = get_job(jid)
    if job["status"] != "sent":
        raise HTTPException(409, "Only for sent proposals without a reply")
    with db.conn() as c, c.transaction():
        c.execute("UPDATE bw_jobs SET followups=followups+1, last_followup_at=now(), updated_at=now() WHERE id=%s", (jid,))
        c.execute("INSERT INTO bw_messages(job_id, kind, text) VALUES (%s,'me',%s)", (jid, body.text))
    return get_job(jid)


@app.get("/api/insights", dependencies=authed)
def insights():
    """What's working: reply and win rates by category, source and fit score, from your own results."""
    def rates(group_sql):
        return db.all_(f"""SELECT {group_sql} AS k, count(*) AS sent,
                                  count(*) FILTER (WHERE status IN ('replied','won','lost')) AS replied,
                                  count(*) FILTER (WHERE status='won') AS won
                           FROM bw_jobs WHERE status IN ('sent','replied','won','lost') GROUP BY 1 HAVING count(*) > 0 ORDER BY 2 DESC""")
    out = {"by_category": rates("COALESCE(analysis->>'category','unscored')"), "by_source": rates("source"),
           "by_score": rates("CASE WHEN score >= 80 THEN '80-100' WHEN score >= 60 THEN '60-79' WHEN score IS NULL THEN 'unscored' ELSE 'under 60' END")}
    for rows in out.values():
        for r in rows:
            r["reply_rate"] = round(100 * r["replied"] / r["sent"]) if r["sent"] else None
            r["win_rate"] = round(100 * r["won"] / r["sent"]) if r["sent"] else None
    order = {"80-100": 0, "60-79": 1, "under 60": 2, "unscored": 3}
    out["by_score"].sort(key=lambda r: order.get(r["k"], 9))
    w = db.one("""SELECT round(avg(score) FILTER (WHERE status='won'))::int AS won, round(avg(score) FILTER (WHERE status='lost'))::int AS lost,
                         count(*) FILTER (WHERE status IN ('won','replied') AND proposal IS NOT NULL) AS examples FROM bw_jobs""")
    out["avg_score"] = {"won": w["won"], "lost": w["lost"]}
    out["learning_from"] = min(w["examples"], 3)
    out["enough_data"] = sum(r["sent"] for r in out["by_source"]) >= 10
    return out


@app.get("/api/cron/daily")
def cron(request: Request):
    """Vercel Cron (Hobby: once a day). Set CRON_SECRET in Vercel; Vercel sends it as a bearer token."""
    secret = os.environ.get("CRON_SECRET")
    if not secret or not hmac.compare_digest(request.headers.get("authorization", ""), f"Bearer {secret}"):
        raise HTTPException(401, "Not allowed")
    out = {}
    for name, fn in (("freelancer", import_freelancer), ("upwork", import_upwork)):
        if name == "upwork" and not upwork.account():
            continue
        try:
            out[name] = fn()
        except HTTPException as e:
            out[name] = {"skipped": e.detail}
    return out


app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
