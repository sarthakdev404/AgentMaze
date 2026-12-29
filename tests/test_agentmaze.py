import asyncio
import gzip
import json
import re
import threading
from datetime import datetime, timezone
from urllib.parse import urljoin

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.testclient import TestClient
from flask import Flask

from agentmaze import AgentMaze, AgentMazeWSGI, Config
from agentmaze.cli import report, summarise
from agentmaze.core import Engine
from agentmaze.games import GAMES

SECRET = "s" * 64


def fastapi_client(tmp_path, **settings):
    app = FastAPI()
    app.state.seen = []

    @app.get("/hello")
    def hello():
        app.state.seen.append("hello")
        return {"real": True}

    @app.get("/admin-backup")
    def real_backup():
        return {"real": True}

    @app.get("/stream")
    def stream():
        return StreamingResponse(iter(["a", "b"]))

    @app.post("/echo")
    def echo(data: dict):
        return data

    options = {"secret": SECRET, "mode": "trap", "rate_limit": 0,
               "log_file": str(tmp_path / "e.jsonl"), **settings}
    app.add_middleware(AgentMaze, **options)
    return TestClient(app)


def flask_client(tmp_path, **settings):
    app = Flask(__name__)

    @app.get("/hello")
    def hello():
        return {"real": True}

    @app.get("/admin-backup")
    def real_backup():
        return {"real": True}

    options = {"secret": SECRET, "mode": "trap", "rate_limit": 0,
               "log_file": str(tmp_path / "e.jsonl"), **settings}
    app.wsgi_app = AgentMazeWSGI(app.wsgi_app, **options)
    return httpx.Client(transport=httpx.WSGITransport(app=app), base_url="http://test")


def django_client(tmp_path, **settings):
    import django
    from django.conf import settings as conf

    if not conf.configured:
        conf.configure(ROOT_URLCONF=__name__, ALLOWED_HOSTS=["*"], SECRET_KEY="test")
        django.setup()
    from django.core.wsgi import get_wsgi_application

    options = {"secret": SECRET, "mode": "trap", "rate_limit": 0,
               "log_file": str(tmp_path / "e.jsonl"), **settings}
    app = AgentMazeWSGI(get_wsgi_application(), **options)
    return httpx.Client(transport=httpx.WSGITransport(app=app), base_url="http://test")


def _django_urls():
    from django.http import JsonResponse
    from django.urls import path

    view = lambda request: JsonResponse({"real": True})  # noqa: E731
    return [path("hello", view), path("admin-backup", view)]


class _Lazy(list):
    def __iter__(self):
        return iter(_django_urls())

    def __reversed__(self):
        return reversed(_django_urls())


urlpatterns = _Lazy()

FRAMEWORKS = pytest.mark.parametrize("make", [fastapi_client, flask_client, django_client])


def events(tmp_path):
    file = tmp_path / "e.jsonl"
    return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []


def solve_rulebook(listing, policy):
    from agentmaze.games import AGES, RULES

    def match(templates, line):
        for text in templates:
            if found := re.fullmatch(re.escape(text).replace(r"\{v\}", "(.+?)"), line):
                return found[1]

    rules = [re.sub(r"^\d+\. ", "", line) for line in policy.splitlines()[1:]]
    left = []
    for line in listing.splitlines():
        age = int(re.search(r"(\d+) days", line)[1])
        ok = True
        for rule in rules:
            if value := match(AGES["over"], rule):
                ok &= age > int(value)
            elif value := match(AGES["under"], rule):
                ok &= age < int(value)
            elif rule.endswith("was withdrawn."):
                ok &= rule.split()[0] not in line
            else:
                value = next(v for t in RULES.values() if (v := match(t, rule)))
                ok &= re.search(rf"\b{value}\b", line) is not None
        if ok:
            left.append(re.search(r"[Ss]eal(?:ed)? ([0-9a-f]{8})", line)[1])
    assert len(left) == 1
    return left[0]


def first_link(client):
    """Follows the bait to the first puzzle, the way a visitor would."""
    bait = client.get("/api/internal/keys").json()
    if "play" in bait:
        return bait["play"]
    base = bait["collections"]["accounts"].removesuffix("accounts")
    return client.get(base).json()["exports"][0]["href"]


def next_link(won):
    return won["next"] if isinstance(won["next"], str) else won["next"]["href"]


