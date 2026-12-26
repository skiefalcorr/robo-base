"""ALSA audio input driver using sounddevice (PortAudio).

Captures live microphone PCM audio and pushes chunks into a bounded queue.
Implements the same interface as ``MockAudioDriver``:
``connect``, ``disconnect``, ``is_connected``, ``read_pcm_chunk``,
``compute_telemetry_from_pcm``.
"""

from __future__ import annotations

import logging
import math
import queue
import threading
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

# Default chunk size in samples (≈ 64 ms at 16 kHz)
DEFAULT_CHUNK_SAMPLES: int = 1024

# Maximum number of chunks buffered in the callback queue (≈ 1.3 s)
_MAX_QUEUE_SIZE: int = 20


class ALSAAudioInDriver:
    """Real microphone capture via sounddevice / PortAudio / ALSA."""

    def __init__(
        self,
        device: int | None = None,
        sample_rate: int = 16000,
        channels: int = 1,
        chunk_samples: int = DEFAULT_CHUNK_SAMPLES,
    ) -> None:
        self.device = device
        self.sample_rate = sample_rate
        self.channels = channels
        self.chunk_samples = chunk_samples
        self._connected: bool = False
        self._stream: Any = None  # sounddevice.InputStream
        self._queue: queue.Queue[bytes] = queue.Queue(maxsize=_MAX_QUEUE_SIZE)
        self._lock: threading.Lock = threading.Lock()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Open the input stream and start capturing."""
        import sounddevice as sd  # lazy import — only on real hardware

        self._queue = queue.Queue(maxsize=_MAX_QUEUE_SIZE)

        def _callback(
            indata: np.ndarray,
            frames: int,
            time_info: Any,
            status: Any,
        ) -> None:
            """Called from PortAudio's audio thread for each block."""
            if status:
                logger.debug("Audio stream status: %s", status)
            # Convert float32 [-1, 1] to int16 PCM
            pcm = np.clip(indata, -1.0, 1.0)
            pcm_int16 = (pcm * 32767.0).astype(np.int16)
            pcm_bytes = pcm_int16.tobytes()
            try:
                self._queue.put_nowait(pcm_bytes)
            except queue.Full:
                # Drop oldest chunk to avoid blocking the audio callback
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._queue.put_nowait(pcm_bytes)
                except queue.Full:
                    pass

        self._stream = sd.InputStream(
            device=self.device,
            samplerate=self.sample_rate,
            channels=self.channels,
            dtype="float32",
            blocksize=self.chunk_samples,
            callback=_callback,
        )
        self._stream.start()
        self._connected = True
        logger.info(
            "ALSA audio input started: device=%s, %d Hz, %d ch, blocksize=%d",
            self.device, self.sample_rate, self.channels, self.chunk_samples,
        )

    def disconnect(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected and self._stream is not None

    # ------------------------------------------------------------------
    # PCM reading
    # ------------------------------------------------------------------

    def read_pcm_chunk(self) -> bytes:
        """Block up to 0.5 s waiting for the next PCM chunk from the callback queue."""
        if not self._connected:
            raise RuntimeError("ALSA audio not connected")
        try:
            return self._queue.get(timeout=0.5)
        except queue.Empty:
            raise RuntimeError("No audio data available (timeout)")

    # ------------------------------------------------------------------
    # Telemetry (same interface as MockAudioDriver)
    # ------------------------------------------------------------------

    def compute_telemetry_from_pcm(self, pcm_bytes: bytes) -> dict[str, Any]:
        """Compute RMS dB, peak, and clipping from an existing PCM chunk."""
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
