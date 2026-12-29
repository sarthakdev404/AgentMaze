from __future__ import annotations

import asyncio
import logging

from .config import Config
from .core import MAX_BODY, Engine, Request, Response

log = logging.getLogger("agentmaze")
#: Larger or endless pages are sent as they are, never held back.
MAX_HTML = 262_144


class AgentMaze:
    """ASGI middleware for FastAPI, Starlette and Django ASGI.

    ``app.add_middleware(AgentMaze, secret=..., mode="observe")``
    """

    def __init__(self, app, config: Config | None = None, **settings):
        if config is not None and settings:
            raise TypeError("pass either config or keyword settings, not both")
        self.app = app
        self.engine = Engine(config or Config(**settings))
        self._waiting = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        engine = self.engine
        try:
            req = self._request(scope)
            if engine.in_maze(req.path) and req.method in ("POST", "PUT"):
                req.body = await self._body(receive)
            response = engine.before(req)
        except Exception:
            # A bug in the trap must never take the real app down.
            log.exception("AgentMaze failed; passing the request to the app")
            return await self.app(scope, receive, send)
        if response is not None:
            return await self._reply(req, response, send)
        if not engine.wants_404(req.path):
            if engine.config.inject_html and engine.trapping and req.method == "GET":
                return await self._inject(scope, receive, send)
            return await self.app(scope, receive, send)

        # The real app answers first. Only its 404 can be replaced.
        held: list[dict] = []

        async def watch(message):
            if held:
                held.append(message)
            elif message["type"] == "http.response.start" and message["status"] == 404:
                held.append(message)
            else:
                await send(message)

        await self.app(scope, receive, watch)
        if not held:
            return
        try:
            response = engine.missing(req)
        except Exception:
            log.exception("AgentMaze failed; sending the app's own reply")
            response = None
        if response is not None:
            return await self._reply(req, response, send)
        for message in held:
            await send(message)

    async def _inject(self, scope, receive, send):
        """Add the comment to a small, plain HTML page. Anything else goes through untouched."""
        held: list[dict] = []
        passing = False

        async def watch(message):
            nonlocal passing
            if passing:
                return await send(message)
            held.append(message)
            if message["type"] == "http.response.start":
                headers = {k.lower(): v.lower() for k, v in message.get("headers", [])}
                if (message["status"] == 200 and b"text/html" in headers.get(b"content-type", b"")
                        and b"content-encoding" not in headers):
                    return
            elif message["type"] == "http.response.body":
                size = sum(len(m.get("body", b"")) for m in held[1:])
                if message.get("more_body") and size <= MAX_HTML:
                    return
                if not message.get("more_body"):
                    held[:] = self._with_comment(held)
            passing = True
            for item in held:
                await send(item)

        await self.app(scope, receive, watch)

    def _with_comment(self, held: list[dict]) -> list[dict]:
        try:
            body = self.engine.inject(b"".join(m.get("body", b"") for m in held[1:]))
        except Exception:
            log.exception("AgentMaze failed; sending the page unchanged")
            return held
        headers = [(k, v) for k, v in held[0].get("headers", []) if k.lower() != b"content-length"]
        headers.append((b"content-length", str(len(body)).encode()))
        return [{**held[0], "headers": headers}, {"type": "http.response.body", "body": body}]

    @staticmethod
    def _request(scope) -> Request:
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        client = scope.get("client")
        return Request(scope["method"], scope["path"], scope.get("query_string", b"").decode("latin-1"),
                       headers, client[0] if client else "")

    @staticmethod
    async def _body(receive) -> bytes:
        body = b""
        while len(body) < MAX_BODY:
            message = await receive()
            body += message.get("body", b"")
            if message["type"] != "http.request" or not message.get("more_body"):
                break
        return body[:MAX_BODY]

    async def _reply(self, req: Request, response: Response, send) -> None:
        config = self.engine.config
        if config.delay > 0 and self._waiting < config.max_delayed and req.path != "/robots.txt":
            self._waiting += 1
            try:
                await asyncio.sleep(config.delay)
            finally:
                self._waiting -= 1
        headers = [(k.encode("latin-1"), v.encode("latin-1")) for k, v in response.all_headers()]
        await send({"type": "http.response.start", "status": response.status, "headers": headers})
        await send({"type": "http.response.body", "body": b"" if req.method == "HEAD" else response.body})
