"""Runs the dummy HubSpot on this computer only (127.0.0.1), in the background or in the foreground."""

from __future__ import annotations

import socket
import threading
import time

import uvicorn

from testbed.hubspot_dummy.server import DummyHubSpot, make_app


class Running:
    def __init__(self, hs: DummyHubSpot, server: uvicorn.Server, thread: threading.Thread, url: str):
        self.hs, self.server, self.thread, self.url = hs, server, thread, url

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start(hs: DummyHubSpot | None = None, port: int = 0) -> Running:
    """Starts the dummy in a background thread and waits until it answers. Always binds to 127.0.0.1."""
    hs = hs or DummyHubSpot()
    port = port or _free_port()
    server = uvicorn.Server(uvicorn.Config(make_app(hs), host="127.0.0.1", port=port, log_level="warning", access_log=False))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.02)
    else:
        raise RuntimeError("the dummy HubSpot did not start")
    return Running(hs, server, t, f"http://127.0.0.1:{port}")
