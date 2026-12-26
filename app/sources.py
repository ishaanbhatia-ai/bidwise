"""Job feeds. Freelancer.com has a public projects API; other portals arrive as alert emails (pasted now, Gmail later)."""

import hashlib
import re
from datetime import UTC, datetime

import httpx

from . import db
from .portals import PORTALS

FREELANCER_API = "https://www.freelancer.com/api/projects/0.1/projects/active/"


def dedupe_key(source: str, external_id: str | None, url: str | None, title: str, description: str) -> str:
    basis = f"{source}:{external_id}" if external_id else (url.split("?")[0] if url else f"{title}\n{description[:400]}")
    return hashlib.sha256(basis.strip().lower().encode()).hexdigest()[:32]


def insert_job(source, title, description, url=None, external_id=None, budget=None, client=None, posted_at=None):
    """Returns the new job id, or None if we've seen it before."""
    if source not in PORTALS and source not in ("manual", "email", "other"):
        source = "other"
    from psycopg.types.json import Jsonb
    row = db.one("""INSERT INTO bw_jobs(source, external_id, dedupe, url, title, description, budget, client, posted_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (dedupe) DO NOTHING RETURNING id""",
                 (source, external_id, dedupe_key(source, external_id, url, title, description), url, title[:300], description[:20000],
                  Jsonb(budget or {}), Jsonb(client or {}), posted_at))
    return row and row["id"]


def relevance(keywords: list[str], title: str, text: str) -> int:
    """How many of the search phrases appear as whole phrases. Freelancer's search ORs the words of a
    multi-word query ("ai automation" matches anything with "ai"), so every result is re-checked here."""
    hay = f"{title}\n{text}".lower()
    hits = 0
    for kw in keywords:
        k = kw.strip().lower()
        if k and re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", hay):
            hits += 2 if k in title.lower() else 1
    return hits


def search_freelancer(keywords: list[str], limit: int = 30) -> list[dict]:
    """Public search, no login. Returns normalised jobs (not yet stored) that really match a search phrase,
    best matches first."""
    out, seen = [], set()
    for kw in keywords[:8]:
        r = httpx.get(FREELANCER_API, params={"query": kw, "limit": min(limit, 50), "full_description": "true", "job_details": "true",
                                              "sort_field": "time_updated", "project_types[]": ["fixed", "hourly"]}, timeout=20)
        if r.status_code != 200:
            db.log("warn", f"Freelancer.com search for '{kw}' failed: {r.status_code}")
            continue
        for p in (r.json().get("result") or {}).get("projects", []):
            if p.get("id") in seen or p.get("status") not in (None, "active"):
                continue
            seen.add(p.get("id"))
            b = p.get("budget") or {}
            cur = (p.get("currency") or {}).get("code", "USD")
            ts = p.get("time_submitted")
            out.append({
                "source": "freelancer", "external_id": str(p["id"]), "title": p.get("title") or "Untitled",
                "description": p.get("description") or p.get("preview_description") or "",
                "url": f"https://www.freelancer.com/projects/{p['seo_url']}" if p.get("seo_url") else None,
                "budget": {"type": p.get("type", "fixed"), "min": b.get("minimum"), "max": b.get("maximum"), "currency": cur},
                "client": {"country": ((p.get("owner_info") or {}).get("country") or {}).get("name") if isinstance(p.get("owner_info"), dict) else None},
                "posted_at": datetime.fromtimestamp(ts, UTC) if ts else None,
                "skills": [j.get("name") for j in p.get("jobs") or [] if isinstance(j, dict)],
            })
    for j in out:
        j["relevance"] = relevance(keywords, j["title"], j["description"] + " " + " ".join(s or "" for s in j["skills"]))
    out = [j for j in out if j["relevance"] > 0]
    out.sort(key=lambda j: j["relevance"], reverse=True)
    return out
