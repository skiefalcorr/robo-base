"""Abstract base module plugin contract for pi-node.

Every hardware module (system_stats, servo_bus, camera, audio_in, etc.)
must subclass BaseModule and implement the lifecycle methods.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from typing import Any


class BaseModule(ABC):
    """Plugin contract that every hardware module must implement."""

    def __init__(self, name: str, config: dict[str, Any] | None = None) -> None:
        self.name: str = name
        self.config: dict[str, Any] = config or {}
        self._status: str = "disabled"
        self._error: str | None = None
        self._lock: threading.Lock = threading.Lock()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @abstractmethod
    def start(self) -> None:
        """Start the module (open devices, spawn threads, etc.)."""

    @abstractmethod
    def stop(self) -> None:
        """Stop the module and release all resources."""

    # ------------------------------------------------------------------
    # Telemetry
    # ------------------------------------------------------------------

    @abstractmethod
    def get_telemetry(self) -> dict[str, Any]:
        """Return the current telemetry snapshot for this module.

        Must include at minimum:
            {"status": "ok" | "error" | "disabled", ...}
        If status is "error", an "error" string field should be present.
        """

    # ------------------------------------------------------------------
    # Status helpers
    # ------------------------------------------------------------------

    @property
    def status(self) -> str:
        with self._lock:
            return self._status

    @status.setter
    def status(self, value: str) -> None:
        with self._lock:
            self._status = value

    @property
    def error(self) -> str | None:
        with self._lock:
            return self._error

    @error.setter
    def error(self, value: str | None) -> None:
        with self._lock:
            self._error = value

    def set_ok(self) -> None:
        """Mark module as healthy."""
        self.status = "ok"
        self.error = None

    def set_error(self, message: str) -> None:
        """Mark module as error with a human-readable message."""
        self.status = "error"
        self.error = message
