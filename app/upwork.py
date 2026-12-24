"""Upwork official API: OAuth2 connect, then GraphQL job search (marketplaceJobPostingsSearch).

Setup: request an API key at https://www.upwork.com/developer/keys/apply with scopes
"Common Entities - Read-Only Access" and "Read marketplace Job Postings", callback
https://<app>/api/accounts/upwork/callback, then set UPWORK_CLIENT_ID and UPWORK_CLIENT_SECRET.
Access tokens last 24 h and refresh tokens 2 weeks from last use; the daily cron keeps them alive.
"""

import hashlib
import hmac
import os
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from . import auth, db
from .config import settings
from .crypto import decrypt, encrypt

AUTHZ = "https://www.upwork.com/ab/account-security/oauth2/authorize"
TOKEN = "https://www.upwork.com/api/v3/oauth2/token"
GRAPHQL = "https://api.upwork.com/graphql"
STATE_COOKIE = "bw_up_state"

FULL = """query Search($filter: MarketplaceJobPostingsSearchFilter) {
  marketplaceJobPostingsSearch(marketPlaceJobFilter: $filter, searchType: USER_JOBS_SEARCH, sortAttributes: [{field: RECENCY}]) {
    totalCount
    edges { node { id title description ciphertext createdDateTime amount { displayValue currency } skills { name } client { totalFeedback } } }
  }
}"""
MINIMAL = """query Search($filter: MarketplaceJobPostingsSearchFilter) {
  marketplaceJobPostingsSearch(marketPlaceJobFilter: $filter, searchType: USER_JOBS_SEARCH, sortAttributes: [{field: RECENCY}]) {
    totalCount
    edges { node { id title description ciphertext } }
  }
}"""

router = APIRouter(prefix="/api", dependencies=[Depends(auth.require)])
public = APIRouter(prefix="/api")


def ready():
    return bool(os.environ.get("UPWORK_CLIENT_ID") and os.environ.get("UPWORK_CLIENT_SECRET"))


def account():
    return db.one("SELECT * FROM bw_accounts WHERE platform='upwork'")


def _sig(nonce):
    return hmac.new(settings.session_secret.encode(), ("up:" + nonce).encode(), hashlib.sha256).hexdigest()[:32]


def _redirect(request: Request) -> str:
    base = str(request.base_url).rstrip("/")
    if settings.on_vercel:
        base = base.replace("http://", "https://")
    return base + "/api/accounts/upwork/callback"


def _save(tok: dict):
    exp = datetime.now(UTC) + timedelta(seconds=int(tok.get("expires_in") or 86400) - 120)
    db.run("""UPDATE bw_accounts SET access_token=%s, refresh_token=COALESCE(%s, refresh_token), expires_at=%s, error=NULL WHERE platform='upwork'""",
           (encrypt(tok["access_token"]), encrypt(tok["refresh_token"]) if tok.get("refresh_token") else None, exp))


def access_token() -> str:
    acc = account()
    if not acc:
        raise HTTPException(409, "Connect Upwork first")
    try:
        if acc["access_token"] and acc["expires_at"] and acc["expires_at"] > datetime.now(UTC):
            return decrypt(acc["access_token"])
        refresh = decrypt(acc["refresh_token"])
    except InvalidToken:
        db.run("UPDATE bw_accounts SET error='Stored token unreadable (SESSION_SECRET changed?). Reconnect Upwork.' WHERE platform='upwork'")
        raise HTTPException(409, "Reconnect Upwork") from None
    r = httpx.post(TOKEN, data={"grant_type": "refresh_token", "refresh_token": refresh, "client_id": os.environ["UPWORK_CLIENT_ID"],
                                "client_secret": os.environ["UPWORK_CLIENT_SECRET"]}, timeout=20)
    if r.status_code != 200:
        db.run("UPDATE bw_accounts SET error=%s WHERE platform='upwork'", (f"Upwork refused the refresh ({r.status_code}). Reconnect Upwork.",))
        raise HTTPException(409, "Upwork access expired. Reconnect Upwork.")
    _save(r.json())
    return r.json()["access_token"]


def _query(token, q, variables):
    r = httpx.post(GRAPHQL, json={"query": q, "variables": variables}, timeout=30,
                   headers={"authorization": f"Bearer {token}", "content-type": "application/json"})
    if r.status_code != 200:
        raise HTTPException(502, f"Upwork API {r.status_code}: {r.text[:200]}")
    return r.json()


