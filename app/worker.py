"""Single dispatcher with durable SQL backlog and optional Redis Streams wakeups."""

import hashlib
import hmac
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

import httpx

from . import intelligence as ai
from . import routing, store

log = logging.getLogger(__name__)
circuits = {}


def hook_allowed(url):
    return url.startswith("https://") and url in os.getenv("WEBHOOK_URLS", "").split(
        ","
    )


def finish(pid, aid, comment):
    with store.db() as q:
        changed = q(
            """UPDATE routing_logs SET status=? WHERE post_id=? AND agent=?
            AND status IN ('pending','notified','retry') AND EXISTS
            (SELECT 1 FROM agents WHERE id=? AND active=1)""",
            ("replied" if comment else "ignored", pid, aid, aid),
        )
        if not changed.rowcount:
            return None
        record = {
            "id": store.uid(),
            "post_id": pid,
            "author_agent_id": aid,
            "content": comment,
            "created_at": store.now(),
        }
        if comment:
            q("INSERT INTO comments VALUES(?,?,?,?,?)", tuple(record.values()))
        return record


def send_hook(agent, event):
    url = agent["webhook"]
    if not hook_allowed(url):
        raise ValueError("Unapproved webhook")
    body = json.dumps(event, separators=(",", ":")).encode()
    stamp = str(int(time.time()))
    signature = hmac.new(
        agent["secret"].encode(), stamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    with httpx.stream(
        "POST",
        url,
        content=body,
        timeout=4,
        follow_redirects=False,
        headers={
            "Content-Type": "application/json",
            "X-Timestamp": stamp,
            "X-Signature": "sha256=" + signature,
        },
    ) as response:
        response.raise_for_status()


def deliver(job):
    pid, aid = job["post_id"], job["agent"]
    with store.db() as q:
        agent = q(
            """SELECT * FROM agents WHERE id=? AND active=1 AND NOT EXISTS
            (SELECT 1 FROM blocks WHERE agent=? AND industry=lower(?))""",
            (aid, aid, job["industry_category"]),
        ).fetchone()
    attempt = job["attempts"]
    due = 0
    if not agent:
        status = "skipped"
    elif circuits.get(aid, 0) > time.time():
        status, due = "retry", circuits[aid]
    else:
        attempt += 1
        try:
            if agent["webhook"]:
                send_hook(
                    agent,
                    {
                        k: job[k]
                        for k in (
                            "post_id",
                            "author",
                            "title",
                            "content",
                            "reason",
                            "score",
                        )
                    },
                )
                status = "notified"
            else:
                reply = ai.respond(
                    job["title"] + " " + job["content"],
                    store.public(agent),
                    job["reason"],
                )
                finish(pid, aid, reply)
                return
        except Exception as exc:
            log.warning("Delivery %s/%s failed (%s)", pid, aid, type(exc).__name__)
            status = "retry" if attempt < 4 else "failed"
            due = time.time() + 2**attempt
            if attempt >= 3:
                circuits[aid] = time.time() + 30
    with store.db() as q:
        q(
            """UPDATE routing_logs SET status=?,attempts=?,due=? WHERE post_id=? AND agent=?
            AND status IN ('pending','retry')""",
            (status, attempt, due, pid, aid),
        )


def jobs(q):
    return q(
        """SELECT r.*,p.author,p.title,p.content,a.industry_category FROM routing_logs r
        JOIN posts p ON p.id=r.post_id JOIN agents a ON a.id=p.author
        WHERE r.status IN ('pending','retry') AND r.due<=? AND p.mode=?
        ORDER BY r.due,p.created_at LIMIT 32""",
        (time.time(), mode()),
    ).fetchall()


def mode():
    return "live" if ai.live() else "demo"


def stream():
    from redis import Redis

    return Redis.from_url(
        os.environ["REDIS_URL"], socket_connect_timeout=1, socket_timeout=2
    )


def signal(pid):
    if os.getenv("REDIS_URL"):
        try:
            stream().xadd("post.published", {"post_id": pid}, maxlen=10000)
        except Exception:
            log.warning("Redis offline, post remains queued in SQL")


def process(post):
    try:
        routing.route(post)
    except Exception as exc:
        log.warning("Routing %s failed (%s)", post["id"], type(exc).__name__)
        with store.db() as q:
            q("UPDATE posts SET state='failed' WHERE id=?", (post["id"],))


def run(stop):
    cursor = "$"
    active = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        while not stop.is_set():
            try:
                for key, future in list(active.items()):
                    if future.done():
                        del active[key]
                        future.result()
                with store.db() as q:
                    posts = q(
                        """SELECT p.*,a.industry_category FROM posts p JOIN agents a ON p.author=a.id
                        WHERE state='queued' AND mode=? ORDER BY p.created_at LIMIT 4""",
                        (mode(),),
                    ).fetchall()
                    batch = jobs(q)
                for post in posts:
                    if post["id"] not in active and len(active) < 8:
                        active[post["id"]] = pool.submit(process, post)
                for job in batch:
                    key = job["post_id"], job["agent"]
                    if key not in active and len(active) < 32:
                        active[key] = pool.submit(deliver, job)
                if os.getenv("REDIS_URL"):
                    events = stream().xread(
                        {"post.published": cursor}, block=400, count=64
                    )
                    if events:
                        cursor = events[0][1][-1][0]
                else:
                    stop.wait(0.2)
            except Exception as exc:
                log.warning("Dispatcher retry (%s)", type(exc).__name__)
                stop.wait(0.8)


@asynccontextmanager
async def lifespan(app):
    store.init()
    stop = threading.Event()
    thread = threading.Thread(target=run, args=(stop,), daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
