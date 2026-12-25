"""Shared pytest fixtures for pi-node integration tests.

Starts the FastAPI app in-process via ``uvicorn`` on a random free port so
tests can exercise real HTTP and WebSocket endpoints without an external
server process.
"""

from __future__ import annotations

import os
import socket
import sys
import time
from pathlib import Path

import pytest
import uvicorn

# Make pi-node importable
PI_NODE_DIR = Path(__file__).resolve().parent.parent / "pi-node"
sys.path.insert(0, str(PI_NODE_DIR))

PROFILE_PATH = str(Path(__file__).resolve().parent.parent / "shared" / "profiles" / "pan_tilt_v1.yaml")


def _free_port() -> int:
    """Return an ephemeral free TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def server_port() -> int:
    """Pick a free port for the test server."""
    return _free_port()


@pytest.fixture(scope="session")
def server_url(server_port: int) -> str:
    return f"http://127.0.0.1:{server_port}"


@pytest.fixture(scope="session")
def ws_url(server_port: int) -> str:
    return f"ws://127.0.0.1:{server_port}"


@pytest.fixture(scope="session", autouse=True)
def _start_server(server_port: int):
    """Start pi-node in mock mode on ``server_port`` for the whole session."""
    from main import build_app

    app = build_app(PROFILE_PATH, mock=True)

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=server_port,
        log_level="warning",
    )
    server = uvicorn.Server(config)

    import threading

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # Wait until the server is accepting connections
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", server_port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.1)
    else:
        raise RuntimeError(f"pi-node did not start on port {server_port} within 10 s")

    yield

    server.should_exit = True
    thread.join(timeout=5)
