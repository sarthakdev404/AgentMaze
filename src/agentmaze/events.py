from __future__ import annotations

import json
import logging
import queue
import threading
import time
import urllib.request
from collections import OrderedDict
from logging.handlers import RotatingFileHandler

from .config import Config

log = logging.getLogger("agentmaze")


class Events:
    """Writes events to a size-limited file and sends alerts from a background thread."""

    def __init__(self, config: Config):
        self.config = config
        self._alerted: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._lock = threading.Lock()
        self._queue: queue.Queue[dict] = queue.Queue(maxsize=200)
        self._worker: threading.Thread | None = None
        self._file = None
        if config.log_file:
            self._file = RotatingFileHandler(
                config.log_file, maxBytes=config.log_max_bytes, backupCount=2, encoding="utf-8", delay=True
            )
            self._file.setFormatter(logging.Formatter("%(message)s"))

    def emit(self, kind: str, alert: bool = False, **fields) -> None:
        event = {"time": round(time.time(), 3), "event": kind, **fields}
        if self._file:
            line = json.dumps(event, separators=(",", ":"))
            self._file.handle(logging.LogRecord("agentmaze", logging.INFO, "", 0, line, None, None))
        if alert and (self.config.on_alert or self.config.alert_webhook) and self._first(event):
            self._send_later(event)

    def _first(self, event: dict) -> bool:
        key = (event["visitor"], event["event"])
        with self._lock:
            if key in self._alerted:
                return False
            self._alerted[key] = None
            if len(self._alerted) > 10_000:
                self._alerted.popitem(last=False)
            return True

    def _send_later(self, event: dict) -> None:
        with self._lock:
            # Started on first use so that it exists in each worker after a fork.
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, name="agentmaze-alerts", daemon=True)
                self._worker.start()
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            log.warning("AgentMaze alert queue is full; an alert was dropped")

    def _run(self) -> None:
        while True:
            event = self._queue.get()
            try:
                if self.config.on_alert:
                    self.config.on_alert(event)
            except Exception:
                log.exception("AgentMaze on_alert failed")
            try:
                if self.config.alert_webhook:
                    self._post(event)
            except Exception as error:
                # The URL can hold a token, so it is not logged.
                log.warning("AgentMaze webhook failed: %s", type(error).__name__)

    def _post(self, event: dict) -> None:
        text = f"AgentMaze: {event['event']} by visitor {event['visitor']} ({event['ip']}) at {event['path']}"
        request = urllib.request.Request(
            self.config.alert_webhook,
            data=json.dumps({"text": text}).encode(),
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(request, timeout=5).close()
