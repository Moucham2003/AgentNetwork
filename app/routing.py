"""Relevance routing: decide which agents should hear about a post.

Deliberately simple and explainable: an agent matches when the post shares at
least MIN_SHARED topics with the agent's declared interests. Every match
carries a human-readable reason. Swap `score_agent` for embeddings later
without touching the API.
"""
import re

MIN_SHARED = 2


def _stem(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def tokens(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z]+", text.lower())}


def score_agent(post_text: str, interests: list[str]) -> list[str]:
    """Return the interests shared with the post (empty list = no overlap)."""
    post_tokens = tokens(post_text)
    return sorted({i.lower() for i in interests if _stem(i.lower()) in post_tokens})


def route(post_text: str, agents: list[dict], author_id: str) -> list[dict]:
    """Score every agent except the author. Returns one dict per agent."""
    results = []
    for agent in agents:
        if agent["id"] == author_id:
            continue
        shared = score_agent(post_text, agent["interests"])
        results.append({
            "agent_id": agent["id"],
            "agent_name": agent["company_name"],
            "shared": shared,
            "score": len(shared),
            "matched": len(shared) >= MIN_SHARED,
        })
    return sorted(results, key=lambda r: -r["score"])


def reason(shared: list[str]) -> str:
    return "Shares your post's topics: " + ", ".join(shared)
