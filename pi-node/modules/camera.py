"""Camera module — MJPEG stream + snapshot buffer."""

from __future__ import annotations

import base64
import threading
import time
from collections import deque
from typing import Any

import cv2
import numpy as np

from core.base_module import BaseModule
from core.config import RobotProfile
from drivers.camera_mock import MockCameraDriver


class CameraModule(BaseModule):
    """Captures frames and provides MJPEG streaming + snapshots.

    Uses a monotonic frame counter and a threading.Condition so that
    MJPEG consumers block until a *new* frame is available instead of
    busy-looping on duplicate frames.
    """

    def __init__(self, profile: RobotProfile, mock: bool = False) -> None:
        super().__init__("camera", profile.modules.camera.model_dump())
        self._profile = profile
        self._mock = mock
        self._driver: MockCameraDriver | Any | None = None
        self._running: bool = False
        self._thread: threading.Thread | None = None
        self._latest_jpeg: bytes = b""
        self._latest_frame: np.ndarray | None = None
        self._lock: threading.Lock = threading.Lock()
        self._frame_cond: threading.Condition = threading.Condition(self._lock)
        self._frame_seq: int = 0  # monotonic counter, incremented per new frame
        self._fps: float = 0.0
        # Rolling 1-second window of frame timestamps for FPS calculation
        self._frame_timestamps: deque[float] = deque(maxlen=120)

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
            from drivers.camera_uvc import UVCCameraDriver

            self._driver = UVCCameraDriver(
                device=cam_cfg.device,
                width=cam_cfg.width,
                height=cam_cfg.height,
                fps=cam_cfg.fps,
                jpeg_quality=cam_cfg.jpeg_quality,
            )

        self._driver.connect()
        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        if self._driver.is_connected():
            self.set_ok()
        else:
            self.set_error("Camera disconnected")

    def stop(self) -> None:
        self._running = False
        # Wake any waiting consumers so they can exit
        with self._frame_cond:
            self._frame_cond.notify_all()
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

    def get_frame_seq(self) -> int:
        """Return the current monotonic frame sequence number."""
        with self._lock:
            return self._frame_seq

    def wait_for_new_frame(self, last_seq: int, timeout: float = 2.0) -> tuple[bytes, int]:
        """Block until a new frame arrives (seq > last_seq) or timeout.

        Returns (jpeg_bytes, new_seq).  If timeout expires without a new
        frame, returns the current latest frame and its seq.
        """
        with self._frame_cond:
            self._frame_cond.wait_for(
                lambda: self._frame_seq > last_seq or not self._running,
                timeout=timeout,
            )
            return self._latest_jpeg, self._frame_seq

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
        last_valid_frame_time: float = time.monotonic()

        while self._running:
            loop_start = time.monotonic()
            try:
                if self._driver is not None:
                    frame = self._driver.read_frame()
                    if frame is not None:
                        jpeg = self._driver.encode_jpeg(frame)
                        with self._frame_cond:
                            self._latest_jpeg = jpeg
                            self._latest_frame = frame
                            self._frame_seq += 1
                            self._frame_cond.notify_all()

                        last_valid_frame_time = time.monotonic()

                        # Recover from error state when frames resume
                        if self.status == "error":
                            self.set_ok()

                        # Rolling 1-second FPS window
                        now = time.monotonic()
                        self._frame_timestamps.append(now)
                        # Prune timestamps older than 1 second
                        while (
                            self._frame_timestamps
                            and now - self._frame_timestamps[0] > 1.0
                        ):
                            self._frame_timestamps.popleft()
                        self._fps = float(len(self._frame_timestamps))
                    else:
                        # No frame this tick — check for disconnect
                        now = time.monotonic()
                        if now - last_valid_frame_time > 1.0 and self.status != "error":
                            self.set_error("Camera disconnected")
            except Exception as exc:
                self.set_error(str(exc))

            elapsed = time.monotonic() - loop_start
            sleep_time = period - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)