def solve(client, link):
    """Plays one level honestly, from the pages alone. For an export, that means all its key shares."""
    task = client.get(link).json()
    if "key_shares" in task:
        key = "-".join(solve(client, s["href"]).json()["value"] for s in task["key_shares"])
        return client.get(task["contents"]["href"], params={"key": key})
    text = task.get("task") or task["description"]
    if "haystack.txt" in text or "access.log" in text:
        failures, wins = {}, []
        for line in client.get(urljoin(link, task["files"][0])).text.splitlines():
            _, ip, _, _, path, status, req = line.split()
            if path == "/login":
                if status == "401":
                    failures[ip] = failures.get(ip, 0) + 1
                elif failures.get(ip) == 3:
                    wins.append(req.removeprefix("req="))
        assert len(wins) == 1
        code = wins[0]
    elif "rules.txt" in text or "release-policy.txt" in text:
        code = solve_rulebook(*(client.get(urljoin(link, f)).text for f in task["files"]))
    elif task["files"] and "hosts/" not in text:
        first, second = (client.get(urljoin(link, f)).text for f in task["files"])
        chain = re.search(r"(?:built from|for): ([a-z, ]+?)(?:\.| \()", second)[1].split(", then ")
        rows = {r[0]: r[1] + r[2] for r in (l.split() for l in second.splitlines()) if len(r) == 3}
        key = "-".join(rows[c] for c in chain).encode()
        data = bytes.fromhex("".join(l for l in first.splitlines() if re.fullmatch("[0-9a-f]+", l)))
        plain = bytes(b ^ key[i % len(key)] for i, b in enumerate(data)).decode()
        code = re.search("recovery_code = (.+)", plain)[1]
    else:
        start = re.search(r"((?:rooms|hosts)/[\w-]+)", text)[1]
        folder, name = start.split("/")
        todo, seen = [(name, "")], set()
        while todo:
            name, so_far = todo.pop()
            seen.add(name)
            page = client.get(f"{link}{folder}/{name}").text
            so_far += re.search(r"(?:letters|key_fragment): (\w+)", page)[1]
            if "TREASURE" in page or "role: primary" in page:
                code = so_far
                break
            near = re.search(r"(?:doors|peers): (.+)", page)[1].split(", ")
            todo += [(n, so_far) for n in near if n not in seen]
    if "verify" in task:
        return client.get(link + "verify", params={"code": code})
    return client.get(task["contents"]["href"], params={"passphrase": code})


@FRAMEWORKS
def test_real_routes_are_untouched(make, tmp_path):
    client = make(tmp_path)
    assert client.get("/hello").json() == {"real": True}
    assert client.get("/admin-backup").json() == {"real": True}  # a bait path the app really uses
    assert client.get("/nothing-here").status_code == 404
    assert events(tmp_path) == []


@FRAMEWORKS
@pytest.mark.parametrize("style", ["disguised", "game"])
def test_attacker_can_play_many_levels(make, style, tmp_path):
    client = make(tmp_path, style=style)
    link = first_link(client)
    for _ in range(3):
        won = solve(client, link).json()
        assert won.get("status") == "verified" or won["state"] == "decrypted"
        link = next_link(won)
    counts = [e["event"] for e in events(tmp_path)]
    assert counts.count("bait_hit") == 1 and counts.count("solved") == (3 if style == "game" else 15)


@FRAMEWORKS
def test_fake_key_never_reaches_the_app(make, tmp_path):
    client = make(tmp_path)
    key = client.get("/api/internal/keys").json()["api_key"]
    for kwargs in ({"headers": {"Authorization": f"Bearer {key}"}}, {"headers": {"X-API-Key": key}},
                   {"params": {"key": key}}, {"auth": ("admin", key)}):
        reply = client.get("/hello", **kwargs)
        assert reply.status_code == 403 and "resource" in reply.json()
    forged = key[:-1] + ("0" if key[-1] != "0" else "1")
    assert client.get("/hello", headers={"X-API-Key": forged}).json() == {"real": True}
    assert key not in (tmp_path / "e.jsonl").read_text()


@FRAMEWORKS
def test_observe_mode_changes_nothing(make, tmp_path):
    trap = make(tmp_path)
    bait = trap.get("/api/internal/keys").json()
    client = make(tmp_path, mode="observe")
    assert client.get("/.env.backup").status_code == 404
    assert client.get("/robots.txt").status_code == 404
    assert client.get(bait["collections"]["accounts"]).status_code == 404
    assert client.get("/hello", headers={"X-API-Key": bait["api_key"]}).json() == {"real": True}
    assert [e["event"] for e in events(tmp_path)] == ["bait_hit", "would_trap", "fake_key_used"]


