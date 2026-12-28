"""Audio input module — live RMS/dB/clipping telemetry + PCM streaming.

A single capture loop runs at chunk cadence (chunk_samples / sample_rate).
Each tick generates one PCM chunk, computes telemetry from that exact buffer,
and fans the same PCM bytes out to all subscriber queues.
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
        self._driver: MockAudioDriver | Any | None = None
        self._running: bool = False
        self._thread: threading.Thread | None = None
        self._telemetry: dict[str, Any] = {"status": "disabled"}
        self._lock: threading.Lock = threading.Lock()

        # --- PCM streaming state ---
        self._subscribers: list[queue.Queue[bytes]] = []
        self._subscribers_lock: threading.Lock = threading.Lock()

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
            from drivers.audio_alsa import ALSAAudioInDriver

            self._driver = ALSAAudioInDriver(
                device=audio_cfg.device,
                sample_rate=audio_cfg.sample_rate,
                channels=audio_cfg.channels,
            )

        self._driver.connect()
        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        self.set_ok()

    def stop(self) -> None:
        self._running = False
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
        if self.status == "error":
            return {"status": "error", "error": self.error}
        with self._lock:
            return dict(self._telemetry)

    # ------------------------------------------------------------------
    # Single capture loop — generates PCM, computes telemetry, fans out
    # ------------------------------------------------------------------

    def _capture_loop(self) -> None:
        """One loop at chunk cadence: read PCM → compute telemetry → fan out.

        In mock mode, uses a drift-corrected scheduler so accumulated sleep
        overshoot does not cause long-term drift.  In real hardware mode,
        ``read_pcm_chunk()`` blocks on the ALSA callback queue, which is
        already paced by the hardware audio clock — no additional sleep.
        """
        audio_cfg = self._profile.modules.audio_in
        interval = DEFAULT_CHUNK_SAMPLES / audio_cfg.sample_rate
        start_time = time.monotonic()
        tick = 0

        while self._running:
            try:
                if self._driver is not None and self._driver.is_connected():
                    # 1. Generate one PCM chunk
                    pcm_bytes = self._driver.read_pcm_chunk()

                    # Recover from transient error state
                    if self.status == "error":
                        self.set_ok()

                    # 2. Compute telemetry from the same PCM buffer
                    telemetry = self._driver.compute_telemetry_from_pcm(pcm_bytes)
                    with self._lock:
                        self._telemetry = telemetry

                    # 3. Fan out to subscribers (if any)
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
            except Exception as exc:
                self.set_error(str(exc))
                with self._lock:
                    self._telemetry = {"status": "error", "error": str(exc)}

            # Only use drift-corrected sleep pacing in mock mode.
            # In real hardware mode, read_pcm_chunk() already blocks on the
            # ALSA callback queue, which is paced by the hardware audio clock.
            if self._mock:
                tick += 1
                deadline = start_time + tick * interval
                sleep_time = deadline - time.monotonic()
                if sleep_time > 0:
                    time.sleep(sleep_time)
                elif sleep_time < -interval:
                    # We're more than one interval behind — resync to avoid
                    # a burst of catch-up chunks.
                    start_time = time.monotonic()
                    tick = 0

    # ------------------------------------------------------------------
    # PCM streaming (subscriber queue)
    # ------------------------------------------------------------------

    def subscribe(self) -> queue.Queue[bytes]:
        """Register a new PCM subscriber. Returns a bounded queue."""
        q: queue.Queue[bytes] = queue.Queue(maxsize=_MAX_QUEUE_SIZE)
        with self._subscribers_lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[bytes]) -> None:
        """Remove a subscriber."""
        with self._subscribers_lock:
            try:
                self._subscribers.remove(q)
            except ValueError:
                pass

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
