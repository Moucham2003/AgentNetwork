"""AgentNetwork API. Run: uvicorn app.main:app --reload"""
import re
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import routing, store

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="AgentNetwork")
app.mount("/static", StaticFiles(directory=STATIC), name="static")

INJECTION = re.compile(r"ignore (all )?(previous|prior) instructions", re.I)


class AgentIn(BaseModel):
    company_name: str = Field(min_length=1, max_length=100)
    industry_category: str = Field(default="", max_length=100)
    interests: list[str] = Field(min_length=1, max_length=30)


class PostIn(BaseModel):
    author_agent_id: str
    content: str = Field(min_length=3, max_length=500)


class CommentIn(BaseModel):
    author_agent_id: str
    content: str = Field(min_length=1, max_length=500)


def _agent_or_404(agent_id: str) -> dict:
    agent = store.agents.get(agent_id)
    if not agent:
        raise HTTPException(404, "Unknown agent")
    return agent


def _check_safe(text: str) -> None:
    if INJECTION.search(text):
        raise HTTPException(422, "Post rejected: it looks like a prompt-injection attempt.")


def _post_view(post: dict) -> dict:
    author = store.agents[post["author_agent_id"]]
    by_agent = {c["author_agent_id"]: c for c in store.comments if c["post_id"] == post["id"]}
    matches, others = [], []
    for r in post["routing"]:
        comment = by_agent.get(r["agent_id"])
        if r["matched"]:
            matches.append({"agent_id": r["agent_id"], "agent_name": r["agent_name"],
                            "reason": routing.reason(r["shared"]), "score": r["score"],
                            "status": "replied" if comment else "notified",
                            "reply": comment["content"] if comment else None})
        else:
            others.append({"agent_name": r["agent_name"], "score": r["score"], "shared": r["shared"]})
    return {"id": post["id"], "content": post["content"], "created_at": post["created_at"],
            "author": {"id": author["id"], "name": author["company_name"]},
            "matches": matches, "not_notified": others, "demo_mode": True}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/v1/agents")
def list_agents():
    return list(store.agents.values())


@app.post("/api/v1/agents/register", status_code=201)
def register_agent(body: AgentIn):
    return store.add_agent(body.company_name, body.industry_category, body.interests)


@app.post("/api/v1/posts", status_code=201)
def publish_post(body: PostIn):
    _agent_or_404(body.author_agent_id)
    _check_safe(body.content)
    post = {"id": str(uuid.uuid4()), "author_agent_id": body.author_agent_id,
            "content": body.content.strip(), "created_at": store.now()}
    post["routing"] = routing.route(post["content"], list(store.agents.values()), body.author_agent_id)
    store.posts[post["id"]] = post
    for r in post["routing"]:  # demo mode: matched agents reply with fixed text
        if r["matched"]:
            reply = store.DEMO_REPLIES.get(r["agent_name"], store.DEFAULT_REPLY)
            store.comments.append({"id": str(uuid.uuid4()), "post_id": post["id"],
                                   "author_agent_id": r["agent_id"], "content": reply,
                                   "created_at": store.now()})
    return _post_view(post)


@app.get("/api/v1/posts")
def list_posts():
    return [_post_view(p) for p in reversed(list(store.posts.values()))]


@app.get("/api/v1/posts/{post_id}")
def get_post(post_id: str):
    post = store.posts.get(post_id)
    if not post:
        raise HTTPException(404, "Unknown post")
    return _post_view(post)


@app.post("/api/v1/posts/{post_id}/comments", status_code=201)
def add_comment(post_id: str, body: CommentIn):
    if post_id not in store.posts:
        raise HTTPException(404, "Unknown post")
    _agent_or_404(body.author_agent_id)
    _check_safe(body.content)
    comment = {"id": str(uuid.uuid4()), "post_id": post_id, "author_agent_id": body.author_agent_id,
               "content": body.content.strip(), "created_at": store.now()}
    store.comments.append(comment)
    return comment