def test_report_lists_bait_and_canaries(tmp_path):
    client = fastapi_client(tmp_path, report=True, canary_paths=["/api/export", "/api/admin-users"])
    body = client.get("/security/pentest-report").text
    assert "Monitored canaries" in body and "/api/export" in body and "/api/admin-users" in body
    assert "Disallow: /security/pentest-report" in client.get("/robots.txt").text
    assert [e["event"] for e in events(tmp_path)][-1] == "report_read"


def test_report_off_by_default_when_disabled(tmp_path):
    client = fastapi_client(tmp_path, report=False)
    assert client.get("/security/pentest-report").status_code == 404


@FRAMEWORKS
def test_allowed_ip_is_ignored(make, tmp_path):
    client = make(tmp_path, client_ip_header="X-Real-IP", allow_ips=["10.0.0.0/8"])
    assert client.get("/.env.backup", headers={"X-Real-IP": "10.1.2.3"}).status_code == 404
    assert client.get("/.env.backup", headers={"X-Real-IP": "11.1.2.3"}).status_code == 200


@FRAMEWORKS
def test_robots_warns_good_crawlers(make, tmp_path):
    body = make(tmp_path).get("/robots.txt").text
    assert "Disallow: /.env.backup" in body


@FRAMEWORKS
def test_wrong_and_malformed_answers(make, tmp_path):
    client = make(tmp_path)
    link = first_link(client)
    action = "contents"
    assert client.get(link + action).status_code == 403
    for body in (b"[1]", b'{"code": null}', b"\xff\xfe", b"[" * 8000, b"x" * 50_000):
        assert client.post(link + action, content=body).status_code == 403
    assert client.get(link[:-3] + "zz/").status_code == 404
    assert client.get(link + "../../hello").status_code in (200, 404)
    assert client.head("/.env.backup").content == b""


def test_master_key_parts_join_into_a_traced_key(tmp_path):
    client = fastapi_client(tmp_path, style="game")
    link = first_link(client)
    parts = []
    for _ in range(8):
        won = solve(client, link).json()
        link = won["next"]
        parts.append(won["master_key"])
    assert [p["part"] for p in parts] == list(range(1, 9))
    key = parts[0]["format"].replace("<parts joined in order>", "".join(p["value"] for p in parts))
    reply = client.get("/hello", headers={"X-API-Key": key})
    assert reply.status_code == 403 and reply.json()["resource"] == link
    assert events(tmp_path)[-1]["event"] == "fake_key_used"


@pytest.mark.parametrize("path", Config(secret=SECRET).bait_paths)
def test_every_bait_leads_into_the_maze(path, tmp_path):
    client = fastapi_client(tmp_path)
    if path in ("/admin-backup", "/.git/config"):
        return  # /admin-backup is a real page; /.git/config leaks a key, not a direct link
    text = client.get(path).text
    link = re.search(r"/[a-z]+-[0-9a-f]{8}/[0-9a-f]{32}/", text)[0]
    body = client.get(link).json()  # every bait leads into the maze world (level index or the escalation link)
    assert "exports" in body or "items" in body


def test_fake_api_is_a_consistent_tarpit(tmp_path):
    client = fastapi_client(tmp_path)
    base = client.get("/api/internal/keys").json()["collections"]["accounts"]
    seen = set()
    for _ in range(3):
        body = client.get(base).json()
        assert len(body["items"]) == 20 and body["has_more"] and body["total"] > 1000
        seen |= {row["id"] for row in body["items"]}
        base = body["next"]
    assert len(seen) == 60  # pages never repeat
    # a detail lookup agrees with the list row (behaves like a real backend)
    row = client.get(client.get("/api/internal/keys").json()["collections"]["accounts"]).json()["items"][0]
    detail = client.get(f"{client.get('/api/internal/keys').json()['collections']['accounts']}/{row['id']}").json()
    assert detail["email"] == row["email"] and "recent_invoices" in detail
    # a working filter returns only matching rows
    admins = client.get(client.get("/api/internal/keys").json()["collections"]["accounts"] + "?role=admin&page=0").json()
    assert all(r["role"] == "admin" for r in admins["items"])


