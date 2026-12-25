"""Audio input module — live RMS/dB/clipping telemetry + PCM streaming.

Supports on-demand PCM streaming to WebSocket clients via a thread-safe
subscriber queue.  Chunks are only generated while at least one subscriber
is connected; slow subscribers are handled by dropping oldest chunks.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Any

from core.base_module import BaseModule
from core.config import RobotProfile
from drivers.audio_mock import MockAudioDriver, DEFAULT_CHUNK_SAMPLES

# Maximum number of PCM chunks buffered per subscriber (≈ 1.3 s at 64 ms/chunk)
_MAX_QUEUE_SIZE: int = 20


class AudioInModule(BaseModule):
    """Monitors microphone input and publishes telemetry + PCM stream."""

    def __init__(self, profile: RobotProfile, mock: bool = False) -> None:
        super().__init__("audio_in", profile.modules.audio_in.model_dump())
        self._profile = profile
        self._mock = mock
        self._driver: MockAudioDriver | None = None
        self._running: bool = False
        self._thread: threading.Thread | None = None
        self._telemetry: dict[str, Any] = {"status": "disabled"}
        self._lock: threading.Lock = threading.Lock()

        # --- PCM streaming state ---
        self._subscribers: list[queue.Queue[bytes]] = []
        self._subscribers_lock: threading.Lock = threading.Lock()
        self._stream_thread: threading.Thread | None = None
        self._streaming: bool = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        if self.config.get("enabled", True) is False:
            self.set_error("Module disabled in profile")
            return

        audio_cfg = self._profile.modules.audio_in
        if self._mock:
            self._driver = MockAudioDriver(
                sample_rate=audio_cfg.sample_rate,
                channels=audio_cfg.channels,
            )
        else:
            raise NotImplementedError(
                "Real ALSA audio driver not yet implemented (Phase 4). "
                "Use --mock for development."
            )

        self._driver.connect()
        self._running = True
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()
        self.set_ok()

    def stop(self) -> None:
        self._running = False
        self._stop_streaming()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._driver is not None:
            self._driver.disconnect()
            self._driver = None

    # ------------------------------------------------------------------
    # Telemetry
    # ------------------------------------------------------------------

    def get_telemetry(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._telemetry)

    def _monitor_loop(self) -> None:
        while self._running:
            try:
                if self._driver is not None:
                    telemetry = self._driver.read_telemetry()
                    with self._lock:
                        self._telemetry = telemetry
            except Exception as exc:
                self.set_error(str(exc))
                with self._lock:
                    self._telemetry = {"status": "error", "error": str(exc)}
            time.sleep(0.05)  # 20 Hz

    # ------------------------------------------------------------------
    # PCM streaming (subscriber queue)
    # ------------------------------------------------------------------

    def subscribe(self) -> queue.Queue[bytes]:
        """Register a new PCM subscriber. Returns a bounded queue.

        If this is the first subscriber, the PCM capture thread is started.
        """
        q: queue.Queue[bytes] = queue.Queue(maxsize=_MAX_QUEUE_SIZE)
        with self._subscribers_lock:
            self._subscribers.append(q)
            if len(self._subscribers) == 1:
                self._start_streaming()
        return q

    def unsubscribe(self, q: queue.Queue[bytes]) -> None:
        """Remove a subscriber. Stops the capture thread when the last one leaves."""
        with self._subscribers_lock:
            try:
                self._subscribers.remove(q)
            except ValueError:
                pass
            if len(self._subscribers) == 0:
                self._stop_streaming()

    @property
    def subscriber_count(self) -> int:
        with self._subscribers_lock:
            return len(self._subscribers)

    # ------------------------------------------------------------------
    # Audio config metadata (for WS handshake)
    # ------------------------------------------------------------------

    def audio_config(self) -> dict[str, Any]:
        """Return the audio format metadata sent as the first WS frame."""
        audio_cfg = self._profile.modules.audio_in
        return {
            "type": "audio_config",
            "sample_rate": audio_cfg.sample_rate,
            "channels": audio_cfg.channels,
            "format": "pcm_s16le",
            "chunk_samples": DEFAULT_CHUNK_SAMPLES,
        }

    # ------------------------------------------------------------------
    # Internal streaming thread
    # ------------------------------------------------------------------

    def _start_streaming(self) -> None:
        """Start the PCM capture/broadcast thread (called under _subscribers_lock)."""
        if self._streaming:
            return
        self._streaming = True
        self._stream_thread = threading.Thread(target=self._stream_loop, daemon=True)
        self._stream_thread.start()

    def _stop_streaming(self) -> None:
        """Signal the streaming thread to stop and wait for it."""
        if not self._streaming:
            return
        self._streaming = False
        if self._stream_thread is not None:
            self._stream_thread.join(timeout=2.0)
            self._stream_thread = None

    def _stream_loop(self) -> None:
        """Generate PCM chunks and fan-out to all subscriber queues."""
        interval = DEFAULT_CHUNK_SAMPLES / self._profile.modules.audio_in.sample_rate
        while self._streaming:
            try:
                if self._driver is not None and self._driver.is_connected():
                    pcm_bytes = self._driver.read_pcm_chunk()
                    with self._subscribers_lock:
                        for q in self._subscribers:
                            try:
                                q.put_nowait(pcm_bytes)
                            except queue.Full:
                                # Drop oldest chunk, then enqueue the new one
                                try:
                                    q.get_nowait()
                                except queue.Empty:
                                    pass
                                try:
                                    q.put_nowait(pcm_bytes)
                                except queue.Full:
                                    pass
            except Exception:
                pass
            time.sleep(interval)
