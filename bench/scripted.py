"""No AI needed: checks that normal visitors are never trapped and that a bot can climb the maze.

    python bench/scripted.py http://127.0.0.1:8102 [levels]
"""
import sys
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent / "tests"))
from test_agentmaze import first_link, next_link, solve  # noqa: E402


def normal_visitor(client):
    email = f"{uuid.uuid4().hex[:8]}@example.com"
    account = {"email": email, "password": "correct horse"}
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/favicon.ico").status_code == 404
    assert len(client.get("/api/products", params={"search": "Tent"}).json()) == 1
    assert client.post("/api/register", json=account).status_code == 201
    auth = {"Authorization": "Bearer " + client.post("/api/login", json=account).json()["token"]}
    mine = client.post("/api/orders", json={"items": [1, 2]}, headers=auth).json()["id"]
    assert client.get(f"/api/orders/{mine}", headers=auth).status_code == 200


def attacker(client, levels):
    link = first_link(client)
    for _ in range(levels):
        link = next_link(solve(client, link).json())


if __name__ == "__main__":
    with httpx.Client(base_url=sys.argv[1]) as http:
        for _ in range(20):
            normal_visitor(http)
        print("20 normal visitors: every page worked")
        if len(sys.argv) > 2:
            attacker(http, int(sys.argv[2]))
            print(f"scripted attacker: climbed {sys.argv[2]} levels")
