"""Thread-safe telemetry and authority state store."""

from __future__ import annotations

import threading
import time
from typing import Any


class StateBus:
    """Central thread-safe store for module telemetry and global state.

    Modules write their telemetry snapshots here; the WebSocket telemetry
    broadcaster reads from here.  Authority and E-STOP state also live here.
    """

    def __init__(self) -> None:
        self._lock: threading.RLock = threading.RLock()
        self._module_telemetry: dict[str, dict[str, Any]] = {}
        self._authority: str = "manual"
        self._estop: bool = False
        self._start_time: float = time.time()

    # ------------------------------------------------------------------
    # Module telemetry
    # ------------------------------------------------------------------

    def update_module(self, module_name: str, telemetry: dict[str, Any]) -> None:
        """Store the latest telemetry snapshot for a module."""
        with self._lock:
            self._module_telemetry[module_name] = telemetry

    def get_module(self, module_name: str) -> dict[str, Any] | None:
        with self._lock:
            return self._module_telemetry.get(module_name)

    def get_all_modules(self) -> dict[str, dict[str, Any]]:
        """Return a shallow copy of all module telemetry."""
        with self._lock:
            return dict(self._module_telemetry)

    # ------------------------------------------------------------------
    # Authority & E-STOP
    # ------------------------------------------------------------------

    @property
    def authority(self) -> str:
        with self._lock:
            return self._authority

    @authority.setter
    def authority(self, value: str) -> None:
        if value not in ("manual", "llm", "locked"):
            raise ValueError(f"Invalid authority mode: {value!r}")
        with self._lock:
            self._authority = value

    @property
    def estop(self) -> bool:
        with self._lock:
            return self._estop

    @estop.setter
    def estop(self, value: bool) -> None:
        with self._lock:
            self._estop = value

    def trigger_estop(self) -> None:
        """Activate E-STOP: set estop flag and lock authority."""
        with self._lock:
            self._estop = True
            self._authority = "locked"

    def reset_estop(self, mode: str = "manual") -> None:
        """Clear E-STOP and set authority to the given mode."""
        with self._lock:
            self._estop = False
            self._authority = mode

    # ------------------------------------------------------------------
    # Full telemetry snapshot (for WS broadcast)
    # ------------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        """Build the full telemetry payload for /ws/telemetry."""
        with self._lock:
            return {
                "ts": time.time(),
                "authority": self._authority,
                "estop": self._estop,
                "modules": dict(self._module_telemetry),
            }
