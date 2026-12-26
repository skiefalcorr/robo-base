"""ALSA audio output driver using sounddevice (PortAudio).

Plays back PCM audio chunks through the system speaker.  Uses a thread-safe
ring buffer (deque) so the audio callback never blocks.  ``clear()`` empties
the buffer and outputs silence immediately (zero-latency E-STOP / barge-in).
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

# Default chunk size in samples (≈ 64 ms at 16 kHz)
DEFAULT_CHUNK_SAMPLES: int = 1024

# Maximum buffered audio (≈ 2 s at 64 ms/chunk)
_MAX_BUFFER_CHUNKS: int = 32


class ALSAAudioOutDriver:
    """Real speaker playback via sounddevice / PortAudio / ALSA."""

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
        self._stream: Any = None  # sounddevice.OutputStream
        self._buffer: deque[bytes] = deque(maxlen=_MAX_BUFFER_CHUNKS)
        self._buffer_lock: threading.Lock = threading.Lock()
        self._playing: bool = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Open the output stream."""
        import sounddevice as sd  # lazy import — only on real hardware

        self._buffer.clear()

        def _callback(
            outdata: np.ndarray,
            frames: int,
            time_info: Any,
            status: Any,
        ) -> None:
            """Called from PortAudio's audio thread for each block."""
            if status:
                logger.debug("Audio output status: %s", status)

            with self._buffer_lock:
                if self._buffer:
                    pcm_bytes = self._buffer.popleft()
                    pcm = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                    # Reshape to (frames, channels) if needed
                    if pcm.ndim == 1 and self.channels > 1:
                        pcm = np.repeat(pcm[:, np.newaxis], self.channels, axis=1)
                    # Fill outdata
                    n = min(len(pcm), frames)
                    if pcm.ndim == 1:
                        outdata[:n, 0] = pcm[:n]
                    else:
                        outdata[:n] = pcm[:n]
                    if n < frames:
                        outdata[n:] = 0.0
                    self._playing = True
                else:
                    # No buffered audio — output silence
                    outdata[:] = 0.0
                    self._playing = False

        self._stream = sd.OutputStream(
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
            "ALSA audio output started: device=%s, %d Hz, %d ch, blocksize=%d",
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
        with self._buffer_lock:
            self._buffer.clear()

    def is_connected(self) -> bool:
        return self._connected and self._stream is not None

    # ------------------------------------------------------------------
    # Playback control
    # ------------------------------------------------------------------

    def write_pcm_chunk(self, pcm_bytes: bytes) -> None:
        """Enqueue a PCM chunk for playback. Drops oldest if buffer is full."""
        with self._buffer_lock:
            self._buffer.append(pcm_bytes)

    def clear(self) -> None:
        """Immediately empty the buffer. Next callback outputs silence.

        Zero-latency E-STOP / barge-in.
        """
        with self._buffer_lock:
            self._buffer.clear()
        self._playing = False

    def is_playing(self) -> bool:
        """Return True if audio is currently being played."""
        return self._playing

    def buffered_ms(self) -> float:
        """Return the amount of audio buffered in milliseconds."""
        with self._buffer_lock:
            n_chunks = len(self._buffer)
        return n_chunks * self.chunk_samples / self.sample_rate * 1000.0
