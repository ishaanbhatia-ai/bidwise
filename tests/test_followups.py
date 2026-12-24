from app import db
from tests.conftest import CALLS
from tests.test_app import login, setup_profile


def add(c, title, status=None):
    j = c.post("/api/jobs", json={"title": title, "description": f"{title}: build it in Python with Gemini, two weeks.", "source": "upwork"}).json()
    if status:
        c.patch(f"/api/jobs/{j['id']}", json={"status": status})
    return j["id"]


def test_winning_proposals_teach_new_pitches(client):
    login(client)
    setup_profile(client)
    won = add(client, "Invoice OCR bot")
    client.patch(f"/api/jobs/{won}", json={"status": "won", "proposal": "Your finance team retypes 300 invoices a week. WINNING-PITCH-MARKER"})
    add(client, "Support chatbot")
    prompt = CALLS[-1][1]
    assert "got replies or won work" in prompt and "WINNING-PITCH-MARKER" in prompt and "[won, upwork, 'Invoice OCR bot']" in prompt
    assert "Do NOT copy their sentences" in prompt


def test_first_job_has_no_examples(client):
    login(client)
    setup_profile(client)
    add(client, "Lead scraper workflow")
    assert "got replies or won work" not in CALLS[-1][1]


def test_followup_timing_and_logging(client):
    login(client)
    setup_profile(client)
    a, b, c = add(client, "A job", "sent"), add(client, "B job", "sent"), add(client, "C job", "sent")
    db.run("UPDATE bw_jobs SET sent_at=now() - interval '4 days' WHERE id=%s", (a,))   # due: first nudge after 3 days
    db.run("UPDATE bw_jobs SET sent_at=now() - interval '1 day' WHERE id=%s", (b,))    # too soon
    db.run("UPDATE bw_jobs SET sent_at=now() - interval '30 days', followups=2, last_followup_at=now() - interval '8 days' WHERE id=%s", (c,))
    f = client.get("/api/followups").json()
    assert [j["id"] for j in f["due"]] == [a] and [j["id"] for j in f["close"]] == [c]

    d = client.post(f"/api/jobs/{a}/followup").json()
    assert d["number"] == 1 and d["days"] == 4 and d["message"].startswith("One more idea")
    assert "Original proposal" in CALLS[-1][1] and "last follow-up" not in CALLS[-1][1]
    client.post(f"/api/jobs/{a}/followup/sent", json={"text": d["message"]})
    assert client.get("/api/followups").json()["due"] == []  # next one only after 7 more days
    db.run("UPDATE bw_jobs SET last_followup_at=now() - interval '8 days' WHERE id=%s", (a,))
    assert [j["id"] for j in client.get("/api/followups").json()["due"]] == [a]
    client.post(f"/api/jobs/{a}/followup")
    assert "last follow-up" in CALLS[-1][1]
    thread = client.get(f"/api/jobs/{a}/thread").json()["messages"]
    assert thread[-1]["kind"] == "me"
    client.patch(f"/api/jobs/{b}", json={"status": "replied"})
    assert client.post(f"/api/jobs/{b}/followup").status_code == 409


def test_insights(client):
    login(client)
    setup_profile(client)
    for i, st in enumerate(["sent", "replied", "won", "lost"]):
        add(client, f"Job {i}", st)
    r = client.get("/api/insights").json()
    up = [x for x in r["by_source"] if x["k"] == "upwork"][0]
    assert up["sent"] == 4 and up["replied"] == 3 and up["won"] == 1 and up["reply_rate"] == 75 and up["win_rate"] == 25
    assert r["by_score"][0]["k"] == "80-100" and r["enough_data"] is False and r["avg_score"]["won"] == 86
