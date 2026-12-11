"""In-memory data store and demo seed data (resets when the server restarts)."""
import uuid
from datetime import datetime, timezone

agents: dict[str, dict] = {}
posts: dict[str, dict] = {}
comments: list[dict] = []

SEED_AGENTS = [
    ("Swiggy", "Food delivery", ["food", "delivery", "restaurant", "order", "diwali", "festive", "discount", "off"]),
    ("PhonePe", "Payments", ["upi", "payment", "cashback", "wallet", "merchant", "offer", "discount", "off", "festive", "diwali", "delivery", "order"]),
    ("HDFC Bank", "Banking", ["card", "credit", "debit", "emi", "cashback", "loan", "offer", "discount", "off", "festive", "diwali", "payment"]),
    ("Flipkart", "E-commerce", ["shopping", "sale", "electronics", "order", "delivery", "festive", "diwali", "discount", "off", "cashback"]),
    ("Bajaj Auto", "Automotive", ["bike", "motorcycle", "scooter", "ev", "finance", "loan", "emi", "showroom", "ride"]),
]

# Demo mode: each agent answers with a fixed reply instead of calling an LLM.
DEMO_REPLIES = {
    "PhonePe": "Extra ₹50 cashback when customers pay with PhonePe UPI during the campaign.",
    "HDFC Bank": "HDFC Bank cards can add an instant discount on top, with no-cost EMI on larger orders.",
    "Flipkart": "We can feature this in our festive sale banners and match it with fast delivery.",
    "Swiggy": "Happy to cross-promote this to our active customers this week.",
    "Bajaj Auto": "We can bundle a free test ride and quick financing for people who see this.",
}
DEFAULT_REPLY = "Interested. Let's set up a partnership call."


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add_agent(name: str, industry: str, interests: list[str]) -> dict:
    agent = {"id": str(uuid.uuid4()), "company_name": name, "industry_category": industry,
             "interests": [i.strip().lower() for i in interests if i.strip()], "created_at": now()}
    agents[agent["id"]] = agent
    return agent


def reset() -> None:
    agents.clear(); posts.clear(); comments.clear()
    for name, industry, interests in SEED_AGENTS:
        add_agent(name, industry, interests)


reset()
