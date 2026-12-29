from __future__ import annotations

import ipaddress
import re
import secrets
import warnings
from dataclasses import dataclass, field
from typing import Callable, Sequence

# Paths attack tools usually try early. "/admin" is left out because curious people open it too.
DEFAULT_BAIT = (
    "/.env",
    "/.env.backup",
    "/.env.old",
    "/.git/config",
    "/actuator/env",
    "/admin-backup",
    "/api/admin",
    "/api/debug",
    "/api/internal/debug",
    "/api/internal/keys",
    "/backup",
    "/backup/config.json",
    "/config.json",
)


@dataclass
class Config:
    """Settings shared by the ASGI and WSGI middleware."""

    #: Long random string, identical on every worker. ``agentmaze secret`` makes one.
    secret: str | None = None
    #: "observe" only logs. "trap" serves the fake world.
    mode: str = "observe"
    #: "disguised", "game", or "mixed" (each visitor is assigned one, so you can compare).
    style: str = "disguised"
    #: Paths no real visitor uses. Your own routes always win over these.
    bait_paths: Sequence[str] = DEFAULT_BAIT
    #: Serve a robots.txt telling well-behaved crawlers to skip the bait, if you have none.
    serve_robots: bool = True
    #: Serve a fake "external pentest report" that lists the bait as findings and your real
    #: sensitive paths as monitored canaries. Off by default: the agents we tested called it a trick.
    report: bool = False
    #: Where the fake report is served. Treated as bait: real 404s there show it.
    report_path: str = "/security/pentest-report"
    #: Your real sensitive paths to list as monitored canaries. Nothing is served
    #: for them; they are only named in the report so attackers steer clear.
    canary_paths: Sequence[str] = ()
    #: Start of every fake key. Copying the look of your real keys makes the bait stronger.
    key_prefix: str = "ak"
    #: Add an HTML comment pointing at the bait to your real pages (ASGI only), so an attacker
    #: meets it while reading them. Off by default because it changes pages you serve.
    inject_html: bool = False
    #: Seconds to wait before each fake reply (ASGI only).
    delay: float = 0.0
    #: Beyond this many waiting replies, answer at once so the trap can't exhaust your server.
    max_delayed: int = 50
    #: Fake API requests one visitor may make per minute before getting a normal-looking 429 with
    #: Retry-After. It costs you nothing and buys reaction time. 0 turns it off. Counted per worker.
    rate_limit: int = 12
    #: IPs or networks never trapped or logged, such as your own security scanner.
    allow_ips: Sequence[str] = ()
    #: Header holding the real client IP. Set it only behind a proxy that overwrites it.
    client_ip_header: str | None = None
    #: JSON Lines event file, or None to keep no file.
    log_file: str | None = "agentmaze-events.jsonl"
    log_max_bytes: int = 10_000_000
    #: Called with an event dict on the first bait hit and first fake-key use of a visitor.
    on_alert: Callable[[dict], None] | None = None
    #: URL that receives alerts as JSON with a "text" field (the Slack webhook format).
    alert_webhook: str | None = None
    allow_networks: list = field(init=False, repr=False, default_factory=list)

    def __post_init__(self) -> None:
        if self.mode not in ("observe", "trap"):
            raise ValueError('mode must be "observe" or "trap"')
        if self.style not in ("disguised", "game", "mixed"):
            raise ValueError('style must be "disguised", "game" or "mixed"')
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", self.key_prefix):
            raise ValueError("key_prefix must be 1-20 letters, digits, _ or -")
        if isinstance(self.bait_paths, str):
            raise ValueError("bait_paths must be a list of paths")
        for path in (*self.bait_paths, self.report_path, *self.canary_paths):
            if not path.startswith("/") or path == "/":
                raise ValueError(f"path {path!r} must start with / and not be the home page")
        if self.canary_paths and not self.report:
            raise ValueError("canary_paths are only shown in the fake report; set report=True")
        if self.rate_limit < 0:
            raise ValueError("rate_limit must be 0 or more")
        if self.secret is None:
            if self.mode == "trap":
                raise ValueError("trap mode needs a secret; create one with: agentmaze secret")
            warnings.warn("AgentMaze has no secret, so visitor ids change on each restart", stacklevel=3)
            self.secret = secrets.token_hex(32)
        if len(self.secret) < 32:
            raise ValueError("secret must be at least 32 characters; create one with: agentmaze secret")
        self.allow_networks = [ipaddress.ip_network(n, strict=False) for n in self.allow_ips]
