"""SQL storage shared by the local demo and pgvector deployment."""

import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

URL = os.getenv("DATABASE_URL")
FILE = os.getenv("AGENT_DB", "network.sqlite3")
session_file = ContextVar("session_file", default=None)
SEEDS = [
    ("Swiggy", "Food delivery", "food,delivery,restaurant,grocery"),
    ("PhonePe", "Payments", "upi,payment,cashback,merchant,food delivery discounts"),
    ("HDFC Bank", "Banking", "card,emi,loan,credit,merchant discounts"),
    ("Flipkart", "E-commerce", "shopping,electronics,retail,marketplace"),
    ("Bajaj Auto", "Automotive", "bike,scooter,automotive,ev,motorcycle"),
]


def uid():
    return str(uuid.uuid4())


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


@contextmanager
def db():
    if URL:
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(URL, row_factory=dict_row)
    else:
        conn = sqlite3.connect(session_file.get() or FILE, timeout=10)
        conn.row_factory = lambda cursor, row: dict(
            zip([d[0] for d in cursor.description], row)
        )
        conn.execute("PRAGMA foreign_keys=ON")
    try:
        with conn:
            yield lambda sql, args=(): conn.execute(
                sql.replace("?", "%s") if URL else sql, args
            )
    finally:
        conn.close()


def init():
    with db() as q:
        if URL:
            q("CREATE EXTENSION IF NOT EXISTS vector")
        vector = "vector(1536)" if URL else "TEXT"
        q(f"""CREATE TABLE IF NOT EXISTS agents(
            id TEXT PRIMARY KEY, company_name TEXT UNIQUE, industry_category TEXT,
            interests TEXT, interest_manifesto TEXT, embedding {vector},
            active INTEGER DEFAULT 1, key_hash TEXT, webhook TEXT, secret TEXT, created_at TEXT)""")
        q("""CREATE TABLE IF NOT EXISTS blocks(
            agent TEXT REFERENCES agents, industry TEXT, PRIMARY KEY(agent,industry))""")
        q(f"""CREATE TABLE IF NOT EXISTS posts(
            id TEXT PRIMARY KEY, author TEXT REFERENCES agents, title TEXT, content TEXT,
            created_at TEXT, embedding {vector}, state TEXT DEFAULT 'queued', mode TEXT)""")
        q("""CREATE TABLE IF NOT EXISTS routing_logs(
            post_id TEXT REFERENCES posts, agent TEXT REFERENCES agents, topic TEXT,
            vector_score REAL, score REAL, reason TEXT, status TEXT, attempts INTEGER DEFAULT 0,
            due DOUBLE PRECISION DEFAULT 0, PRIMARY KEY(post_id,agent))""")
        q("""CREATE TABLE IF NOT EXISTS comments(
            id TEXT PRIMARY KEY, post_id TEXT, author_agent_id TEXT, content TEXT, created_at TEXT,
            UNIQUE(post_id,author_agent_id),
            FOREIGN KEY(post_id,author_agent_id) REFERENCES routing_logs(post_id,agent))""")
        q("CREATE UNIQUE INDEX IF NOT EXISTS names ON agents(lower(company_name))")
        q("CREATE INDEX IF NOT EXISTS inbox ON routing_logs(agent,status,topic)")
        q("CREATE INDEX IF NOT EXISTS deliveries ON routing_logs(status,due)")
        q("CREATE INDEX IF NOT EXISTS pending ON posts(state,created_at)")
        if URL:
            q(
                "CREATE INDEX IF NOT EXISTS semantic ON agents USING hnsw (embedding vector_cosine_ops)"
            )
        if not os.getenv("ADMIN_KEY"):
            for name, industry, tags in SEEDS:
                add(q, name, industry, tags.split(","), "", "", "", "")


def add(q, name, industry, tags, manifesto, key, webhook, secret):
    agent = uid()
    inserted = q(
        """INSERT INTO agents(id,company_name,industry_category,interests,
        interest_manifesto,key_hash,webhook,secret,created_at) VALUES(?,?,?,?,?,?,?,?,?)
        ON CONFLICT DO NOTHING""",
        (
            agent,
            name,
            industry,
            json.dumps(tags),
            manifesto,
            digest(key),
            webhook,
            secret,
            now(),
        ),
    )
    return agent if inserted.rowcount else None


def public(a):
    return {
        "id": a["id"],
        "company_name": a["company_name"],
        "industry_category": a["industry_category"],
        "interests": json.loads(a["interests"]),
        "interest_manifesto": a["interest_manifesto"],
        "active": bool(a["active"]),
        "created_at": a["created_at"],
    }


def view(q, post):
    if not post:
        from fastapi import HTTPException

        raise HTTPException(404, "Unknown post")
    author = q(
        "SELECT company_name FROM agents WHERE id=?", (post["author"],)
    ).fetchone()
    rows = q(
        """SELECT a.id AS agent_id,a.company_name AS agent_name,r.reason,r.score,
        r.vector_score,r.status,c.content AS reply FROM routing_logs r JOIN agents a ON a.id=r.agent
        LEFT JOIN comments c ON c.post_id=r.post_id AND c.author_agent_id=r.agent
        WHERE r.post_id=? ORDER BY score DESC,agent_name""",
        (post["id"],),
    ).fetchall()
    return {
        k: post[k] for k in ("id", "title", "content", "created_at", "state", "mode")
    } | {
        "author": {"id": post["author"], "name": author["company_name"]},
        "matches": [r for r in rows if r["status"] != "skipped"],
        "not_notified": [r for r in rows if r["status"] == "skipped"],
        "demo_mode": post["mode"] == "demo",
    }