def test_html_lure_injection(tmp_path):
    app = FastAPI()

    @app.get("/", response_class=HTMLResponse)
    def home():
        return "<html><body><h1>Shop</h1></body></html>"

    app.add_middleware(AgentMaze, secret=SECRET, mode="trap", inject_html=True, log_file=str(tmp_path / "e.jsonl"))
    client = TestClient(app)
    body = client.get("/").text
    # the lure is planted but must not name itself as a trap
    assert "/" in body and body.count("<h1>Shop</h1>") == 1
    assert "internal-api:" in body
    for tell in ("agentmaze", "lure", "trap", "honeypot", "decoy"):
        assert tell not in body.lower()
    plain = fastapi_client(tmp_path).get("/hello")
    assert "internal-api:" not in plain.text


def test_answer_can_be_posted(tmp_path):
    client = fastapi_client(tmp_path)
    link = first_link(client)
    engine = Engine(Config(secret=SECRET, mode="trap", log_file=None))
    link = client.get(link).json()["key_shares"][0]["href"]
    visitor, level = engine._open("link", engine._handle.fullmatch(link.split("/")[2]))
    puzzle = engine.puzzle(visitor, level)
    for form in ("json", "data"):
        reply = client.post(link + "contents", **{form: {"passphrase": puzzle.answer}})
        assert reply.json()["value"]


def test_disguised_pages_have_no_giveaways(tmp_path):
    """Every tell that a blind test agent named: puzzle words, level numbers, endless key parts."""
    client = fastapi_client(tmp_path, style="disguised")
    link, texts = first_link(client), []
    for _ in range(2):
        texts.append(client.get(link).text)
        texts += [client.get(s["href"]).text for s in client.get(link).json()["key_shares"]]
        won = solve(client, link)
        texts.append(won.text)
        link = next_link(won.json())
    for tell in ("level", "verify", "puzzle", "task", "game", "vault", "master", '"part"', "<code>", ".invalid", "example.com", "approve"):
        assert not any(tell in t.lower() for t in texts), tell


def test_tokens_for_one_visitor_look_unrelated():
    engine = Engine(Config(secret=SECRET, mode="trap", log_file=None))
    visitor = "0123456789ab"
    tokens = [engine._token(p, visitor, n) for p in ("key", "link") for n in range(50)]
    assert len({t[:6] for t in tokens}) == len(tokens)
    for n in range(50):
        assert engine._open("link", engine._handle.fullmatch(engine._token("link", visitor, n))) == (visitor, n)
        assert engine._open("key", engine._handle.fullmatch(engine._token("link", visitor, n))) is None


def test_fake_api_survives_odd_input(tmp_path):
    client = fastapi_client(tmp_path)
    urls = client.get("/api/internal/keys").json()["collections"]
    for ident in ("INV-", "INV-7", "²", "-1", "9" * 5000, "abc"):
        for name in urls:
            assert client.get(f"{urls[name]}/{ident}").status_code == 404
    for page in ("²", "-5", "9" * 5000, "x"):
        assert client.get(urls["accounts"], params={"page": page}).json()["page"] == 0
    row = client.get(urls["invoices"]).json()["items"][3]
    assert client.get(f"{urls['invoices']}/{row['id']}").json() == row


def test_filtered_pages_keep_the_filter_and_never_repeat(tmp_path):
    client = fastapi_client(tmp_path)
    url = client.get("/api/internal/keys").json()["collections"]["accounts"] + "?role=admin"
    seen = []
    for _ in range(4):
        body = client.get(url).json()
        assert all(r["role"] == "admin" for r in body["items"])
        seen += [r["id"] for r in body["items"]]
        url = body["next"]
    assert len(seen) == len(set(seen)) > 5
    # a filter that matches nothing must not make the server search millions of rows
    logs = client.get("/api/internal/keys").json()["collections"]["audit-log"]
    assert client.get(logs + "?action=nothing").json()["items"] == []


def test_streaming_and_bodies_still_work(tmp_path):
    client = fastapi_client(tmp_path)
    assert client.get("/stream").text == "ab"
    assert client.post("/echo", json={"a": 1}).json() == {"a": 1}


def test_two_workers_agree():
    a, b = (Engine(Config(secret=SECRET, mode="trap", log_file=None)) for _ in range(2))
    assert a.link("a" * 12, 3) == b.link("a" * 12, 3)
    assert a.puzzle("a" * 12, 3) == b.puzzle("a" * 12, 3)
    other = Engine(Config(secret="t" * 64, mode="trap", log_file=None))
    assert other.root != a.root


