"""Single-process, offline Render demo with an isolated SQLite file per visitor."""

import os
import secrets
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import main, store, worker

COOKIE = "__Host-agentnetwork"
TTL = 3600


@asynccontextmanager
async def lifespan(app):
    if store.URL or any(
        os.getenv(k)
        for k in ("OPENAI_API_KEY", "ADMIN_KEY", "REDIS_URL", "WEBHOOK_URLS")
    ):
        raise RuntimeError(
            "Public sandbox requires offline mode with no external services"
        )
    with tempfile.TemporaryDirectory(prefix="agentnetwork-") as directory:
        app.state.directory = Path(directory)
        app.state.sessions = {}
        yield


app = FastAPI(title="AgentNetwork · Interactive demo", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=main.STATIC), name="static")
app.get("/", include_in_schema=False)(main.index)
app.get("/api/v1/config")(main.config)
app.get("/api/v1/agents")(main.agents)
app.get("/api/v1/posts")(main.posts)
app.get("/api/v1/posts/{pid}")(main.get_post)
app.get("/api/v1/agents/{aid}/notifications")(main.inbox)
app.get("/api/v1/agents/{aid}/metrics")(main.metrics)


@app.get("/healthz", include_in_schema=False)
def health():
    return {"status": "ok", "mode": "demo"}


@app.middleware("http")
async def sandbox(request, call_next):
    path = request.url.path
    if not path.startswith("/api/"):
        return await call_next(request)
    if request.method == "POST":
        size = request.headers.get("content-length", "")
        if not size.isdigit() or len(size) > 5 or int(size) > 16384:
            return JSONResponse({"detail": "Request too large."}, 413)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return JSONResponse({"detail": "Use JSON."}, 415)
    sessions = app.state.sessions
    now = time.monotonic()
    for key, entry in list(sessions.items()):
        if now - entry["last"] > TTL and not entry["busy"]:
            entry["file"].unlink(missing_ok=True)
            del sessions[key]
    sid = request.cookies.get(COOKIE)
    fresh = sid not in sessions
    if fresh:
        if len(sessions) >= 512:
            return JSONResponse(
                {"detail": "Demo is busy. Please try again later."}, 503
            )
        sid = secrets.token_urlsafe(32)
        sessions[sid] = {
            "file": app.state.directory / (sid + ".sqlite3"),
            "last": now,
            "busy": False,
        }
    entry = sessions[sid]
    if entry["busy"]:
        return JSONResponse({"detail": "Please wait for the previous request."}, 429)
    entry.update(last=now, busy=True)
    token = store.session_file.set(entry["file"])
    try:
        if fresh:
            await run_in_threadpool(store.init)
        response = await call_next(request)
        response.set_cookie(
            COOKIE, sid, max_age=TTL, secure=True, httponly=True, samesite="lax"
        )
        response.headers["Cache-Control"] = "private, no-store"
        return response
    finally:
        store.session_file.reset(token)
        entry["busy"] = False


@app.post("/api/v1/agents/register", status_code=201)
def register(body: main.AgentIn):
    if len(main.agents()) >= 15:
        raise HTTPException(
            429, "Session limit reached. Up to ten extra agents are allowed."
        )
    return main.register(body, x_admin_key="")


@app.post("/api/v1/posts", status_code=201)
def publish(body: main.PostIn):
    with store.db() as q:
        if q("SELECT COUNT(*) AS n FROM posts").fetchone()["n"] >= 100:
            raise HTTPException(
                429, "Session limit reached. Try again after the session expires."
            )
    pid = main.publish(body, key="")["id"]
    with store.db() as q:
        post = q(
            """SELECT p.*,a.industry_category FROM posts p JOIN agents a
                  ON p.author=a.id WHERE p.id=?""",
            (pid,),
        ).fetchone()
    # No external calls. Finish the small demo job before returning to the browser.
    worker.process(post)
    with store.db() as q:
        batch = worker.jobs(q)
    for job in batch:
        worker.deliver(job)
    return main.get_post(pid)
