"""Gemini calls with typed outputs. Prices and limits are enforced in code, never trusted from the model."""

import os
import time
from typing import Literal

from pydantic import BaseModel, Field

from .config import settings
from .portals import PORTALS


class PortfolioItem(BaseModel):
    title: str
    one_liner: str
    link: str = ""


class PortalProfile(BaseModel):
    headline: str
    overview: str
    skills: list[str]
    hourly_rate_usd: int
    rate_reasoning: str
    portfolio: list[PortfolioItem]
    service_packages: list[str] = Field(default_factory=list, description="Fiverr-style tiers or fixed-scope offers; empty if not used")
    signup_checklist: list[str]
    tips: list[str]


class Price(BaseModel):
    type: Literal["hourly", "fixed"]
    amount: float
    low: float
    high: float
    currency: str = "USD"
    reasoning: str


class JobAnalysis(BaseModel):
    fit_score: int = Field(ge=0, le=100)
    category: Literal["fixed project", "hourly contract", "long-term role", "consulting", "outreach lead"]
    summary: str
    matches: list[str]
    gaps: list[str]
    red_flags: list[str]
    price: Price
    proposal: str
    questions: list[str]


_CLIENT = None


def client():
    """One shared client. A throwaway Client gets garbage-collected mid-call, which closes its HTTP session
    ("Cannot send a request, as the client has been closed")."""
    global _CLIENT
    if _CLIENT is None:
        from google import genai
        _CLIENT = genai.Client(api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    return _CLIENT


def _gen(prompt: str, schema):
    from google.genai import types
    cfg = types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=0.6)
    for attempt in range(3):  # Gemini returns 503/429 when busy; a short wait usually clears it
        try:
            r = client().models.generate_content(model=settings.model, contents=prompt, config=cfg)
            return schema.model_validate_json(r.text)
        except Exception as e:
            busy = any(code in str(e) for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED"))
            if not busy or attempt == 2:
                raise
            time.sleep(4 * (attempt + 1))


def _fit(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-") + "…" if n > 120 else cut


def build_profile(portal: str, profile: dict) -> PortalProfile:
    p = PORTALS[portal]
    lim = p["limits"]
    prompt = f"""You write freelance profiles that win work. Write a {p['name']} profile for this person, ready to paste.

Platform style: {p['style']}
Hard limits: headline <= {lim['headline']} characters, overview <= {lim['overview']} characters, at most {lim['skills']} skills.
Use only facts from the CV and links below. Never invent clients, numbers, employers or credentials. If a number would help but isn't given, write the sentence without it.
Write in first person, plain English, no buzzword soup, no emojis.
hourly_rate_usd: a sensible starting rate for this platform and experience, never below {profile['min_hourly']}. Give one line of reasoning.
portfolio: 3-5 items from the CV or links, each with a one-line outcome.
service_packages: only for Fiverr (3 tiers: basic, standard, premium with deliverables and USD price) or for Contra fixed-scope offers; otherwise empty.
signup_checklist: the concrete steps to create and complete this profile on {p['name']} (verification, photo, portfolio uploads, tests), max 8.
tips: 3 platform-specific tips for getting the first job there.

What they want to do: {profile.get('focus') or 'AI automation and AI app development'}
Links: {profile.get('links') or {}}

CV:
{profile['cv_text'][:12000]}"""
    out = _gen(prompt, PortalProfile)
    out.headline = _fit(out.headline, lim["headline"])
    out.overview = _fit(out.overview, lim["overview"])
    out.skills = out.skills[: lim["skills"]]
    out.hourly_rate_usd = max(int(out.hourly_rate_usd), int(float(profile["min_hourly"])))
    return out


def _winners_block(winners) -> str:
    """Proposals that got a reply or won: learn their structure and tone, never reuse their facts."""
    if not winners:
        return ""
    ex = "\n\n".join(f"[{w['outcome']}, {w['source']}, '{w['title'][:80]}']\n{w['proposal'][:900]}" for w in winners[:3])
    return f"""
These proposals by the same freelancer got replies or won work. Match what made them work (opening, length, structure, tone).
Do NOT copy their sentences, and do NOT reuse details that belong to those other jobs.
{ex}
"""


def analyze_job(job: dict, profile: dict, winners: list[dict] | None = None) -> JobAnalysis:
    src = PORTALS.get(job["source"], {"name": job["source"]})
    prompt = f"""You are a sharp freelance business partner. Judge this job for the freelancer below, price it, and write the proposal.

Scoring: 0-100 for how likely they are to win AND deliver well. Penalise vague scope, unrealistic budget, skills they lack, and scam signs
(asks to move off-platform early, asks for payment or personal financial details, crypto-only, "test task" that is real unpaid work).
Pricing rules: never below USD {profile['min_hourly']}/hour or USD {profile['min_fixed']} fixed. Their target is USD {profile['target_hourly']}/hour.
If the client states a budget, price within or slightly above it when the scope justifies it, and explain. Estimate effort to justify fixed prices.
Proposal: for {src['name']}. 90-170 words. Open with the client's actual problem in one line (no "Dear hiring manager", no "I am excited").
Then one specific relevant thing they've built, how they'd approach this job in 2-3 concrete steps, and one smart question. Plain text, no emojis,
no placeholders. Only use facts from the profile. Don't state the price in the proposal unless the platform expects it in the message (Freelancer.com bids do).
questions: 2-4 questions worth asking the client before starting.
{_winners_block(winners)}
Freelancer focus: {profile.get('focus')}
Freelancer CV (facts only from here):
{profile['cv_text'][:8000]}
Links: {profile.get('links')}

Job from {src['name']}:
Title: {job['title']}
Budget: {job.get('budget') or 'not stated'}
Client: {job.get('client') or 'unknown'}
Description:
{job['description'][:8000]}"""
    out = _gen(prompt, JobAnalysis)
    floor = float(profile["min_hourly"]) if out.price.type == "hourly" else float(profile["min_fixed"])
    out.price.amount = max(out.price.amount, floor)
    out.price.low = max(out.price.low, floor)
    out.price.high = max(out.price.high, out.price.amount)
    return out


class ExtractedJob(BaseModel):
    title: str
    url: str = ""
    description: str
    budget: str = ""
    source: str = Field(description="one of: upwork, fiverr, linkedin, freelancer, toptal, contra, braintrust, arc, wellfound, gunio, other")


class Extracted(BaseModel):
    jobs: list[ExtractedJob]


def extract_jobs(text: str) -> list[ExtractedJob]:
    """Turn a pasted job-alert email (or any list of postings) into separate jobs."""
    prompt = f"""This is a job alert email or a pasted list of freelance postings. Extract every distinct job posting.
Keep each description as written (trim marketing footers, unsubscribe text and other jobs). Copy links exactly; leave url empty if none.
Do not invent jobs or details. If there are none, return an empty list.

{text[:20000]}"""
    return _gen(prompt, Extracted).jobs


# ---------------------------------------------------------------- find the person
class ContactPlan(BaseModel):
    poster_name: str = Field(description="Name of the person who posted, only if written in the post; else empty")
    poster_role: str = Field(description="Their role if stated or clearly implied by the post; else empty")
    company: str = Field(description="Hiring company or brand if stated; else empty")
    company_summary: str = Field(description="2-3 sentences on what the company does and why this job matters to them; empty if unknown")
    best_channel: Literal["reply on the portal", "linkedin", "email", "company website"]
    why_channel: str
    angle: str = Field(description="The one specific hook that connects their need to the freelancer's proof")
    linkedin_note: str = Field(description="Connection request note, max 280 characters")
    linkedin_dm: str = Field(description="Message after they accept, 60-120 words")
    email_subject: str
    email_body: str = Field(description="Cold email, 80-150 words, plain text, ends with a low-friction ask")
    follow_up: str = Field(description="Short follow-up to send after 3-4 days without a reply")


EMAIL_RE = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"


def research_company(company: str, job_title: str) -> str:
    """Public web research through Gemini's Google Search grounding. Best effort: returns '' on any failure."""
    if not company:
        return ""
    try:
        from google.genai import types
        r = client().models.generate_content(
            model=settings.model,
            contents=f"In 4 short factual sentences: what does the company '{company}' do, roughly how big is it, what is it focused on lately, "
                     f"and why might it be hiring for '{job_title}'? Say plainly if you can't find it. No speculation about individuals.",
            config=types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0.2))
        return (r.text or "").strip()[:1500]
    except Exception:
        return ""


def find_contact(job: dict, profile: dict, research: str) -> ContactPlan:
    prompt = f"""You help a freelancer reach the person behind a job post, professionally and without being pushy.
From the post, extract the poster's name, role and company ONLY if they appear in the post (never guess a name).
Pick the best channel: if the post is on a marketplace (Upwork, Freelancer, Fiverr, Contra) the reply belongs on the portal, and off-platform contact
before a contract can break that portal's rules, so say "reply on the portal" and still write the messages for later use.
Write messages that reference one concrete thing from the post and one relevant thing the freelancer built (facts only from the CV).
No flattery, no emojis, no "I came across your post". linkedin_note must be under 280 characters.

Company research from public web search (may be empty or say it found nothing):
{research or "none"}

Freelancer CV (facts only from here):
{profile['cv_text'][:6000]}
Links: {profile.get('links')}

Job ({job['source']}): {job['title']}
{job['description'][:7000]}"""
    out = _gen(prompt, ContactPlan)
    out.linkedin_note = _fit(out.linkedin_note, 280)
    if out.poster_name and out.poster_name.lower() not in job["description"].lower():
        out.poster_name = ""  # never keep a name that isn't in the post
    return out


# ---------------------------------------------------------------- negotiation
class Counter(BaseModel):
    type: Literal["hourly", "fixed"]
    amount: float
    currency: str = "USD"
    reasoning: str


class Reply(BaseModel):
    label: str = Field(description="e.g. Hold firm, Trade scope, Meet partway, Walk away politely")
    text: str


class Negotiation(BaseModel):
    their_position: str = Field(description="What the client is really asking for and why, in 1-2 sentences")
    leverage: list[str] = Field(description="What works in the freelancer's favour")
    risks: list[str] = Field(description="What to watch out for (scope creep, payment risk, off-platform pressure)")
    strategy: Literal["hold firm", "trade scope", "meet partway", "walk away"]
    strategy_why: str
    counter: Counter
    replies: list[Reply] = Field(description="Exactly 3 ready-to-send replies with different approaches")


def negotiate(job: dict, profile: dict, client_message: str, history: list[dict]) -> Negotiation:
    price = job.get("price") or {}
    floor_h, floor_f = float(profile["min_hourly"]), float(profile["min_fixed"])
    hist = "\n".join(f"{m['kind'].upper()}: {m['text'][:800]}" for m in history[-8:]) or "none"
    prompt = f"""You are a calm, experienced freelance negotiator helping the freelancer reply to a client.
Rules: never go below USD {floor_h}/hour or USD {floor_f} fixed. Prefer trading scope, timeline or milestones over cutting rate.
If the client pushes to move off-platform, pay outside the platform, or do unpaid "test" work, flag it as a risk and keep replies on-platform.
Replies: short (40-110 words), warm, confident, specific to this job, no grovelling, no emojis, no invented facts.
Exactly 3 replies with clearly different approaches. counter: the price you recommend now.

Original quote: {price or 'none'}
Job ({job['source']}): {job['title']}
{job['description'][:4000]}

Conversation so far:
{hist}

Client's latest message:
{client_message[:4000]}

Freelancer CV (facts only):
{profile['cv_text'][:3000]}"""
    out = _gen(prompt, Negotiation)
    floor = floor_h if out.counter.type == "hourly" else floor_f
    if out.counter.amount < floor:
        out.counter.amount = floor
        out.counter.reasoning += f" (raised to your minimum of USD {floor:g})"
    out.replies = out.replies[:3]
    return out


class FollowUp(BaseModel):
    message: str = Field(description="40-90 words")
    tip: str = Field(description="One line on timing or what to try if this one gets no reply")


def follow_up(job: dict, profile: dict, days: int, n: int) -> FollowUp:
    prompt = f"""Write follow-up number {n + 1} for a freelance proposal sent {days} days ago with no reply.
Be brief and useful: add one new, specific idea or small insight about their project (not "just checking in"), keep it friendly,
make it easy to say yes (a short call, or a small first milestone). No guilt, no pressure, no emojis, no invented facts.
{"This is the last follow-up: close the loop politely and leave the door open." if n >= 1 else ""}

Job ({job['source']}): {job['title']}
{job['description'][:3000]}

Original proposal:
{(job.get('proposal') or '')[:1500]}

Freelancer CV (facts only):
{profile['cv_text'][:2500]}"""
    return _gen(prompt, FollowUp)
