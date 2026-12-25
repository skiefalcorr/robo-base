"""Simulated microphone PCM generator for mock mode.

Generates real ``np.int16`` PCM chunks containing gentle ambient noise plus a
soft periodic ping tone (440 Hz, fade-in/out every 2 s at ~-20 dBFS).
Telemetry (rms_db, peak, clipping) is computed directly from the PCM data so
the VU meter and live audio always agree.
"""

from __future__ import annotations

import math
import threading
from typing import Any

import numpy as np

# Default chunk size in samples (≈ 64 ms at 16 kHz)
DEFAULT_CHUNK_SAMPLES: int = 1024

# Ping tone parameters
_PING_FREQ_HZ: float = 440.0
_PING_PERIOD_S: float = 2.0
_PING_DBFS: float = -20.0  # peak amplitude of the ping tone


class MockAudioDriver:
    """Generates realistic PCM audio chunks and matching telemetry."""

    def __init__(
        self,
        sample_rate: int = 16000,
        channels: int = 1,
        chunk_samples: int = DEFAULT_CHUNK_SAMPLES,
    ) -> None:
        self.sample_rate: int = sample_rate
        self.channels: int = channels
        self.chunk_samples: int = chunk_samples
        self._connected: bool = False
        self._lock: threading.Lock = threading.Lock()
        self._sample_offset: int = 0  # global sample counter for phase continuity

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    # ------------------------------------------------------------------
    # PCM generation
    # ------------------------------------------------------------------

    def read_pcm_chunk(self) -> bytes:
        """Generate one PCM chunk (``chunk_samples`` × ``channels`` int16 LE).

        Returns raw bytes suitable for sending over a WebSocket binary frame.
        """
        if not self._connected:
            raise RuntimeError("Mock audio not connected")

        with self._lock:
            n = self.chunk_samples
            t = np.arange(self._sample_offset, self._sample_offset + n, dtype=np.float64) / self.sample_rate
            self._sample_offset += n

            # --- Ambient noise: low-level white noise (~-50 dBFS) ---
            ambient_amp = 10 ** (-50.0 / 20.0)  # ≈ 0.00316
            noise = np.random.randn(n).astype(np.float64) * ambient_amp

            # --- Ping tone: 440 Hz sine with fade-in/out every 2 s ---
            ping_amp = 10 ** (_PING_DBFS / 20.0)  # ≈ 0.1
            ping_period_samples = int(_PING_PERIOD_S * self.sample_rate)
            # Position within the current ping period
            pos_in_period = (self._sample_offset - n) % ping_period_samples
            # Fade-in/out envelope: raised-cosine over the whole period
            envelope = 0.5 * (1.0 - np.cos(2.0 * np.pi * (pos_in_period + np.arange(n)) / ping_period_samples))
            ping = ping_amp * envelope * np.sin(2.0 * np.pi * _PING_FREQ_HZ * t)

            # --- Mix ---
            signal = noise + ping

            # --- Convert to int16 PCM ---
            pcm = np.clip(signal, -1.0, 1.0)
            pcm_int16 = (pcm * 32767.0).astype(np.int16)

            # Interleave channels if needed (currently mono only)
            if self.channels > 1:
                pcm_int16 = np.repeat(pcm_int16[:, np.newaxis], self.channels, axis=1).reshape(-1)

            return pcm_int16.tobytes()

    # ------------------------------------------------------------------
    # Telemetry (computed from the same PCM data)
    # ------------------------------------------------------------------

    def read_telemetry(self) -> dict[str, Any]:
        """Return RMS dB, peak amplitude, and clipping flag.

        Generates a fresh PCM chunk internally and computes telemetry from it.
        """
        if not self._connected:
            return {"status": "error", "error": "Mock audio not connected"}

        pcm_bytes = self.read_pcm_chunk()
        pcm = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float64) / 32768.0

        rms = float(np.sqrt(np.mean(pcm ** 2)))
        rms_db = 20.0 * math.log10(max(rms, 1e-6))
        peak = float(np.max(np.abs(pcm)))
        clipping = peak >= 0.999

        return {
            "status": "ok",
            "rms_db": round(rms_db, 1),
            "peak": round(peak, 3),
            "clipping": clipping,
        }
