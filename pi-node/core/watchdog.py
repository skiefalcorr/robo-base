"""Comms & safety watchdog.

Monitors the last-seen heartbeat from the control WebSocket client.
If no heartbeat is received within `watchdog_timeout_ms`, the watchdog
can trigger a safety action (e.g. disable servo torque).
"""

from __future__ import annotations

import threading
import time
from typing import Callable


class Watchdog:
    """Heartbeat-based comms watchdog."""

    def __init__(
        self,
        timeout_ms: int = 1000,
        on_timeout: Callable[[], None] | None = None,
    ) -> None:
        self._timeout_s: float = timeout_ms / 1000.0
        self._on_timeout: Callable[[], None] | None = on_timeout
        self._last_heartbeat: float = time.time()
        self._lock: threading.Lock = threading.Lock()
        self._running: bool = False
        self._thread: threading.Thread | None = None
        self._tripped: bool = False
        self._armed: bool = False  # Armed only after first heartbeat

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def heartbeat(self) -> None:
        """Record a heartbeat from the control client."""
        with self._lock:
            self._last_heartbeat = time.time()
            self._tripped = False
            self._armed = True

    @property
    def tripped(self) -> bool:
        with self._lock:
            return self._tripped

    @property
    def last_heartbeat_age_s(self) -> float:
        with self._lock:
            return time.time() - self._last_heartbeat

    # ------------------------------------------------------------------
    # Background monitor
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start the background monitoring thread."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the background monitoring thread."""
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def _monitor_loop(self) -> None:
        """Poll at 10 Hz; trip if heartbeat is stale (only when armed)."""
        poll_interval = 0.1  # 10 Hz
        while self._running:
            time.sleep(poll_interval)
            callback = None
            with self._lock:
                if not self._armed:
                    continue
                age = time.time() - self._last_heartbeat
                if age > self._timeout_s and not self._tripped:
                    self._tripped = True
                    callback = self._on_timeout
            if callback is not None:
                try:
                    callback()
                except Exception:
                    pass