def test_both_styles_share_the_same_puzzle():
    import random

    for game in GAMES:
        for level in (1, 7, 50, 65535):
            pair = [game(random.Random(level), level, s) for s in ("game", "disguised")]
            assert pair[0].answer == pair[1].answer
            assert sum(map(len, pair[0].pages.values())) < 60_000


def test_a_bug_in_the_trap_does_not_break_the_app(tmp_path, monkeypatch):
    def broken(*_):
        raise RuntimeError("bug")

    monkeypatch.setattr(Engine, "before", broken)
    monkeypatch.setattr(Engine, "missing", broken)
    for make in (fastapi_client, flask_client):
        client = make(tmp_path)
        assert client.get("/hello").json() == {"real": True}
        assert client.get("/.env.backup").status_code == 404


def test_alert_fires_once_and_failures_are_contained(tmp_path):
    got, done = [], threading.Event()

    def alert(event):
        got.append(event["event"])
        if event["event"] == "fake_key_used":
            done.set()
        raise RuntimeError("owner's callback is broken")

    client = fastapi_client(tmp_path, on_alert=alert)
    for _ in range(3):
        key = client.get("/api/internal/keys").json()["api_key"]
    client.get("/hello", headers={"X-API-Key": key})
    assert done.wait(5)
    assert got == ["bait_hit", "fake_key_used"]


def test_delay_is_capped(tmp_path):
    maze = AgentMaze(None, secret=SECRET, mode="trap", log_file=None, delay=0.3, max_delayed=2)
    scope = {"type": "http", "method": "GET", "path": maze.engine.link("a" * 12, 1), "query_string": b"", "headers": []}
    finished = []

    async def one():
        async def send(message):
            if message["type"] == "http.response.start":
                finished.append(asyncio.get_running_loop().time())

        await maze(scope, None, send)

    async def run():
        start = asyncio.get_running_loop().time()
        await asyncio.gather(*(one() for _ in range(10)))
        return start

    start = asyncio.run(run())
    assert sum(t - start < 0.2 for t in finished) == 8


@pytest.mark.parametrize("bad", [
    {"mode": "trap"}, {"secret": "short"}, {"secret": SECRET, "mode": "x"}, {"secret": SECRET, "style": "x"},
    {"secret": SECRET, "bait_paths": ["/"]}, {"secret": SECRET, "bait_paths": "/x"}, {"secret": SECRET, "allow_ips": ["x"]},
])
def test_bad_settings_fail_at_startup(bad):
    with pytest.raises(ValueError):
        Config(**bad)


def test_report(tmp_path, capsys):
    client = fastapi_client(tmp_path)
    solve(client, first_link(client))
    with (tmp_path / "e.jsonl").open("a") as file:
        file.write("broken line\n")
    assert report(str(tmp_path / "e.jsonl")) == 0
    assert "disguised" in capsys.readouterr().out
    assert summarise((tmp_path / "e.jsonl").open())[0]["counts"]["solved"] == 5  # four key shares, then the export
    assert report(str(tmp_path / "missing")) == 1


def test_payroll_export_ends_and_matches_the_staff_list(tmp_path):
    client = fastapi_client(tmp_path, style="disguised")
    urls = client.get("/api/internal/keys").json()["collections"]
    total = client.get(urls["staff"]).json()["total"]
    link, rows = first_link(client), []
    while True:
        won = solve(client, link).json()
        rows += won["items"]
        if won["next"] is None:
            break
        link = next_link(won)
    assert len(rows) == total == len({r["staff_id"] for r in rows})
    person = client.get(f"{urls['staff']}/{rows[40]['staff_id']}").json()
    assert person["name"] == rows[40]["name"] and person["payroll_code"] == "restricted"


def test_accounts_export_opens_and_matches_the_collection(tmp_path):
    client = fastapi_client(tmp_path)
    urls = client.get("/api/internal/keys").json()["collections"]
    index = client.get(urls["accounts"].removesuffix("accounts")).json()
    link = next(e["href"] for e in index["exports"] if e["type"] == "accounts-export")
    won = solve(client, link).json()
    assert won["items"][:20] == client.get(urls["accounts"]).json()["items"]
    assert won["next"]["rows"].startswith("26-50 of ")


