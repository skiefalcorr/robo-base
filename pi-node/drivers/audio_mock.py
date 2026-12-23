"""Simulated microphone RMS/peak generator for mock mode."""

from __future__ import annotations

import math
import random
import threading
import time
from typing import Any


class MockAudioDriver:
    """Generates realistic-looking mic telemetry without hardware."""

    def __init__(
        self,
        sample_rate: int = 16000,
        channels: int = 1,
    ) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        self._connected: bool = False
        self._lock: threading.Lock = threading.Lock()
        self._phase: float = 0.0
        self._amplitude: float = 0.1

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def read_telemetry(self) -> dict[str, Any]:
        """Return simulated RMS dB, peak amplitude, and clipping flag."""
        if not self._connected:
            return {"status": "error", "error": "Mock audio not connected"}

        with self._lock:
            # Slowly modulate amplitude to simulate speech-like patterns
            self._phase += 0.05
            self._amplitude = 0.05 + 0.15 * abs(math.sin(self._phase * 0.3)) + random.uniform(-0.02, 0.02)
            self._amplitude = max(0.01, min(0.95, self._amplitude))

            peak = self._amplitude * random.uniform(0.8, 1.1)
            peak = min(1.0, peak)
            rms = self._amplitude * 0.6
            rms_db = 20 * math.log10(max(rms, 1e-6))
            clipping = peak >= 0.99

            return {
                "status": "ok",
                "rms_db": round(rms_db, 1),
                "peak": round(peak, 3),
                "clipping": clipping,
            }
