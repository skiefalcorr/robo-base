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
        if self.status == "error":
            return {"status": "error", "error": self.error}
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
        """Read Wi-Fi RSSI in dBm.

        Linux: tries /proc/net/wireless first, then `iw dev` as fallback.
        Windows: returns a simulated value.
        """
        if self._is_windows:
            import random
            return int(-50 + random.uniform(-10, 5))

        # --- Primary: /proc/net/wireless ---
        try:
            with open("/proc/net/wireless", "r") as fh:
                lines = fh.readlines()
            # Skip 2 header lines; each subsequent line is one interface
            for line in lines[2:]:
                # Format: wlan0: 0000   123.456   -54.  -256        0
                # Columns: iface: status quality level noise
                # parts[0]=iface, parts[1]=status, parts[2]=quality, parts[3]=level(dBm)
                parts = line.split()
                if len(parts) >= 5:
                    try:
                        rssi = int(float(parts[3]))
                        return rssi
                    except (ValueError, IndexError):
                        continue
        except (FileNotFoundError, OSError):
            pass

        # --- Fallback: iw dev ---
        try:
            import subprocess
            result = subprocess.run(
                ["iw", "dev"], capture_output=True, text=True, timeout=2,
            )
            # Parse interface names from `iw dev` output
            interfaces = []
            for line in result.stdout.splitlines():
                line = line.strip()
                if line.startswith("Interface "):
                    interfaces.append(line.split()[1])

            for iface in interfaces:
                result = subprocess.run(
                    ["iw", "dev", iface, "link"],
                    capture_output=True, text=True, timeout=2,
                )
                for line in result.stdout.splitlines():
                    if "signal:" in line:
                        # Format: "signal: -54 dBm"
                        parts = line.split("signal:")[1].strip().split()
                        return int(parts[0])
        except Exception:
            pass

        return None