def search(keywords: list[str], per_keyword: int = 20) -> list[dict]:
    token = access_token()
    out, seen = [], set()
    for kw in keywords[:6]:
        variables = {"filter": {"searchExpression_eq": kw, "pagination_eq": {"first": per_keyword, "after": "0"}}}
        body = _query(token, FULL, variables)
        if body.get("errors"):  # schema drift or missing scope on optional fields: retry with the core fields
            body = _query(token, MINIMAL, variables)
            if body.get("errors"):
                msg = body["errors"][0].get("message", "")
                db.run("UPDATE bw_accounts SET error=%s WHERE platform='upwork'", (f"Upwork search failed: {msg[:200]}",))
                raise HTTPException(502, f"Upwork search failed: {msg[:200]}")
        edges = (((body.get("data") or {}).get("marketplaceJobPostingsSearch") or {}).get("edges")) or []
        for e in edges:
            n = e.get("node") or {}
            if not n.get("id") or n["id"] in seen:
                continue
            seen.add(n["id"])
            cipher = n.get("ciphertext") or ""
            amount = (n.get("amount") or {})
            created = n.get("createdDateTime")
            out.append({"external_id": str(n["id"]), "title": n.get("title") or "Untitled", "description": n.get("description") or "",
                        "url": f"https://www.upwork.com/jobs/{cipher if cipher.startswith('~') else '~' + cipher}" if cipher else None,
                        "budget": {"text": amount.get("displayValue")} if amount.get("displayValue") else {},
                        "client": {"feedback": (n.get("client") or {}).get("totalFeedback")},
                        "posted_at": datetime.fromisoformat(created.replace("Z", "+00:00")) if isinstance(created, str) and "T" in created else None})
    db.run("UPDATE bw_accounts SET last_sync=now(), error=NULL WHERE platform='upwork'")
    return out


@router.get("/accounts")
def accounts():
    acc = account()
    return {"upwork": {"app_ready": ready(), "connected": bool(acc), "name": acc and acc["name"], "connected_at": acc and acc["connected_at"],
                       "last_sync": acc and acc["last_sync"], "error": acc and acc["error"]}}


@router.get("/accounts/upwork/connect")
def connect(request: Request):
    if not ready():
        raise HTTPException(503, "Add UPWORK_CLIENT_ID and UPWORK_CLIENT_SECRET in Vercel first.")
    nonce = secrets.token_urlsafe(24)
    url = AUTHZ + "?" + urlencode({"response_type": "code", "client_id": os.environ["UPWORK_CLIENT_ID"], "redirect_uri": _redirect(request),
                                   "state": f"{nonce}.{_sig(nonce)}"})
    resp = RedirectResponse(url, status_code=302)
    resp.set_cookie(STATE_COOKIE, nonce, max_age=600, httponly=True, secure=settings.on_vercel, samesite="lax")
    return resp


@public.get("/accounts/upwork/callback")
def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    if settings.auth_required and not auth.valid_session(request.cookies.get(auth.COOKIE)):
        raise HTTPException(401, "Sign in to Bidwise first")
    if error:
        return RedirectResponse(f"/?up_error={error[:60]}#accounts", status_code=302)
    nonce = request.cookies.get(STATE_COOKIE) or ""
    if not code or not state or "." not in state:
        raise HTTPException(400, "Missing code or state")
    got, sig = state.split(".", 1)
    if not nonce or not hmac.compare_digest(got, nonce) or not hmac.compare_digest(sig, _sig(nonce)):
        raise HTTPException(400, "State check failed. Start the connection again from Bidwise.")
    r = httpx.post(TOKEN, data={"grant_type": "authorization_code", "code": code, "redirect_uri": _redirect(request),
                                "client_id": os.environ["UPWORK_CLIENT_ID"], "client_secret": os.environ["UPWORK_CLIENT_SECRET"]}, timeout=20)
    if r.status_code != 200 or not r.json().get("refresh_token"):
        raise HTTPException(502, f"Upwork refused the code ({r.status_code})")
    tok = r.json()
    name = None
    try:
        me = _query(tok["access_token"], "query { user { name } }", {})
        name = ((me.get("data") or {}).get("user") or {}).get("name")
    except HTTPException:
        pass
    db.run("""INSERT INTO bw_accounts(platform, name, refresh_token) VALUES ('upwork',%s,%s)
              ON CONFLICT (platform) DO UPDATE SET name=EXCLUDED.name, refresh_token=EXCLUDED.refresh_token, connected_at=now(), error=NULL""",
           (name, encrypt(tok["refresh_token"])))
    _save(tok)
    db.log("ok", "Upwork connected")
    resp = RedirectResponse("/#accounts", status_code=302)
    resp.delete_cookie(STATE_COOKIE)
    return resp


@router.delete("/accounts/upwork")
def disconnect():
    if not db.one("DELETE FROM bw_accounts WHERE platform='upwork' RETURNING platform"):
        raise HTTPException(404, "Upwork isn't connected")
    return {"disconnected": True}
