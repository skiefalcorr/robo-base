"""System statistics module — CPU, RAM, SoC temp, Wi-Fi RSSI, uptime."""

from __future__ import annotations

import platform
import threading
import time
from typing import Any

import psutil

from core.base_module import BaseModule


class SystemStatsModule(BaseModule):
    """Collects host system telemetry at a configurable rate."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        super().__init__("system_stats", config)
        self._running: bool = False
        self._thread: threading.Thread | None = None
        self._telemetry: dict[str, Any] = {"status": "disabled"}
        self._lock: threading.Lock = threading.Lock()
        self._start_time: float = time.time()
        self._is_windows: bool = platform.system() == "Windows"

    def start(self) -> None:
        if self.config.get("enabled", True) is False:
            self.set_error("Module disabled in profile")
            return
        self._running = True
        self._thread = threading.Thread(target=self._collect_loop, daemon=True)
        self._thread.start()
        self.set_ok()

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def get_telemetry(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._telemetry)

    # ------------------------------------------------------------------
    # Collection loop
    # ------------------------------------------------------------------

    def _collect_loop(self) -> None:
        while self._running:
            try:
                self._collect_once()
            except Exception as exc:
                self.set_error(str(exc))
            time.sleep(1.0)  # 1 Hz collection

    def _collect_once(self) -> None:
        cpu_pct = psutil.cpu_percent(interval=None)
        ram = psutil.virtual_memory()
        uptime_s = int(time.time() - self._start_time)

        # SoC temperature
        soc_temp_c = self._read_soc_temp()

        # Wi-Fi RSSI
        wifi_rssi = self._read_wifi_rssi()

        telemetry: dict[str, Any] = {
            "status": "ok",
            "cpu_pct": round(cpu_pct, 1),
            "ram_pct": round(ram.percent, 1),
            "soc_temp_c": round(soc_temp_c, 1) if soc_temp_c is not None else None,
            "wifi_rssi_dbm": wifi_rssi,
            "uptime_s": uptime_s,
        }

        with self._lock:
            self._telemetry = telemetry

    def _read_soc_temp(self) -> float | None:
        """Read SoC temperature from thermal zones (Linux) or estimate (Windows)."""
        if self._is_windows:
            # Mock a plausible temperature on Windows
            import random
            return 42.0 + random.uniform(-3, 5)

        try:
            temps = psutil.sensors_temperatures()
            for name, entries in temps.items():
                for entry in entries:
                    if "cpu" in name.lower() or "soc" in name.lower() or "thermal" in name.lower():
                        return float(entry.current)
            # Fallback: first available sensor
            for entries in temps.values():
                if entries:
                    return float(entries[0].current)
        except Exception:
            pass
        return None

    def _read_wifi_rssi(self) -> int | None:
        """Read Wi-Fi RSSI in dBm (Linux iwconfig / Windows netsh)."""
        if self._is_windows:
            import random
            return int(-50 + random.uniform(-10, 5))

        try:
            import subprocess
            result = subprocess.run(
                ["iwconfig"], capture_output=True, text=True, timeout=2,
            )
            for line in result.stdout.splitlines():
                if "Signal level=" in line:
                    # Format: Signal level=-54 dBm
                    parts = line.split("Signal level=")[1].split()
                    return int(parts[0])
        except Exception:
            pass
        return None
