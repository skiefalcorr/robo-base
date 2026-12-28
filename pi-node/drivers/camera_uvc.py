"""OpenCV V4L2 UVC camera driver for real hardware.

Tuned for low-latency streaming from the IMX335 5MP USB camera:
- MJPG fourcc (compressed over USB 2.0 instead of raw YUYV)
- 1-frame buffer (minimal latency)
- Automatic reconnect on USB disconnect

Implements the same interface as ``MockCameraDriver``:
``connect``, ``disconnect``, ``is_connected``, ``read_frame``, ``encode_jpeg``.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# Reconnect interval when the camera is lost (seconds)
RECONNECT_INTERVAL_S: float = 3.0


class UVCCameraDriver:
    """Real UVC camera driver using OpenCV VideoCapture."""

    def __init__(
        self,
        device: int = 0,
        width: int = 1280,
        height: int = 720,
        fps: int = 30,
        jpeg_quality: int = 80,
    ) -> None:
        self.device = device
        self.width = width
        self.height = height
        self.fps = fps
        self.jpeg_quality = jpeg_quality
        self._cap: cv2.VideoCapture | None = None
        self._connected: bool = False
        self._lock: threading.RLock = threading.RLock()
        self._last_reconnect_attempt: float = 0.0
        self._actual_fps: float = 0.0
        self._frame_count: int = 0
        self._fps_window_start: float = time.monotonic()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Open the camera device and configure streaming parameters."""
        with self._lock:
            if self._connected and self._cap is not None and self._cap.isOpened():
                return

            # Use V4L2 backend on Linux, default on Windows
            import platform
            if platform.system() == "Linux":
                self._cap = cv2.VideoCapture(self.device, cv2.CAP_V4L2)
            else:
                self._cap = cv2.VideoCapture(self.device)

            if not self._cap.isOpened():
                logger.error("Failed to open camera device %d", self.device)
                self._connected = False
                return

            # Set MJPG fourcc BEFORE setting resolution/fps so the camera
            # streams compressed MJPEG over USB instead of raw YUYV
            self._cap.set(
                cv2.CAP_PROP_FOURCC,
                cv2.VideoWriter_fourcc(*"MJPG"),
            )
            self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            self._cap.set(cv2.CAP_PROP_FPS, self.fps)
            # 1-frame buffer for minimal latency
            self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

            self._connected = True
            self._frame_count = 0
            self._fps_window_start = time.monotonic()
            logger.info(
                "UVC camera opened: device=%d, %dx%d @ %dfps",
                self.device, self.width, self.height, self.fps,
            )

    def disconnect(self) -> None:
        with self._lock:
            if self._cap is not None:
                self._cap.release()
                self._cap = None
            self._connected = False

    def is_connected(self) -> bool:
        with self._lock:
            if self._cap is None:
                return False
            if not self._cap.isOpened():
                self._connected = False
                return False
            return self._connected

    # ------------------------------------------------------------------
    # Frame capture
    # ------------------------------------------------------------------

    def read_frame(self) -> np.ndarray | None:
        """Read one frame from the camera.

        If the camera has been disconnected (e.g. USB cable bumped),
        attempts periodic reconnect every RECONNECT_INTERVAL_S seconds.
        """
        with self._lock:
            if self._cap is None or not self._cap.isOpened():
                # Attempt reconnect
                now = time.monotonic()
                if now - self._last_reconnect_attempt >= RECONNECT_INTERVAL_S:
                    self._last_reconnect_attempt = now
                    logger.info("Attempting camera reconnect...")
                    self.connect()
                return None

            ret, frame = self._cap.read()
            if not ret or frame is None:
                logger.warning("Camera read failed — marking disconnected")
                self._cap.release()
                self._cap = None
                self._connected = False
                return None

            self._frame_count += 1
            now = time.monotonic()
            elapsed = now - self._fps_window_start
            if elapsed >= 1.0:
                self._actual_fps = self._frame_count / elapsed
                self._frame_count = 0
                self._fps_window_start = now

            return frame

    def encode_jpeg(self, frame: np.ndarray) -> bytes:
        """Encode a BGR frame to JPEG bytes."""
        encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality]
        success, buf = cv2.imencode(".jpg", frame, encode_params)
        if not success:
            raise RuntimeError("Failed to encode JPEG frame")
        return buf.tobytes()

    def get_fps(self) -> float:
        """Return the measured FPS."""
        return self._actual_fps
