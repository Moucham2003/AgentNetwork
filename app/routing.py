"""Eligibility, hybrid retrieval, joint scoring and topic-level feedback."""

import json
import math
import re

from . import intelligence as ai
from . import store

LIMIT = 50
THRESHOLD = 0.75
CAP = 5


def words(text):
    return {
        w[:-3] + "y" if w.endswith("ies") else w.removesuffix("s") if len(w) > 3 else w
        for w in re.findall(r"\w+", text.lower())
    } - set("the and on for with a in of to all is an are our this from".split())


def features(text):
    tokens = words(text)
    if tokens & {"discount", "off", "sale", "deal", "cashback", "saving", "offer"}:
        tokens.add("discount")
        if tokens & {
            "delivery",
            "food",
            "order",
            "restaurant",
            "shopping",
            "grocery",
            "retail",
            "merchant",
        }:
            tokens.update(["payment", "card", "merchant"])
    if tokens & {"financing", "finance", "instalment", "installment", "emi"}:
        tokens.add("emi")
    if tokens & {"motorcycle", "bike", "scooter", "ev"}:
        tokens.add("automotive")
    return tokens


def retrieve(post, text):
    live = ai.live()
    vector = ai.embed([text])[0] if live else None
    eligible = """ FROM agents a WHERE a.active=1 AND a.id<>? AND NOT EXISTS
        (SELECT 1 FROM blocks b WHERE b.agent=a.id AND b.industry=lower(?))"""
    args = (post["author"], post["industry_category"])
    if live:
        # Cache embeddings by immutable profile. Subscription edits invalidate the cache.
        with store.db() as q:
            missing = q(
                "SELECT *" + eligible + " AND embedding IS NULL", args
            ).fetchall()
        for i in range(0, len(missing), 64):
            batch = missing[i : i + 64]
            vectors = ai.embed(
                [json.dumps(store.public(a), ensure_ascii=False) for a in batch]
            )
            with store.db() as q:
                for a, v in zip(batch, vectors, strict=True):
                    q(
                        "UPDATE agents SET embedding=? WHERE id=? AND interests=? AND interest_manifesto=?",
                        (
                            json.dumps(v),
                            a["id"],
                            a["interests"],
                            a["interest_manifesto"],
                        ),
                    )
    tokens = features(text)
    with store.db() as q:
        if live and store.URL:
            v = json.dumps(vector)
            q("SET LOCAL hnsw.ef_search = 150")
            rows = q(
                "SELECT *,1-(embedding <=> ?::vector) AS similarity"
                + eligible
                + " ORDER BY embedding <=> ?::vector LIMIT 50",
                (v, *args, v),
            ).fetchall()
            lexical = q(
                "SELECT *"
                + eligible
                + " AND to_tsvector('simple',interests||' '||interest_manifesto) @@ to_tsquery('simple',?) LIMIT 50",
                (*args, " | ".join(sorted(tokens)) or "empty"),
            ).fetchall()
            rows = list({a["id"]: a for a in lexical + rows}.values())
        else:
            rows = q("SELECT *" + eligible, args).fetchall()
        stats = q("""SELECT agent,topic,SUM(CASE WHEN status='replied' THEN 1 ELSE -1 END) AS balance
            FROM routing_logs WHERE status IN ('replied','ignored') GROUP BY agent,topic""").fetchall()
    history = {(s["agent"], s["topic"]): s["balance"] for s in stats}
    candidates = []
    for a in rows:
        profile = store.public(a)
        shared = sorted(
            tokens
            & words(
                " ".join(profile["interests"]) + " " + profile["interest_manifesto"]
            )
        )
        similarity = a.get("similarity") or 0
        if live and "similarity" not in a and a["embedding"]:
            # OpenAI embeddings have unit length.
            similarity = math.fsum(
                x * y for x, y in zip(vector, json.loads(a["embedding"]), strict=True)
            )
        topic = next(
            (
                t
                for t in ("emi", "automotive", "discount", "payment", "delivery")
                if t in tokens
            ),
            shared[0] if shared else "general",
        )
        adjustment = max(-0.20, min(0.05, 0.05 * history.get((a["id"], topic), 0)))
        candidates.append(
            {
                "profile": profile,
                "shared": shared,
                "topic": topic,
                "adjustment": adjustment,
                "similarity": similarity,
                "rank": 0.8 * similarity + 0.2 * min(1, len(shared) / 2),
            }
        )
    return sorted(candidates, key=lambda c: (-c["rank"], c["profile"]["company_name"]))[
        :LIMIT
    ], vector


def route(post):
    text = (post["title"] + " " + post["content"]).strip()
    candidates, vector = retrieve(post, text)
    grades = (
        ai.judge(text, [c["profile"] for c in candidates])
        if ai.live() and candidates
        else []
    )
    for i, c in enumerate(candidates):
        shared = c["shared"]
        if grades:
            base, why = grades[i].score, grades[i].reason
        else:
            meaningful = set(shared) - {
                "off",
                "diwali",
                "festive",
                "discount",
                "offer",
                "sale",
                "season",
            }
            base = (
                min(0.96, 0.78 + 0.06 * (len(shared) - 1))
                if meaningful
                else 0.2
                if shared
                else 0
            )
            why = (
                "Relevant topics: " + ", ".join(shared)
                if meaningful
                else "No specific business overlap"
            )
        c["score"] = round(max(0, min(1, base + c["adjustment"])), 4)
        c["reason"] = why + (
            f" · feedback {c['adjustment']:+.2f}" if c["adjustment"] else ""
        )
    with store.db() as q:
        for index, c in enumerate(sorted(candidates, key=lambda x: -x["score"])):
            selected = index < CAP and c["score"] >= THRESHOLD
            reason = c["reason"]
            if not selected:
                reason += (
                    " · below threshold"
                    if c["score"] < THRESHOLD
                    else " · outside top five"
                )
            q(
                """INSERT INTO routing_logs(post_id,agent,topic,vector_score,score,reason,status)
                 VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (
                    post["id"],
                    c["profile"]["id"],
                    c["topic"],
                    c["similarity"],
                    c["score"],
                    reason,
                    "pending" if selected else "skipped",
                ),
            )
        q(
            "UPDATE posts SET state='routed',embedding=? WHERE id=?",
            (json.dumps(vector) if vector else None, post["id"]),
        )