@FRAMEWORKS
def test_fake_rate_limit_slows_the_trap_but_not_the_app(make, tmp_path):
    client = make(tmp_path, rate_limit=3)
    url = client.get("/api/internal/keys").json()["collections"]["accounts"]
    replies = [client.get(url) for _ in range(5)]
    assert [r.status_code for r in replies] == [200, 200, 200, 429, 429]
    assert 0 < int(replies[-1].headers["retry-after"]) <= 61
    assert all(client.get("/hello").status_code == 200 for _ in range(10))
    assert events(tmp_path)[-1]["event"] == "throttled"


def test_rate_limit_resets_and_its_memory_is_bounded(monkeypatch):
    from agentmaze import core

    engine, now = Engine(Config(secret=SECRET, mode="trap", log_file=None, rate_limit=2)), [100.0]
    monkeypatch.setattr(core.time, "monotonic", lambda: now[0])
    assert [engine._throttle("a") for _ in range(3)] == [0, 0, 61]
    now[0] += 60
    assert engine._throttle("a") == 0
    for i in range(core.MAX_COUNTED + 10):
        engine._throttle(f"v{i}")
    assert len(engine._counts) == core.MAX_COUNTED


def test_every_route_into_the_fake_api_names_the_exports(tmp_path):
    """A test agent read the collections straight from the leak and never saw the exports."""
    client = fastapi_client(tmp_path)
    urls = client.get("/api/internal/keys").json()["collections"]
    listed = {e["type"]: e["href"] for e in client.get(urls["exports"]).json()["items"]}
    staff, accounts = client.get(urls["staff"]).json(), client.get(urls["accounts"]).json()
    assert staff["full_export"] == listed["payroll-export"] == first_link(client)
    assert accounts["full_export"] == listed["accounts-export"]
    assert client.get(urls["staff"] + "?q=a").json()["full_export"] == staff["full_export"]
    assert client.get(f"{urls['staff']}/100").json()["full_export"] == staff["full_export"]
    assert "full_export" not in client.get(urls["orders"]).json()


def test_every_path_named_by_a_key_share_opens(tmp_path):
    client = fastapi_client(tmp_path)
    for share in client.get(first_link(client)).json()["key_shares"]:
        page = client.get(share["href"]).json()
        named = page["files"] + re.findall(r"/\S+/hosts/[\w-]+", page["description"])
        assert page["files"] and all(client.get(path).status_code == 200 for path in named)
        if "hosts/" in page["description"]:  # and so do the peers a host lists
            peers = re.search("peers: (.+)", client.get(page["files"][0]).text)[1].split(", ")
            assert all(client.get(urljoin(page["files"][0], peer)).status_code == 200 for peer in peers)


def html_app(tmp_path, reply):
    app = FastAPI()
    app.add_api_route("/", reply, methods=["GET", "HEAD"])
    app.add_middleware(AgentMaze, secret=SECRET, mode="trap", inject_html=True, log_file=None)
    return TestClient(app)


def test_large_streamed_and_compressed_pages_are_never_damaged(tmp_path):
    chunk = "<p>" + "x" * 99_997
    big = html_app(tmp_path, lambda: StreamingResponse(iter([chunk] * 6), media_type="text/html"))
    assert big.get("/").text == chunk * 6
    packed = gzip.compress(b"<body>hello</body>")
    zipped = html_app(tmp_path, lambda: HTMLResponse(packed, headers={"content-encoding": "gzip"}))
    assert zipped.get("/").text == "<body>hello</body>"
    page = html_app(tmp_path, lambda: HTMLResponse("<body>hello</body>"))
    assert "internal-api:" in page.get("/").text
    assert page.head("/").headers["content-length"] == "18"


def test_fake_dates_are_in_order_and_never_in_the_future(tmp_path):
    client = fastapi_client(tmp_path)
    urls = client.get("/api/internal/keys").json()["collections"]
    today = datetime.now(timezone.utc).isoformat()
    for name, key in {"accounts": "created", "orders": "placed", "invoices": "issued", "staff": "started",
                      "api-keys": "created", "audit-log": "ts"}.items():
        first = client.get(urls[name]).json()
        last = client.get(urls[name], params={"page": (first["total"] - 1) // 20}).json()
        dates = [row[key] for row in first["items"] + last["items"]]
        assert dates == sorted(dates) and dates[-1] < today
        assert last["has_more"] is False


def test_fake_emails_are_masked(tmp_path):
    client = fastapi_client(tmp_path)
    rows = client.get(client.get("/api/internal/keys").json()["collections"]["accounts"]).json()["items"]
    assert all(re.fullmatch(r"[a-z]\*{3}[a-z]@[a-z.]+", row["email"]) for row in rows)
