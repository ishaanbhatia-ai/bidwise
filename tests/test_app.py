import httpx

from app import ai, portals
from tests.conftest import CALLS

CV = ("Ishaan Bhatia. Automation Manager - AI at Jaro Education since 2024. Built Critiq, a Gemini evaluator for creative work, "
      "and Cutline, an AI clipping studio. BYJU'S media automation 2020-2023: document to slides automation. ") * 3


def login(c):
    assert c.post("/api/login", json={"password": "pw-test"}).status_code == 200


def setup_profile(c, **kw):
    body = {"cv_text": CV, "focus": "AI automation", "keywords": ["ai automation", "chatbot"], "min_hourly": 30, "target_hourly": 50, "min_fixed": 300, **kw}
    r = c.put("/api/profile", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_auth_and_health(client):
    assert client.get("/api/health").json()["gemini_key"] is True
    assert client.get("/api/jobs").status_code == 401
    assert client.post("/api/login", json={"password": "nope"}).status_code == 401
    login(client)
    assert client.get("/api/jobs").json() == []


def test_profile_rules(client):
    login(client)
    assert client.post("/api/portals/upwork/generate").status_code == 409  # no CV yet
    assert client.put("/api/profile", json={"cv_text": CV, "min_hourly": 50, "target_hourly": 30}).status_code == 400
    p = setup_profile(client, links={"portfolio": "https://ishaanbhatia-ai.github.io/portfolio/v2/", "github": " "})
    assert p["min_hourly"] == 30 and p["links"] == {"portfolio": "https://ishaanbhatia-ai.github.io/portfolio/v2/"}


def test_portal_profiles_respect_limits_and_rate_floor(client):
    login(client)
    setup_profile(client)
    ps = client.get("/api/portals").json()
    assert len(ps) == 10 and sum(p["tier"] == "big" for p in ps) == 5
    for key in ("upwork", "fiverr"):
        r = client.post(f"/api/portals/{key}/generate")
        assert r.status_code == 200, r.text
        c = r.json()["content"]
        lim = portals.PORTALS[key]["limits"]
        assert len(c["headline"]) <= lim["headline"] and len(c["overview"]) <= lim["overview"] and len(c["skills"]) == lim["skills"]
        assert c["hourly_rate_usd"] == 30  # model said 5, floor is 30
    assert "Never invent" in CALLS[0][1] and "Ishaan Bhatia" in CALLS[0][1]
    assert client.patch("/api/portals/upwork", json={"status": "live", "profile_url": "http://x"}).status_code == 400
    r = client.patch("/api/portals/upwork", json={"status": "live", "profile_url": "https://www.upwork.com/freelancers/~01", "content": {"headline": "Edited"}}).json()
    assert r["status"] == "live" and r["content"]["headline"] == "Edited"
    assert client.patch("/api/portals/contra", json={"status": "live"}).status_code == 404


def test_job_scoring_pricing_and_pipeline(client):
    login(client)
    setup_profile(client)
    j = client.post("/api/jobs", json={"title": "Customer support chatbot", "description": "Build a Gemini chatbot for our support inbox, Python.",
                                       "url": "https://www.upwork.com/jobs/~01", "source": "upwork", "budget": "$500"}).json()
    assert j["status"] == "ready" and j["score"] == 86 and j["proposal"].startswith("Your support")
    assert j["price"]["amount"] == 300 and j["price"]["low"] == 300 and j["price"]["high"] == 300  # model said 100 fixed, floor is 300
    assert client.post("/api/jobs", json={"title": "Customer support chatbot", "description": "Build a Gemini chatbot for our support inbox, Python.",
                                          "url": "https://www.upwork.com/jobs/~01?ref=x", "source": "upwork"}).status_code == 409  # dedupe ignores query
    assert client.post("/api/jobs", json={"title": "x x x", "description": "Some long enough description", "url": "javascript:alert(1)"}).status_code == 400

    r = client.patch(f"/api/jobs/{j['id']}", json={"status": "sent", "proposal": "Edited pitch"}).json()
    assert r["status"] == "sent" and r["sent_at"] and r["proposal"] == "Edited pitch"
    client.patch(f"/api/jobs/{j['id']}", json={"status": "won", "won_amount": 650})
    scam = client.post("/api/jobs", json={"title": "Easy money", "description": "Scam: pay a deposit to start, crypto only.", "source": "other"}).json()
    assert scam["score"] == 20 and scam["analysis"]["red_flags"]
    s = client.get("/api/stats").json()
    assert s["sent"] == 1 and s["won"] == 1 and s["earned"] == 650 and s["win_rate"] == 100 and s["to_review"] == 1
    assert client.patch(f"/api/jobs/{j['id']}", json={"status": "hired"}).status_code == 400


def test_pasted_alert_email_becomes_jobs(client):
    login(client)
    setup_profile(client)
    r = client.post("/api/jobs/from-text", json={"text": "Upwork: New jobs matching your saved search 'AI automation' ... (2 jobs) unsubscribe"}).json()
    assert r == {"found": 2, "added": 2, "analysed": 2}
    again = client.post("/api/jobs/from-text", json={"text": "Upwork: New jobs matching your saved search 'AI automation' ... (2 jobs) unsubscribe"}).json()
    assert again["added"] == 0
    jobs = client.get("/api/jobs").json()
    assert {j["source"] for j in jobs} == {"upwork"} and all(j["status"] == "ready" for j in jobs)


def test_freelancer_import(client, monkeypatch):
    login(client)
    setup_profile(client, keywords=["chatbot"])

    class R:
        status_code = 200

        def json(self):
            return {"result": {"projects": [
                {"id": 111, "title": "Telegram AI bot", "seo_url": "python/telegram-ai-bot", "description": "Build a chatbot with OpenAI.", "status": "active",
                 "budget": {"minimum": 250, "maximum": 750}, "currency": {"code": "USD"}, "type": "fixed", "time_submitted": 1766500000},
                {"id": 111, "title": "dup", "status": "active"},
                {"id": 222, "title": "Resume design", "description": "Format my CV with AI tools.", "status": "active"}]}}

    seen = {}
    monkeypatch.setattr(httpx, "get", lambda url, params=None, timeout=None: seen.update(params) or R())
    r = client.post("/api/import/freelancer").json()
    assert r == {"found": 1, "new": 1, "analysed": 1} and seen["query"] == "chatbot"
    j = client.get("/api/jobs").json()[0]
    assert j["url"] == "https://www.freelancer.com/projects/python/telegram-ai-bot" and j["budget"]["max"] == 750
    assert client.post("/api/import/freelancer").json()["new"] == 0


def test_cron_requires_secret(client, monkeypatch):
    assert client.get("/api/cron/daily").status_code == 401
    monkeypatch.setenv("CRON_SECRET", "abc")
    assert client.get("/api/cron/daily", headers={"authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/cron/daily", headers={"authorization": "Bearer abc"}).status_code == 200


def test_text_fit_helper():
    assert ai._fit("short", 10) == "short"
    out = ai._fit("word " * 100, 200)
    assert len(out) <= 201 and out.endswith("…")


def test_relevance_drops_loose_matches():
    from app.sources import relevance
    kws = ["ai automation", "rag", "n8n"]
    assert relevance(kws, "Professional resume design", "Uses AI tools for automation of layouts") == 0
    assert relevance(kws, "Drag and drop builder", "Website with drag handles") == 0
    assert relevance(kws, "n8n lead automation", "") == 2
    assert relevance(kws, "Support bot", "Build a RAG pipeline over PDFs") == 1
