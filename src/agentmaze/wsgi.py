from __future__ import annotations

import logging
from http.client import responses
from itertools import chain

from .config import Config
from .core import MAX_BODY, Engine, Request, Response

log = logging.getLogger("agentmaze")


class AgentMazeWSGI:
    """WSGI middleware for Flask and Django.

    ``app.wsgi_app = AgentMazeWSGI(app.wsgi_app, secret=..., mode="observe")``

    ``delay`` is ignored here: sleeping would hold a whole worker thread.
    """

    def __init__(self, app, config: Config | None = None, **settings):
        if config is not None and settings:
            raise TypeError("pass either config or keyword settings, not both")
        self.app = app
        self.engine = Engine(config or Config(**settings))

    def __call__(self, environ, start_response):
        engine = self.engine
        try:
            req = self._request(environ)
            if engine.in_maze(req.path) and req.method in ("POST", "PUT"):
                length = int(environ.get("CONTENT_LENGTH") or 0)
                req.body = environ["wsgi.input"].read(min(max(length, 0), MAX_BODY))
            response = engine.before(req)
        except Exception:
            # A bug in the trap must never take the real app down.
            log.exception("AgentMaze failed; passing the request to the app")
            return self.app(environ, start_response)
        if response is not None:
            return self._reply(req, response, start_response)
        if not engine.wants_404(req.path):
            return self.app(environ, start_response)
        return self._after_app(req, environ, start_response)

    def _after_app(self, req: Request, environ, start_response):
        """The real app answers first. Only its 404 can be replaced."""
        started: list = []
        written: list[bytes] = []

        def capture(status, headers, exc_info=None):
            started[:] = [status, headers, exc_info]
            return written.append

        result = self.app(environ, capture)
        iterator = iter(result)
        first: list[bytes] = []
        while not started:  # some apps call start_response only once iterated
            try:
                first.append(next(iterator))
            except StopIteration:
                break
        if started and started[0].startswith("404"):
            try:
                response = self.engine.missing(req)
            except Exception:
                log.exception("AgentMaze failed; sending the app's own reply")
                response = None
            if response is not None:
                if hasattr(result, "close"):
                    result.close()
                return self._reply(req, response, start_response)
        if started:
            start_response(*started) if started[2] else start_response(started[0], started[1])
        return _Body(chain(written, first, iterator), result)

    @staticmethod
    def _request(environ) -> Request:
        headers = {k[5:].replace("_", "-").lower(): v for k, v in environ.items() if k.startswith("HTTP_")}
        path = (environ.get("SCRIPT_NAME", "") + environ.get("PATH_INFO", "")) or "/"
        path = path.encode("latin-1").decode("utf-8", "replace")
        return Request(environ["REQUEST_METHOD"], path, environ.get("QUERY_STRING", ""),
                       headers, environ.get("REMOTE_ADDR", ""))

    @staticmethod
    def _reply(req: Request, response: Response, start_response):
        start_response(f"{response.status} {responses[response.status]}", response.all_headers())
        return [b"" if req.method == "HEAD" else response.body]


class _Body:
    def __init__(self, chunks, original):
        self._chunks = chunks
        self._original = original

    def __iter__(self):
        return self._chunks

    def close(self):
        if hasattr(self._original, "close"):
            self._original.close()
