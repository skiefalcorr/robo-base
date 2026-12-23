"""Camera module — MJPEG stream + snapshot buffer."""

from __future__ import annotations

import base64
import threading
import time
from typing import Any

import cv2
import numpy as np

from core.base_module import BaseModule
from core.config import RobotProfile
from drivers.camera_mock import MockCameraDriver


class CameraModule(BaseModule):
    """Captures frames and provides MJPEG streaming + snapshots."""

    def __init__(self, profile: RobotProfile, mock: bool = False) -> None:
        super().__init__("camera", profile.modules.camera.model_dump())
        self._profile = profile
        self._mock = mock
        self._driver: MockCameraDriver | None = None
        self._running: bool = False
        self._thread: threading.Thread | None = None
        self._latest_jpeg: bytes = b""
        self._latest_frame: np.ndarray | None = None
        self._lock: threading.Lock = threading.Lock()
        self._fps: float = 0.0
        self._frame_count: int = 0
        self._start_time: float = time.time()

    def start(self) -> None:
        if self.config.get("enabled", True) is False:
            self.set_error("Module disabled in profile")
            return

        cam_cfg = self._profile.modules.camera
        if self._mock:
            self._driver = MockCameraDriver(
                width=cam_cfg.width,
                height=cam_cfg.height,
                fps=cam_cfg.fps,
                jpeg_quality=cam_cfg.jpeg_quality,
            )
        else:
            # Real driver will be implemented in Phase 4
            raise NotImplementedError(
                "Real UVC camera driver not yet implemented (Phase 4). "
                "Use --mock for development."
            )

        self._driver.connect()
        self._running = True
        self._start_time = time.time()
        self._frame_count = 0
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

    def get_telemetry(self) -> dict[str, Any]:
        cam_cfg = self._profile.modules.camera
        return {
            "status": self.status,
            **({"error": self.error} if self.error else {}),
            "fps": round(self._fps, 1),
            "width": cam_cfg.width,
            "height": cam_cfg.height,
        }

    # ------------------------------------------------------------------
    # Frame access
    # ------------------------------------------------------------------

    def get_latest_jpeg(self) -> bytes:
        """Return the most recent JPEG-encoded frame."""
        with self._lock:
            return self._latest_jpeg

    def get_snapshot(self, as_base64: bool = False) -> Any:
        """Return a single JPEG frame or base64-encoded string."""
        jpeg = self.get_latest_jpeg()
        if as_base64:
            return {"image_b64": base64.b64encode(jpeg).decode("ascii")}
        return jpeg

    # ------------------------------------------------------------------
    # Capture loop
    # ------------------------------------------------------------------

    def _capture_loop(self) -> None:
        cam_cfg = self._profile.modules.camera
        period = 1.0 / cam_cfg.fps

        while self._running:
            loop_start = time.monotonic()
            try:
                if self._driver is not None:
                    frame = self._driver.read_frame()
                    if frame is not None:
                        jpeg = self._driver.encode_jpeg(frame)
                        with self._lock:
                            self._latest_jpeg = jpeg
                            self._latest_frame = frame
                        self._frame_count += 1
                        elapsed = time.time() - self._start_time
                        if elapsed > 0:
                            self._fps = self._frame_count / elapsed
            except Exception as exc:
                self.set_error(str(exc))

            elapsed = time.monotonic() - loop_start
            sleep_time = period - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)
