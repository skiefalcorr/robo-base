"""ALSA audio output driver using sounddevice (PortAudio).

Plays back PCM audio chunks through the system speaker.  Uses a thread-safe
byte/sample FIFO buffer so the audio callback never blocks and arbitrary
chunk sizes from future TTS play gaplessly without truncating samples or
injecting silence clicks.  ``clear()`` empties the buffer and outputs
silence immediately (zero-latency E-STOP / barge-in).
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

# Default chunk size in samples (≈ 64 ms at 16 kHz)
DEFAULT_CHUNK_SAMPLES: int = 1024

# Maximum buffered audio in bytes (≈ 2 s at 16 kHz mono int16)
_MAX_BUFFER_BYTES: int = 16000 * 2 * 2  # sample_rate * 2s * 2 bytes/sample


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
        # Byte FIFO buffer — supports arbitrary chunk sizes gaplessly
        self._fifo: bytearray = bytearray()
        self._buffer_lock: threading.Lock = threading.Lock()
        self._playing: bool = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Open the output stream."""
        import sounddevice as sd  # lazy import — only on real hardware

        with self._buffer_lock:
            self._fifo.clear()

        def _callback(
            outdata: np.ndarray,
            frames: int,
            time_info: Any,
            status: Any,
        ) -> None:
            """Called from PortAudio's audio thread for each block."""
            if status:
                logger.debug("Audio output status: %s", status)

            bytes_needed = frames * self.channels * 2  # int16 = 2 bytes/sample

            with self._buffer_lock:
                available = len(self._fifo)
                if available >= bytes_needed:
                    # Consume exactly the right number of bytes from the FIFO
                    pcm_bytes = bytes(self._fifo[:bytes_needed])
                    del self._fifo[:bytes_needed]
                    pcm = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                    if pcm.ndim == 1 and self.channels > 1:
                        pcm = np.repeat(pcm[:, np.newaxis], self.channels, axis=1)
                    if pcm.ndim == 1:
                        outdata[:, 0] = pcm[:frames]
                    else:
                        outdata[:] = pcm[:frames]
                    self._playing = True
                elif available > 0:
                    # Partial data — play what we have, pad with silence
                    pcm_bytes = bytes(self._fifo[:available])
                    del self._fifo[:available]
                    pcm = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                    n = len(pcm)
                    if pcm.ndim == 1 and self.channels > 1:
                        pcm = np.repeat(pcm[:, np.newaxis], self.channels, axis=1)
                    if pcm.ndim == 1:
                        outdata[:n, 0] = pcm[:n]
                    else:
                        outdata[:n] = pcm[:n]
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
            self._fifo.clear()

    def is_connected(self) -> bool:
        return self._connected and self._stream is not None

    # ------------------------------------------------------------------
    # Playback control
    # ------------------------------------------------------------------

    def write_pcm_chunk(self, pcm_bytes: bytes) -> None:
        """Append PCM bytes to the FIFO buffer. Drops oldest if buffer is full."""
        with self._buffer_lock:
            self._fifo.extend(pcm_bytes)
            # Cap at ~2 seconds of audio; drop oldest bytes if over
            if len(self._fifo) > _MAX_BUFFER_BYTES:
                overflow = len(self._fifo) - _MAX_BUFFER_BYTES
                del self._fifo[:overflow]

    def clear(self) -> None:
        """Immediately empty the buffer. Next callback outputs silence.

        Zero-latency E-STOP / barge-in.
        """
        with self._buffer_lock:
            self._fifo.clear()
        self._playing = False

    def is_playing(self) -> bool:
        """Return True if audio is currently being played."""
        return self._playing

    def buffered_ms(self) -> float:
        """Return the amount of audio buffered in milliseconds."""
        with self._buffer_lock:
            n_bytes = len(self._fifo)
        # bytes / (bytes_per_sample * sample_rate) * 1000
        return n_bytes / (2 * self.sample_rate) * 1000.0
