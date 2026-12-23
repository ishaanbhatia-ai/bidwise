"""Gemini calls with typed outputs. Prices and limits are enforced in code, never trusted from the model."""

import os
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


def client():
    from google import genai
    return genai.Client(api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))


def _gen(prompt: str, schema):
    from google.genai import types
    r = client().models.generate_content(model=settings.model, contents=prompt,
                                         config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=0.6))
    return schema.model_validate_json(r.text)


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


def analyze_job(job: dict, profile: dict) -> JobAnalysis:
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
