"""Postgres access. Short-lived connections (serverless-friendly, works with Neon's pooler).
Tables are prefixed bw_ so Bidwise can share a free Neon database with other apps."""

import json
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS bw_profile (
  id          INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),     -- single user
  cv_text     TEXT NOT NULL DEFAULT '',
  focus       TEXT NOT NULL DEFAULT '',                     -- what work they want
  keywords    JSONB NOT NULL DEFAULT '[]',                  -- search terms for job feeds
  min_hourly  NUMERIC(8,2) NOT NULL DEFAULT 25,              -- USD floor, never pitch below
  target_hourly NUMERIC(8,2) NOT NULL DEFAULT 45,
  min_fixed   NUMERIC(10,2) NOT NULL DEFAULT 250,
  links       JSONB NOT NULL DEFAULT '{}',                  -- portfolio, github, linkedin
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS bw_portal_profiles (
  portal      TEXT PRIMARY KEY,
  content     JSONB NOT NULL,
  status      TEXT NOT NULL DEFAULT 'draft',                -- draft | live
  profile_url TEXT,
  generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  model       TEXT
);
CREATE TABLE IF NOT EXISTS bw_jobs (
  id          BIGSERIAL PRIMARY KEY,
  source      TEXT NOT NULL,                                -- portal key
  external_id TEXT,                                         -- id on the source, for dedupe
  dedupe      TEXT NOT NULL UNIQUE,
  url         TEXT,
  title       TEXT NOT NULL,
  description TEXT NOT NULL,
  budget      JSONB NOT NULL DEFAULT '{}',                  -- {type, min, max, currency}
  client      JSONB NOT NULL DEFAULT '{}',                  -- {country, rating, spent, name}
  posted_at   TIMESTAMPTZ,
  found_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  status      TEXT NOT NULL DEFAULT 'new',                  -- new | ready | sent | replied | won | lost | skipped
  score       INT,
  analysis    JSONB,
  proposal    TEXT,
  price       JSONB,                                        -- {type, amount, low, high, currency, reasoning}
  error       TEXT,
  sent_at     TIMESTAMPTZ,
  won_amount  NUMERIC(12,2),
  notes       TEXT,
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS bw_jobs_status ON bw_jobs(status, score DESC);
CREATE TABLE IF NOT EXISTS bw_events (
  id      BIGSERIAL PRIMARY KEY,
  at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  level   TEXT NOT NULL,
  message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bw_messages (                -- negotiation thread and outreach drafts per job
  id      BIGSERIAL PRIMARY KEY,
  job_id  BIGINT NOT NULL REFERENCES bw_jobs(id) ON DELETE CASCADE,
  kind    TEXT NOT NULL,                                  -- client | me | advice | contact
  text    TEXT NOT NULL DEFAULT '',
  data    JSONB,
  at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS bw_messages_job ON bw_messages(job_id, id);
CREATE TABLE IF NOT EXISTS bw_accounts (                -- connected platforms (Upwork); tokens Fernet-encrypted
  platform      TEXT PRIMARY KEY,
  name          TEXT,
  access_token  TEXT,
  refresh_token TEXT NOT NULL,
  expires_at    TIMESTAMPTZ,
  error         TEXT,
  connected_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_sync     TIMESTAMPTZ
);
ALTER TABLE bw_jobs ADD COLUMN IF NOT EXISTS followups INT NOT NULL DEFAULT 0;
ALTER TABLE bw_jobs ADD COLUMN IF NOT EXISTS last_followup_at TIMESTAMPTZ;
CREATE TABLE IF NOT EXISTS login_attempts (
  ip TEXT NOT NULL, ok BOOLEAN NOT NULL, at TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO bw_profile(id) VALUES (1) ON CONFLICT DO NOTHING;
"""
_ready = False


class NotConfigured(RuntimeError):
    pass


@contextmanager
def conn():
    global _ready
    if not settings.database_url:
        raise NotConfigured("No database. In Vercel → Storage, connect a Neon Postgres database.")
    c = psycopg.connect(settings.database_url, row_factory=dict_row, autocommit=True, connect_timeout=10)
    try:
        if not _ready:
            c.execute(SCHEMA)
            _ready = True
        yield c
    finally:
        c.close()


def one(sql, args=()):
    with conn() as c:
        return c.execute(sql, args).fetchone()


def all_(sql, args=()):
    with conn() as c:
        return c.execute(sql, args).fetchall()


def run(sql, args=()):
    with conn() as c:
        c.execute(sql, args)


def log(level, message):
    print(json.dumps({"level": level, "msg": message}), flush=True)
    try:
        run("INSERT INTO bw_events(level, message) VALUES (%s,%s)", (level, message[:500]))
    except Exception:
        pass
