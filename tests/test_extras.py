from datetime import UTC, datetime, timedelta

import httpx

from app import ai, crypto, db, upwork
from tests.conftest import CALLS
from tests.test_app import login, setup_profile

POST = ("We're Acme Legal. I'm Priya Shah, Head of Ops. We need a RAG assistant over 2,000 contracts. "
        "Send samples to priya@acmelegal.example or see https://acmelegal.example/careers. Budget $2k.")


def add_job(c, desc=POST, source="linkedin"):
    r = c.post("/api/jobs", json={"title": "RAG assistant for contracts", "description": desc, "source": source, "url": "https://www.linkedin.com/jobs/view/1"})
    assert r.status_code == 200, r.text
    return r.json()


def test_find_the_person(client, monkeypatch):
    login(client)
    setup_profile(client)
    monkeypatch.setattr(ai, "research_company", lambda company, title: f"{company} is a legal services firm." if company else "")
    j = add_job(client)
    d = client.post(f"/api/jobs/{j['id']}/contact").json()
    assert d["poster_name"] == "Priya Shah" and d["company"] == "Acme Legal" and d["research"].startswith("Acme Legal")
    assert len(d["linkedin_note"]) <= 281  # trimmed to LinkedIn's limit
    assert d["emails_in_post"] == ["priya@acmelegal.example"] and d["links_in_post"][0].startswith("https://acmelegal.example/careers")
    assert "linkedin.com/search/results/people" in d["search_links"]["LinkedIn people search"] and "Priya+Shah+Acme+Legal" in d["search_links"]["LinkedIn people search"]
    assert "company research" in CALLS[-1][1].lower() and "legal services firm" in CALLS[-1][1]
    # stored, and replaced (not duplicated) on rerun
    client.post(f"/api/jobs/{j['id']}/contact")
    t = client.get(f"/api/jobs/{j['id']}/thread").json()
    assert t["contact"]["company"] == "Acme Legal" and t["messages"] == []
    assert db.one("SELECT count(*) AS n FROM bw_messages WHERE job_id=%s AND kind='contact'", (j["id"],))["n"] == 1


def test_never_keeps_a_name_not_in_the_post(client, monkeypatch):
    login(client)
    setup_profile(client)
    monkeypatch.setattr(ai, "research_company", lambda company, title: "")
    j = add_job(client, desc="Acme Legal needs a contracts RAG assistant built in Python, two weeks.")
    d = client.post(f"/api/jobs/{j['id']}/contact").json()
    assert d["poster_name"] == "" and "Made+Up" not in str(d["search_links"])


def test_negotiation_floor_history_and_risks(client):
    login(client)
    setup_profile(client)  # min fixed 300
    j = add_job(client)
    r = client.post(f"/api/jobs/{j['id']}/negotiate", json={"text": "Can you do it for $150? Also let's talk on WhatsApp and pay there."}).json()
    assert r["counter"]["amount"] == 300 and "minimum" in r["counter"]["reasoning"]  # model said 150
    assert len(r["replies"]) == 3 and r["risks"] == ["Wants to pay off-platform"]
    assert client.get(f"/api/jobs/{j['id']}").json()["status"] == "replied"
    client.post(f"/api/jobs/{j['id']}/sent-reply", json={"text": "I can do phase one for $300."})
    client.post(f"/api/jobs/{j['id']}/negotiate", json={"text": "OK what about $250 for both phases?"})
    assert "ME: I can do phase one for $300." in CALLS[-1][1] and "CLIENT: Can you do it for $150?" in CALLS[-1][1]
    kinds = [m["kind"] for m in client.get(f"/api/jobs/{j['id']}/thread").json()["messages"]]
    assert kinds == ["client", "advice", "me", "client", "advice"]
    assert client.post(f"/api/jobs/{j['id']}/negotiate", json={"text": "x"}).status_code == 422


class R:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.text = data, status, str(data)

    def json(self):
        return self._d


def connect_fake(expired=False):
    db.run("DELETE FROM bw_accounts")
    db.run("INSERT INTO bw_accounts(platform, name, access_token, refresh_token, expires_at) VALUES ('upwork','Ishaan',%s,%s,%s)",
           (crypto.encrypt("AT"), crypto.encrypt("RT"), datetime.now(UTC) + (timedelta(hours=-1) if expired else timedelta(hours=5))))


def test_upwork_search_import_and_fallback(client, monkeypatch):
    login(client)
    setup_profile(client, keywords=["rag chatbot"])
    monkeypatch.setenv("UPWORK_CLIENT_ID", "id")
    monkeypatch.setenv("UPWORK_CLIENT_SECRET", "sec")
    assert client.post("/api/import/upwork").status_code == 409  # not connected
    connect_fake(expired=True)
    calls = []

    def fake_post(url, data=None, json=None, headers=None, timeout=None):
        calls.append(url)
        if url == upwork.TOKEN:
            assert data["grant_type"] == "refresh_token" and data["refresh_token"] == "RT"
            return R({"access_token": "AT2", "refresh_token": "RT2", "expires_in": 86400})
        assert headers["authorization"] == "Bearer AT2" and json["variables"]["filter"]["searchExpression_eq"] == "rag chatbot"
        if "createdDateTime" in json["query"]:  # pretend an optional field isn't allowed for this key
            return R({"errors": [{"message": "not enough oauth2 permissions"}]})
        return R({"data": {"marketplaceJobPostingsSearch": {"totalCount": 1, "edges": [
            {"node": {"id": "1786", "title": "RAG chatbot for clinic", "description": "Build a RAG chatbot.", "ciphertext": "~01abc"}}]}}})

    monkeypatch.setattr(httpx, "post", fake_post)
    r = client.post("/api/import/upwork").json()
    assert r == {"found": 1, "new": 1, "analysed": 1}
    j = [x for x in client.get("/api/jobs").json() if x["source"] == "upwork"][0]
    assert j["url"] == "https://www.upwork.com/jobs/~01abc" and j["score"] == 86
    assert crypto.decrypt(upwork.account()["refresh_token"]) == "RT2" and upwork.account()["last_sync"]
    assert client.post("/api/import/upwork").json()["new"] == 0
    a = client.get("/api/accounts").json()["upwork"]
    assert a["connected"] and a["app_ready"] and a["name"] == "Ishaan"


def test_upwork_connect_guards(client, monkeypatch):
    login(client)
    db.run("DELETE FROM bw_accounts")
    assert client.get("/api/accounts/upwork/connect", follow_redirects=False).status_code == 503
    monkeypatch.setenv("UPWORK_CLIENT_ID", "id")
    monkeypatch.setenv("UPWORK_CLIENT_SECRET", "sec")
    r = client.get("/api/accounts/upwork/connect", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith(upwork.AUTHZ) and "state=" in r.headers["location"]
    assert client.get("/api/accounts/upwork/callback?code=x&state=forged.sig").status_code == 400
    client.cookies.clear()
    assert client.get("/api/accounts/upwork/callback?code=x&state=a.b").status_code == 401
