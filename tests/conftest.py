import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATABASE_URL", "postgresql://postgres@/postgres?host=/tmp/pg&port=5433")
os.environ["GEMINI_API_KEY"] = "test-key"
os.environ["BIDWISE_PASSWORD"] = "pw-test"
os.environ["SESSION_SECRET"] = "test-secret"
os.environ.pop("VERCEL", None)

from app import ai  # noqa: E402

CALLS = []


def fake_gen(prompt, schema):
    CALLS.append((schema.__name__, prompt))
    if schema is ai.PortalProfile:
        return ai.PortalProfile(headline="AI automation engineer who ships Gemini apps and workflow automations end to end, fast " * 3,
                                overview="I build AI tools. " * 400, skills=[f"skill{i}" for i in range(30)], hourly_rate_usd=5,
                                rate_reasoning="new on platform", portfolio=[ai.PortfolioItem(title="Critiq", one_liner="Grades creative work")],
                                signup_checklist=["Verify email"], tips=["Apply early"])
    if schema is ai.JobAnalysis:
        low = "pay a deposit" in prompt
        return ai.JobAnalysis(fit_score=20 if low else 86, category="fixed project", summary="Build a chatbot", matches=["Gemini"], gaps=[],
                              red_flags=["Asks for payment"] if low else [],
                              price=ai.Price(type="fixed", amount=100, low=80, high=90, reasoning="small"),
                              proposal="Your support inbox is drowning...", questions=["Which CRM?"])
    if schema is ai.Extracted:
        return ai.Extracted(jobs=[ai.ExtractedJob(title="RAG chatbot for law firm", url="https://www.upwork.com/jobs/~01abc", description="Need a RAG bot over 2k PDFs, Python.", budget="$1,500", source="upwork"),
                                  ai.ExtractedJob(title="n8n lead workflow", url="", description="Automate lead capture to HubSpot with n8n.", budget="", source="upwork")])
    if schema is ai.FollowUp:
        return ai.FollowUp(message="One more idea for your contracts bot...", tip="Try LinkedIn if no reply in a week.")
    if schema is ai.ContactPlan:
        return ai.ContactPlan(poster_name="Priya Shah" if "Priya Shah" in prompt else "Made Up Person", poster_role="Head of Ops", company="Acme Legal",
                              company_summary="Legal services firm.", best_channel="linkedin", why_channel="Posted on LinkedIn",
                              angle="They drown in PDFs; you built document automation.", linkedin_note="Hi Priya, " + "x" * 400,
                              linkedin_dm="Thanks for connecting...", email_subject="Your contract search bot", email_body="Hi Priya...", follow_up="Quick nudge...")
    if schema is ai.Negotiation:
        return ai.Negotiation(their_position="Wants it cheaper.", leverage=["Clear scope"], risks=["Wants to pay off-platform"] if "WhatsApp" in prompt else [],
                              strategy="trade scope", strategy_why="Keep rate, cut scope.", counter=ai.Counter(type="fixed", amount=150, reasoning="Smaller first phase."),
                              replies=[ai.Reply(label=f"Option {i}", text=f"Reply {i}") for i in range(5)])
    raise AssertionError(schema)


@pytest.fixture(autouse=True)
def fake_gemini(monkeypatch):
    CALLS.clear()
    monkeypatch.setattr(ai, "_gen", fake_gen)


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app import db
    from app.main import app
    db.run("TRUNCATE bw_messages, bw_jobs, bw_portal_profiles, bw_events, login_attempts CASCADE")
    db.run("UPDATE bw_profile SET cv_text='', keywords='[]', min_hourly=25, target_hourly=45, min_fixed=250")
    with TestClient(app) as c:
        yield c
