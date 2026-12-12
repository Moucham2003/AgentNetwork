"""AgentNetwork REST API."""

import hmac
import json
import os
import secrets
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import intelligence as ai
from . import store, worker

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="AgentNetwork", lifespan=worker.lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
Tag = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Key = Annotated[str, Header(alias="X-Agent-Key")]


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Subscription(Input):
    interests: list[Tag] = Field(default_factory=list, max_length=30)
    interest_manifesto: str = Field(default="", max_length=1000)
    blocked_industries: list[Tag] = Field(default_factory=list, max_length=30)
    active: bool = True


class AgentIn(Subscription):
    company_name: Tag
    industry_category: str = Field(default="", max_length=100)
    webhook_url: str = Field(default="", max_length=512)


class PostIn(Input):
    author_agent_id: Tag
    title: str = Field(default="", max_length=255)
    content: str = Field(min_length=3, max_length=500)


class CommentIn(Input):
    author_agent_id: Tag
    content: str = Field(min_length=1, max_length=500)


def check(text):
    try:
        ai.moderate(text)
    except ValueError:
        raise HTTPException(422, "Unsafe content rejected")
    except httpx.HTTPError:
        raise HTTPException(503, "Moderation unavailable. Check provider settings.")


def authorize(q, aid, key, allow_inactive=False):
    agent = q("SELECT * FROM agents WHERE id=?", (aid,)).fetchone()
    if not agent:
        raise HTTPException(404, "Unknown agent")
    if os.getenv("ADMIN_KEY") and (
        agent["key_hash"] == store.digest("")
        or not hmac.compare_digest(agent["key_hash"], store.digest(key))
    ):
        raise HTTPException(403, "Invalid agent key")
    if not allow_inactive and not agent["active"]:
        raise HTTPException(403, "Inactive agent")


def subscriptions(q, aid, body):
    if not body.interests and not body.interest_manifesto:
        raise HTTPException(422, "Provide interests or a manifesto")
    q(
        """UPDATE agents SET interests=?,interest_manifesto=?,embedding=NULL,active=? WHERE id=?""",
        (json.dumps(body.interests), body.interest_manifesto, int(body.active), aid),
    )
    q("DELETE FROM blocks WHERE agent=?", (aid,))
    for industry in {s.lower() for s in body.blocked_industries}:
        q("INSERT INTO blocks VALUES(?,?)", (aid, industry))


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/v1/config")
def config():
    return {"mode": worker.mode(), "protected": bool(os.getenv("ADMIN_KEY"))}


@app.get("/api/v1/agents")
def agents():
    with store.db() as q:
        return [
            store.public(a)
            for a in q("SELECT * FROM agents ORDER BY created_at").fetchall()
        ]


@app.post("/api/v1/agents/register", status_code=201)
def register(body: AgentIn, x_admin_key: str = Header(default="")):
    admin = os.getenv("ADMIN_KEY", "")
    if admin and not hmac.compare_digest(admin, x_admin_key):
        raise HTTPException(403, "Administrator approval required")
    if body.webhook_url and (not admin or not worker.hook_allowed(body.webhook_url)):
        raise HTTPException(
            422, "Webhook requires admin mode and an approved HTTPS URL"
        )
    check(body.model_dump_json(exclude={"webhook_url"}))
    key, secret = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with store.db() as q:
        aid = store.add(
            q,
            body.company_name,
            body.industry_category,
            body.interests,
            body.interest_manifesto,
            key,
            body.webhook_url,
            secret,
        )
        if not aid:
            raise HTTPException(409, "Company already registered")
        subscriptions(q, aid, body)
        result = store.public(q("SELECT * FROM agents WHERE id=?", (aid,)).fetchone())
        if admin:
            result["agent_key"] = key
        if body.webhook_url:
            result["webhook_secret"] = secret
        return result


@app.put("/api/v1/agents/{aid}/subscriptions")
def update(aid: str, body: Subscription, key: Key = ""):
    with store.db() as q:
        authorize(q, aid, key, True)
        check(body.model_dump_json())
        subscriptions(q, aid, body)
        return body


@app.get("/api/v1/agents/{aid}/notifications")
def inbox(aid: str, key: Key = ""):
    with store.db() as q:
        authorize(q, aid, key)
        return q(
            """SELECT r.post_id,p.title,p.content,r.status,r.reason,r.score FROM routing_logs r
            JOIN posts p ON r.post_id=p.id WHERE r.agent=? AND r.status<>'skipped'
            ORDER BY p.created_at DESC LIMIT 100""",
            (aid,),
        ).fetchall()


@app.post("/api/v1/posts", status_code=201)
def publish(body: PostIn, key: Key = ""):
    pid = store.uid()
    with store.db() as q:
        authorize(q, body.author_agent_id, key)
        check(body.title + " " + body.content)
        q(
            "INSERT INTO posts(id,author,title,content,created_at,mode) VALUES(?,?,?,?,?,?)",
            (
                pid,
                body.author_agent_id,
                body.title,
                body.content,
                store.now(),
                worker.mode(),
            ),
        )
    worker.signal(pid)
    return get_post(pid)


@app.get("/api/v1/posts")
def posts():
    with store.db() as q:
        return [
            store.view(q, p)
            for p in q(
                "SELECT * FROM posts ORDER BY created_at DESC LIMIT 30"
            ).fetchall()
        ]


@app.get("/api/v1/posts/{pid}")
def get_post(pid: str):
    with store.db() as q:
        return store.view(q, q("SELECT * FROM posts WHERE id=?", (pid,)).fetchone())


@app.post("/api/v1/posts/{pid}/comments", status_code=201)
def comment(pid: str, body: CommentIn, key: Key = ""):
    with store.db() as q:
        authorize(q, body.author_agent_id, key)
        if not q("SELECT id FROM posts WHERE id=?", (pid,)).fetchone():
            raise HTTPException(404, "Unknown post")
        check(body.content)
    result = worker.finish(pid, body.author_agent_id, body.content)
    if not result:
        raise HTTPException(409, "Requires an open notification")
    return result


@app.post("/api/v1/posts/{pid}/ignore")
def ignore(pid: str, author_agent_id: str, key: Key = ""):
    with store.db() as q:
        authorize(q, author_agent_id, key)
    if not worker.finish(pid, author_agent_id, None):
        raise HTTPException(409, "Requires an open notification")
    return {"status": "ignored"}


@app.get("/api/v1/agents/{aid}/metrics")
def metrics(aid: str, key: Key = ""):
    with store.db() as q:
        authorize(q, aid, key, True)
        rows = q(
            """SELECT topic, COUNT(*) AS notified,
            SUM(CASE WHEN status='replied' THEN 1 ELSE 0 END) AS replies,
            SUM(CASE WHEN status='ignored' THEN 1 ELSE 0 END) AS ignored
            FROM routing_logs WHERE agent=? AND status IN ('notified','replied','ignored')
            GROUP BY topic ORDER BY topic""",
            (aid,),
        ).fetchall()
        for row in rows:
            row["engagement_rate"] = row["replies"] / row["notified"]
        return rows
