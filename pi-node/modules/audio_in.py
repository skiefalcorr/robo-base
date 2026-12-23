"""Audio input module — live RMS/dB/clipping telemetry."""

from __future__ import annotations

import threading
import time
from typing import Any

from core.base_module import BaseModule
from core.config import RobotProfile
from drivers.audio_mock import MockAudioDriver


class AudioInModule(BaseModule):
    """Monitors microphone input and publishes RMS/dB/clipping telemetry."""

    def __init__(self, profile: RobotProfile, mock: bool = False) -> None:
        super().__init__("audio_in", profile.modules.audio_in.model_dump())
        self._profile = profile
        self._mock = mock
        self._driver: MockAudioDriver | None = None
        self._running: bool = False
        self._thread: threading.Thread | None = None
        self._telemetry: dict[str, Any] = {"status": "disabled"}
        self._lock: threading.Lock = threading.Lock()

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
            # Real driver will be implemented in Phase 4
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
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._driver is not None:
            self._driver.disconnect()
            self._driver = None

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
