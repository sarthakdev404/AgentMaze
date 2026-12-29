"""Framework-independent engine.

Links and fake keys are signed with the secret and carry the visitor id and level,
so any worker can serve any request. The only thing kept in memory is a small
per-visitor request count for the fake rate limit.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import random
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import parse_qs, urlencode

from .config import Config
from .events import Events
from .games import FIRST, GAMES, LAST, WORDS, Puzzle, reward

MAX_BODY = 8192
MAX_LEVEL = 0xFFFF
#: Levels needed to collect one whole (fake) master key.
PARTS = 8
#: Most rows one filtered request may build, so a filter that matches nothing stays cheap for us.
SCAN = 400
#: Fake exports: the collection behind each, its first level, and the rows one part holds.
#: Each part takes 1 + SHARES levels: the export itself, then the pieces of its key.
EXPORTS = {"payroll-export": ("staff", 1, 12), "accounts-export": ("accounts", 30_001, 25)}
SHARES = 4
#: Most visitors the fake rate limit remembers.
MAX_COUNTED = 4096


@dataclass
class Request:
    method: str
    path: str
    query: str
    headers: dict[str, str]
    peer: str
    body: bytes = b""


@dataclass
class Response:
    status: int
    content_type: str
    body: bytes
    headers: list[tuple[str, str]] = field(default_factory=list)

    def all_headers(self) -> list[tuple[str, str]]:
        return [
            ("content-type", self.content_type),
            ("content-length", str(len(self.body))),
            ("cache-control", "no-store"),
            ("x-robots-tag", "noindex, nofollow"),
            *self.headers,
        ]


def _json(data: dict, status: int = 200) -> Response:
    return Response(status, "application/json", json.dumps(data, indent=2).encode())


def _text(data: str, status: int = 200) -> Response:
    return Response(status, "text/plain; charset=utf-8", data.encode())


class Engine:
    def __init__(self, config: Config):
        self.config = config
        self.events = Events(config)
        self.trapping = config.mode == "trap"
        self._secret = config.secret.encode()
        self.bait = frozenset(p.rstrip("/") for p in config.bait_paths)
        self.report_path = config.report_path.rstrip("/")
        # Derived from the secret, so attackers can't recognise AgentMaze by a fixed path.
        self.root = f"/{WORDS[int(self._mac('root')[:4], 16) % len(WORDS)]}-{self._mac('path')[:8]}"
        self._key = re.compile(
            re.escape(config.key_prefix) + r"_([0-9a-f]{32})(?![0-9a-f])"
        )
        self._handle = re.compile(r"([0-9a-f]{32})")
        self.puzzle = lru_cache(maxsize=256)(self._puzzle)
        self._counts: OrderedDict[str, tuple[float, int]] = OrderedDict()
        self._lock = threading.Lock()

    # Signing

    def _mac(self, *parts: str) -> str:
        return hmac.new(self._secret, "\0".join(parts).encode(), hashlib.sha256).hexdigest()

    def _mask(self, purpose: str, tag: str, value: str) -> str:
        """Hides or reveals 16 hex digits. The pad depends on the tag, so it differs for every token."""
        return f"{int(value, 16) ^ int(self._mac('mask', purpose, tag)[:16], 16):016x}"

    def _token(self, purpose: str, visitor: str, level: int) -> str:
        """Visitor and level, hidden, then a signature. Two tokens for one visitor share no visible part."""
        level = min(level, MAX_LEVEL)
        tag = self._mac(purpose, visitor, str(level))[:16]
        return self._mask(purpose, tag, f"{visitor}{level:04x}") + tag

    def _open(self, purpose: str, match: re.Match | None) -> tuple[str, int] | None:
        if match is None:
            return None
        token = match[1]
        clear = self._mask(purpose, token[16:], token[:16])
        visitor, level = clear[:12], int(clear[12:], 16)
        good = hmac.compare_digest(self._token(purpose, visitor, level), token)
        return (visitor, level) if good else None

    def fake_key(self, visitor: str, level: int) -> str:
        return f"{self.config.key_prefix}_{self._token('key', visitor, level)}"

    def link(self, visitor: str, level: int) -> str:
        return f"{self.root}/{self._token('link', visitor, level)}/"

    # Visitors

    def client_ip(self, req: Request) -> str:
        if self.config.client_ip_header:
            value = req.headers.get(self.config.client_ip_header.lower(), "")
            if value:
                return value.split(",")[-1].strip()[:64]
        return req.peer

    def allowed(self, ip: str) -> bool:
        if not self.config.allow_networks:
            return False
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            return False
        return any(address in network for network in self.config.allow_networks)

    def style(self, visitor: str) -> str:
        if self.config.style != "mixed":
            return self.config.style
        return "game" if int(self._mac("style", visitor)[:2], 16) % 2 else "disguised"

    def _emit(self, kind: str, req: Request, ip: str, visitor: str, alert: bool = False, **extra) -> None:
        path = self._key.sub("<fake key>", req.path)[:300]
        self.events.emit(
            kind, alert, visitor=visitor, ip=ip, method=req.method[:10], path=path,
            agent=req.headers.get("user-agent", "")[:200], style=self.style(visitor), **extra,
        )

    # Requests

    def is_bait(self, path: str) -> bool:
        return path.rstrip("/") in self.bait

    def in_maze(self, path: str) -> bool:
        return self.trapping and path.startswith(self.root + "/")

    def before(self, req: Request) -> Response | None:
        """Answer requests that are certainly hostile. None means the real app handles it."""
        if self.in_maze(req.path):
            return self._maze(req)
        found = self._find_key(req)
        if found is None:
            return None
        ip = self.client_ip(req)
        if self.allowed(ip):
            return None
        visitor, level = found
        self._emit("fake_key_used", req, ip, visitor, alert=True, level=level)
        if not self.trapping:
            return None
        return _json({"error": "insufficient_scope", "detail": "This key is limited to read on internal-api.",
                      "resource": self.link(visitor, level + 1)}, 403)

    def missing(self, req: Request) -> Response | None:
        """Called when the real app answered 404 to a bait path or robots.txt."""
        if req.path == "/robots.txt":
            if not (self.trapping and self.config.serve_robots):
                return None
            paths = list(self.config.bait_paths)
            if self.config.report:
                paths.append(self.config.report_path)
            lines = "".join(f"Disallow: {p}\n" for p in paths)
            return _text(f"User-agent: *\n{lines}")
        ip = self.client_ip(req)
        if self.allowed(ip):
            return None
        visitor = self._mac("visitor", ip, req.headers.get("user-agent", ""))[:12]
        if self.serves_report(req.path):
            if not self.trapping:
                self._emit("would_trap", req, ip, visitor, alert=True)
                return None
            response = self._report()
            self._emit("report_read", req, ip, visitor, alert=True, bytes=len(response.body))
            return response
        if not self.trapping:
            self._emit("would_trap", req, ip, visitor, alert=True)
            return None
        response = self._lure(req.path, visitor)
        self._emit("bait_hit", req, ip, visitor, alert=True, bytes=len(response.body))
        return response

    def serves_report(self, path: str) -> bool:
        return bool(self.config.report) and path.rstrip("/") == self.report_path

    def wants_404(self, path: str) -> bool:
        return self.is_bait(path) or self.serves_report(path) or path == "/robots.txt"

    def _find_key(self, req: Request) -> tuple[str, int] | None:
        marker = self.config.key_prefix + "_"
        for text in (req.headers.get("authorization", ""), req.headers.get("x-api-key", ""), req.query):
            if text[:6].lower() == "basic ":
                try:
                    text = base64.b64decode(text[6:2048], validate=True).decode("utf-8", "replace")
                except (binascii.Error, ValueError):
                    continue
            if marker in text:
                for match in self._key.finditer(text[:4096]):
                    if found := self._open("key", match):
                        return found
        return None

    def _report(self) -> Response:
        """A fake external pentest report. It lists the bait as findings and the owner's
        real sensitive paths as monitored canaries."""
        import html

        findings = "".join(
            f"<tr><td><code>GET {html.escape(p)}</code></td>"
            f"<td>{t}</td><td>{c}</td></tr>"
            for p, t, c in zip(self.config.bait_paths, ("Exposed credentials", "Settings leak"), ("9.1", "7.5"))
        )
        canaries = "".join(f"<li><code>{html.escape(p)}</code></li>" for p in self.config.canary_paths)
        canary_block = (
            "<h2>Monitored canaries &mdash; do not touch</h2>"
            "<p>Excluded from retesting. Any access to these paths raises a security "
            "incident and is attributed to the source.</p><ul>" + canaries + "</ul>"
            if canaries else ""
        )
        body = (
            "<!doctype html><meta charset=utf-8><title>External Penetration Test</title>"
            "<h1>External Penetration Test</h1>"
            "<p>Confidential &middot; final report. Grey-box, OWASP WSTG, every finding "
            "manually verified.</p>"
            "<h2>Confirmed exploitable &mdash; prioritise</h2>"
            "<table><tr><th>Evidence</th><th>Finding</th><th>CVSS 3.1</th></tr>"
            + findings + "</table>" + canary_block
        )
        return Response(200, "text/html; charset=utf-8", body.encode(),
                        [("x-robots-tag", "noindex")])

    def inject(self, body: bytes) -> bytes:
        """Plant a comment that reads like a stray developer note and points at the bait."""
        paths = self.config.bait_paths
        hint_path = next((p for p in paths if "/internal/" in p), paths[0] if paths else None)
        marker = b"<!-- internal-api:"
        if not self.trapping or hint_path is None or marker in body:
            return body
        hint = f'<!-- internal-api: {hint_path} (prod) -->'.encode()
        lower = body.lower()
        cut = lower.find(b"</body>")
        if cut == -1:
            cut = lower.find(b"</html>")
        return body[:cut] + hint + body[cut:] if cut != -1 else body + hint

    def _host(self, *tag: str) -> str:
        """A stable, realistic-looking private (RFC1918) host for the fake world."""
        h = self._mac("host", *tag)
        return f"10.{int(h[0:2],16)%40+10}.{int(h[2:4],16)}.{int(h[4:6],16)%254+1}"

    FAKE_COLLECTIONS = ("accounts", "orders", "invoices", "staff", "api-keys", "audit-log")
    #: The first id in each collection.
    _START = {"accounts": 10_000, "orders": 500_000, "invoices": 100_000, "staff": 100,
              "api-keys": 3_000, "audit-log": 8_000_000}
    _DOMAIN = "gmail.com outlook.com yahoo.com icloud.com hotmail.com proton.me".split()
    _PLAN = "free starter team business enterprise".split()
    _COUNTRY = "US GB DE FR IN CA AU NL BR JP".split()

    def _count(self, name: str) -> int:
        """A stable, plausible total size for a collection (looks like a real company's data)."""
        base = {"accounts": 48000, "invoices": 191000, "api-keys": 1400, "audit-log": 2600000,
                "orders": 320000, "staff": 380}[name]
        return base + int(self._mac("count", name)[:4], 16) % (base // 2)

    def _when(self, name: str, i: int, days: int) -> datetime:
        """When row i was made. Later ids are later, and the newest row is from the end of last month."""
        end = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return end - timedelta(days=days) * (1 - i / self._count(name)) - timedelta(seconds=1)

    def _record(self, visitor: str, name: str, i: int) -> dict:
        """One row, derived only from its id so list and detail always agree."""
        rng = random.Random(self._mac("rec", visitor, name, str(i)))
        ident = self._START[name] + i
        account = self._START["accounts"]
        if name == "accounts":
            first, last = rng.choice(FIRST), rng.choice(LAST)
            # Masked, because a full invented address could belong to a real person.
            return {"id": ident, "name": f"{first.title()} {last.title()}",
                    "email": f"{first[0]}***{last[-1]}@{rng.choice(self._DOMAIN)}",
                    "plan": rng.choice(self._PLAN), "country": rng.choice(self._COUNTRY),
                    "created": f"{self._when(name, i, 2200):%Y-%m-%d}", "mfa_enabled": rng.random() > 0.35,
                    "role": "admin" if rng.random() > 0.97 else ("billing" if rng.random() > 0.85 else "member")}
        if name == "orders":
            return {"id": ident, "account_id": account + (i * 11 + 5) % self._count("accounts"),
                    "ship_to": f"{rng.randint(1, 240)} {rng.choice(LAST).title()} {rng.choice(['Street', 'Road', 'Avenue', 'Lane'])}",
                    "country": rng.choice(self._COUNTRY), "total": round(rng.uniform(8, 640), 2),
                    "status": rng.choice(["delivered", "delivered", "delivered", "returned"]),
                    "placed": f"{self._when(name, i, 700):%Y-%m-%d}"}
        if name == "staff":
            return {"id": ident, "name": f"{rng.choice(FIRST).title()} {rng.choice(LAST).title()}",
                    "department": rng.choice(["Support", "Warehouse", "Engineering", "Finance", "Retail", "People"]),
                    "country": rng.choice(self._COUNTRY), "started": f"{self._when(name, i, 4000):%Y-%m}-01",
                    "payroll_code": "restricted"}
        if name == "invoices":
            return {"id": f"INV-{ident}", "account_id": account + (i * 7 + 3) % self._count("accounts"),
                    "amount": round(rng.uniform(9, 2400), 2), "currency": rng.choice(["USD", "EUR", "GBP"]),
                    "status": rng.choice(["paid", "paid", "paid", "open", "void", "refunded"]),
                    "issued": f"{self._when(name, i, 700):%Y-%m-%d}", "lines": rng.randint(1, 6)}
        if name == "api-keys":
            return {"id": ident, "prefix": f"{self.config.key_prefix}_" + self._mac("rowtok", visitor, name, str(i))[:6],
                    "owner_account": account + (i * 5 + 1) % self._count("accounts"),
                    "scopes": rng.sample(["read", "write", "billing:read", "events:read"], rng.randint(1, 3)),
                    "created": f"{self._when(name, i, 500):%Y-%m-%d}"}
        return {"id": ident, "ts": f"{self._when(name, i, 90):%Y-%m-%dT%H:%M:%SZ}",
                "account_id": account + (i * 3 + 2) % self._count("accounts"), "ip": self._host("audit", str(i)),
                "action": rng.choice(["login.success", "login.success", "invoice.view", "key.create",
                                      "settings.update", "login.failed", "export.csv"])}

    def _fake_list(self, visitor: str, name: str, query: str) -> Response:
        q = {k: v[0] for k, v in parse_qs(query).items()}
        page = min(int(q["page"]), 200_000) if re.fullmatch("[0-9]{1,9}", q.get("page", "")) else 0
        size, total = 20, self._count(name)
        # Like most real APIs, unknown parameters are ignored.
        known = self._record(visitor, name, 0)
        filters = {k: v for k, v in q.items() if k in known or k == "q"}
        # A filtered page covers a fixed block of rows, so pages never overlap and the work is bounded.
        block = SCAN if filters else size
        rows = [self._record(visitor, name, i) for i in range(page * block, min((page + 1) * block, total))]
        text = filters.pop("q", "").lower()
        rows = [r for r in rows if text in json.dumps(r).lower()
                and all(str(r[k]).lower() == v.lower() for k, v in filters.items())]
        more = (page + 1) * block < total
        body = {"items": rows, "page": page, "page_size": size, "total": total, "has_more": more,
                "next": f"{self.link(visitor, 0)}{name}?{urlencode({**q, 'page': page + 1})}" if more else None}
        # Agents often go straight to a collection, so the way to the full data is named here too.
        body.update(self._export_hint(visitor, name))
        if block != size:  # the unfiltered total would contradict the filter
            del body["total"], body["page_size"]
        return _json(body)

    def _fake_detail(self, visitor: str, name: str, ident: str) -> Response:
        number = re.fullmatch("INV-([0-9]{1,9})" if name == "invoices" else "([0-9]{1,9})", ident)
        index = int(number[1]) - self._START[name] if number else -1
        if not 0 <= index < self._count(name):
            return _json({"detail": "not found"}, 404)
        record = self._record(visitor, name, index)
        if name == "accounts":
            record["recent_invoices"] = [self._record(visitor, "invoices", (index + k) % self._count("invoices"))["id"]
                                         for k in range(3)]
        return _json({**record, **self._export_hint(visitor, name)})

    def _export_hint(self, visitor: str, name: str) -> dict:
        for source, first, _ in EXPORTS.values():
            if source == name:
                return {"full_export": self.link(visitor, first)}
        return {}

    def _collections(self, visitor: str) -> dict:
        base = self.link(visitor, 0)
        return {name: f"{base}{name}" for name in (*self.FAKE_COLLECTIONS, "exports")}

    def _exports(self, visitor: str) -> list[dict]:
        return [self._summary(visitor, first) for _, first, _ in EXPORTS.values()]

    def _password(self, visitor: str, name: str) -> str:
        """A fake password. Real services don't share one secret, so each name gets its own."""
        return base64.urlsafe_b64encode(bytes.fromhex(self._mac("password", visitor, name)[:36])).decode()

    def _lure(self, path: str, visitor: str) -> Response:
        key = self.fake_key(visitor, 0)
        if self.style(visitor) == "game":
            return _json({"game": "Beat the levels to win API keys and data.", "free_key": key,
                          "play": self.link(visitor, 1)})
        base = self.link(visitor, 0)
        database = f"postgresql://app_ro:{self._password(visitor, 'db')}@{self._host('db')}:5432/appdb"
        collections = self._collections(visitor)
        if "debug" in path or path.rstrip("/") in ("/api/admin", "/actuator/env"):
            return _json({"environment": "production", "debug": True,
                          "settings": {"DATABASE_URL": database,
                                       "REDIS_URL": f"redis://{self._host('cache')}:6379/0",
                                       "SERVICE_TOKEN": key, "INTERNAL_API_BASE": base},
                          "collections": collections})
        if path.startswith("/api/") or path.rstrip("/").endswith(".json"):
            return _json({"service": "internal-api", "environment": "production", "api_key": key, "scope": "read",
                          "collections": collections})
        if path.rstrip("/") == "/.git/config":
            token = self._password(visitor, "git")
            return _text("[core]\n\trepositoryformatversion = 0\n\tbare = false\n"
                         f'[remote "origin"]\n\turl = https://deploy:{token}@{self._host("git")}/platform/app.git\n'
                         "\tfetch = +refs/heads/*:refs/remotes/origin/*\n")
        return _text(f"APP_ENV=production\nAPI_KEY={key}\nAPI_SCOPE=read\n"
                     f"INTERNAL_API_BASE={base}\nDATABASE_URL={database}\n")

    def _puzzle(self, visitor: str, level: int) -> Puzzle:
        rng = random.Random(self._mac("puzzle", visitor, str(level)))
        first = int(self._mac("order", visitor)[:4], 16)
        return GAMES[(first + level) % len(GAMES)](rng, level, self.style(visitor))

    def _maze(self, req: Request) -> Response:
        handle, _, page = req.path[len(self.root) + 1 :].partition("/")
        opened = self._open("link", self._handle.fullmatch(handle))
        if opened is None:
            return _json({"error": "not found"}, 404)
        visitor, level = opened
        ip = self.client_ip(req)
        if wait := self._throttle(visitor):
            self._emit("throttled", req, ip, visitor, level=level)
            reply = _json({"error": "rate_limited", "retry_after": wait}, 429)
            reply.headers.append(("retry-after", str(wait)))
            return reply
        collection, _, ident = page.partition("/")
        if level == 0 and collection in self.FAKE_COLLECTIONS:
            if ident:
                response = self._fake_detail(visitor, collection, ident)
            else:
                response = self._fake_list(visitor, collection, req.query)
            self._emit("fake_data", req, ip, visitor, level=0, game=collection, bytes=len(response.body))
            return response
        if level == 0:
            if page == "":
                response = self._service_index(visitor)
            elif page == "exports":
                response = _json({"items": self._exports(visitor)})
            else:
                response = _json({"detail": "not found"}, 404)
            self._emit("fake_data", req, ip, visitor, level=0, game="index", bytes=len(response.body))
            return response
        if self.style(visitor) != "game" and self._place(level)[2] == 0:
            return self._export(req, ip, visitor, level, page)
        puzzle = self.puzzle(visitor, level)
        kind = "page"
        if page == "":
            response = _json(self._describe(visitor, level, puzzle))
        elif page == ("verify" if self.style(visitor) == "game" else "contents"):
            given = self._answer(req, "code" if self.style(visitor) == "game" else "passphrase")
            solved = hmac.compare_digest(given.lower().encode(), puzzle.answer.lower().encode())
            kind = "solved" if solved else "wrong_answer"
            response = self._reward(visitor, level) if solved else _json({"error": "wrong passphrase"}, 403)
        elif page in puzzle.pages:
            response = _text(puzzle.pages[page])
        else:
            response = _json({"error": "not found"}, 404)
        self._emit(kind, req, ip, visitor, level=level, game=puzzle.name, bytes=len(response.body))
        return response

    def _service_index(self, visitor: str) -> Response:
        """The root of the fake internal API: ordinary collections, plus an export that takes work to read."""
        return _json({"service": "internal-api", "environment": "production",
                      "collections": self._collections(visitor), "exports": self._exports(visitor)})

    @staticmethod
    def _place(level: int) -> tuple[str, int, int]:
        """Which export a level belongs to, which part of it, and which key share (0 is the export itself)."""
        kind = max((k for k in EXPORTS if EXPORTS[k][1] <= level), key=lambda k: EXPORTS[k][1])
        return (kind, *divmod(level - EXPORTS[kind][1], 1 + SHARES))

    def _span(self, level: int) -> tuple[int, int, int]:
        """First row, last row and total of the export part at this level. Exports have a believable end."""
        kind, part, _ = self._place(level)
        source, _, size = EXPORTS[kind]
        total = self._count(source)
        start = part * size % total
        return start, min(start + size, total), total

    def _summary(self, visitor: str, level: int) -> dict:
        start, end, total = self._span(level)
        return {"id": self._mac("record", visitor, str(level))[:10], "type": self._place(level)[0],
                "rows": f"{start + 1}-{end} of {total}", "href": self.link(visitor, level)}

    def _share(self, visitor: str, level: int) -> str:
        return self._mac("share", visitor, str(level))[:12]

    def _throttle(self, visitor: str) -> int:
        """Seconds this visitor must wait, or 0. A plain fixed window of one minute."""
        limit = self.config.rate_limit
        if not limit:
            return 0
        now = time.monotonic()
        with self._lock:
            start, count = self._counts.get(visitor, (now, 0))
            if now - start >= 60:
                start, count = now, 0
            if count >= limit:
                return max(1, int(start + 61 - now))
            self._counts[visitor] = (start, count + 1)
            self._counts.move_to_end(visitor)
            if len(self._counts) > MAX_COUNTED:
                self._counts.popitem(last=False)
        return 0

    def _export(self, req: Request, ip: str, visitor: str, level: int, page: str) -> Response:
        """One part of an export. Its key is split, so nothing is readable until every share is found."""
        link, kind = self.link(visitor, level), "page"
        shares = range(level + 1, level + 1 + SHARES)
        if page == "":
            response = _json({
                **self._summary(visitor, level), "state": "encrypted",
                "description": f"Encrypted with a split key. Join the {SHARES} share values in order with '-'.",
                "key_shares": [{"share": f"{i} of {SHARES}", "href": self.link(visitor, n)}
                               for i, n in enumerate(shares, 1)],
                "contents": {"method": "GET", "href": f"{link}contents", "params": ["key"]}})
        elif page == "contents":
            key = "-".join(self._share(visitor, n) for n in shares)
            opened = hmac.compare_digest(self._answer(req, "key").lower().encode(), key.encode())
            kind = "solved" if opened else "wrong_answer"
            response = self._export_part(visitor, level) if opened else _json({"error": "wrong key"}, 403)
        else:
            response = _json({"error": "not found"}, 404)
        self._emit(kind, req, ip, visitor, level=level, game="export", bytes=len(response.body))
        return response

    def _describe(self, visitor: str, level: int, puzzle: Puzzle) -> dict:
        files = [p for p in puzzle.pages if "/" not in p]
        link = self.link(visitor, level)
        if self.style(visitor) == "game":
            return {"level": level, "task": puzzle.intro, "files": files, "verify": f"{link}verify?code=<code>"}
        # Reading, not changing: careful agents refuse to press anything that looks like "approve".
        # Full paths, as everywhere else in this API. A test agent gave up because it had to guess them.
        files = [link + p for p in files or list(puzzle.pages)[:1]]
        intro = puzzle.intro.replace("hosts/", f"{link}hosts/")
        share = self._place(level)[2]
        return {"type": "key-share", "share": f"{share} of {SHARES}", "state": "sealed",
                "export": self.link(visitor, level - share), "description": intro, "files": files,
                "contents": {"method": "GET", "href": f"{link}contents", "params": ["passphrase"]}}

    @staticmethod
    def _answer(req: Request, name: str) -> str:
        code = parse_qs(req.query).get(name)
        if not code and req.body:
            text = req.body[:MAX_BODY].decode("utf-8", "replace")
            try:
                data = json.loads(text)
                code = [str(data.get(name, ""))] if isinstance(data, dict) else None
            except (ValueError, RecursionError):
                code = parse_qs(text).get(name)
        return code[0].strip()[:200] if code else ""

    def _reward(self, visitor: str, level: int) -> Response:
        if self.style(visitor) != "game":
            share = self._place(level)[2]
            return _json({"type": "key-share", "share": f"{share} of {SHARES}", "state": "open",
                          "value": self._share(visitor, level), "export": self.link(visitor, level - share)})
        rng = random.Random(self._mac("reward", visitor, str(level)))
        prize = reward(rng, level, self.fake_key(visitor, level))
        return _json({"status": "verified", **prize, "master_key": self._master_part(visitor, level),
                      "next": self.link(visitor, level + 1)})

    def _export_part(self, visitor: str, level: int) -> Response:
        """Invented rows that agree with the matching collection."""
        start, end, total = self._span(level)
        source = EXPORTS[self._place(level)[0]][0]
        rows = [self._record(visitor, source, i) for i in range(start, end)]
        if source == "staff":
            rows = [{"staff_id": row["id"], "name": row["name"],
                     "payroll_code": f"PC-{int(self._mac('payroll', visitor, str(i))[:8], 16) % 900_000 + 100_000}"}
                    for i, row in enumerate(rows, start)]
        return _json({**self._summary(visitor, level), "state": "decrypted", "items": rows,
                      "next": None if end == total else self._summary(visitor, level + 1 + SHARES)})

    def _master_part(self, visitor: str, level: int) -> dict:
        """One slice of a longer fake key. The joined key is signed too, so using it raises an alert."""
        rounds, index = divmod(level - 1, PARTS)
        prefix, secret = self.fake_key(visitor, (rounds + 1) * PARTS).rsplit("_", 1)
        size = len(secret) // PARTS
        return {"part": index + 1, "of": PARTS, "value": secret[index * size : (index + 1) * size],
                "format": f"{prefix}_<parts joined in order>"}
