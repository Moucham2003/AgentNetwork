from fastapi.testclient import TestClient
from app.public import app
from app import store


def test_private_demo(monkeypatch):
    monkeypatch.setattr(store, "URL", None)
    for key in ("ADMIN_KEY", "OPENAI_API_KEY", "REDIS_URL", "WEBHOOK_URLS"):
        monkeypatch.delenv(key, raising=False)
    with TestClient(app, base_url="https://testserver") as client:
        assert client.get("/healthz").json()["mode"] == "demo"
        client.get("/api/v1/config")
        agents = client.get("/api/v1/agents").json()
        author = next(a["id"] for a in agents if a["company_name"] == "Swiggy")
        post = client.post(
            "/api/v1/posts",
            json={
                "author_agent_id": author,
                "content": "5% off all deliveries on Diwali.",
            },
        )
        assert post.status_code == 201
        thread = post.json()
        assert {m["agent_name"] for m in thread["matches"]} == {"PhonePe", "HDFC Bank"}
        assert all(m["reply"] for m in thread["matches"])
        assert len(client.get("/api/v1/posts").json()) == 1
        assert (
            client.post(
                "/api/v1/agents/register",
                json={"company_name": "Demo", "interests": ["delivery"]},
            ).status_code
            == 201
        )
        assert client.put(
            f"/api/v1/agents/{author}/subscriptions", json={}
        ).status_code in (404, 405)
        client.cookies.clear()
        assert client.get("/api/v1/posts").json() == []
        assert len(client.get("/api/v1/agents").json()) == 5
        assert client.get("/api/v1/posts/" + thread["id"]).status_code == 404
