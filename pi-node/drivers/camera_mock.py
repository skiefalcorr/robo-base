"""Synthetic test-pattern frame generator for mock mode.

Generates animated frames using OpenCV: a moving crosshair, timestamp,
and colour bars — useful for verifying the MJPEG pipeline on Windows.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any

import cv2
import numpy as np


class MockCameraDriver:
    """Generates synthetic video frames for development without hardware."""

    def __init__(
        self,
        width: int = 1280,
        height: int = 720,
        fps: int = 30,
        jpeg_quality: int = 80,
    ) -> None:
        self.width = width
        self.height = height
        self.fps = fps
        self.jpeg_quality = jpeg_quality
        self._connected: bool = False
        self._start_time: float = time.time()
        self._frame_count: int = 0
        self._lock: threading.Lock = threading.Lock()

    def connect(self) -> None:
        self._connected = True
        self._start_time = time.time()
        self._frame_count = 0

    def disconnect(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def read_frame(self) -> np.ndarray | None:
        """Generate a synthetic frame."""
        if not self._connected:
            return None

        with self._lock:
            self._frame_count += 1
            elapsed = time.time() - self._start_time

        # Create a dark background
        frame = np.zeros((self.height, self.width, 3), dtype=np.uint8)
        frame[:] = (30, 30, 30)

        # Colour bars at top
        bar_height = self.height // 8
        bar_width = self.width // 7
        colors = [
            (0, 0, 255),      # red
            (0, 255, 0),      # green
            (255, 0, 0),      # blue
            (0, 255, 255),    # yellow
            (255, 0, 255),    # magenta
            (255, 255, 0),    # cyan
            (255, 255, 255),  # white
        ]
        for i, color in enumerate(colors):
            x1 = i * bar_width
            x2 = min(x1 + bar_width, self.width)
            frame[0:bar_height, x1:x2] = color

        # Moving crosshair
        cx = int(self.width / 2 + (self.width / 2 - 50) * math.sin(elapsed * 0.7))
        cy = int(self.height / 2 + (self.height / 2 - 50) * math.cos(elapsed * 0.5))
        cross_len = 40
        cross_color = (0, 255, 0)
        cv2.line(frame, (cx - cross_len, cy), (cx + cross_len, cy), cross_color, 2)
        cv2.line(frame, (cx, cy - cross_len), (cx, cy + cross_len), cross_color, 2)
        cv2.circle(frame, (cx, cy), 5, (0, 0, 255), -1)

        # Grid lines
        for x in range(0, self.width, self.width // 8):
            cv2.line(frame, (x, bar_height), (x, self.height), (60, 60, 60), 1)
        for y in range(bar_height, self.height, self.height // 8):
            cv2.line(frame, (0, y), (self.width, y), (60, 60, 60), 1)

        # Text overlay
        text = f"MOCK CAM  {self.width}x{self.height}  FPS:{self.fps}  t={elapsed:.1f}s"
        cv2.putText(
            frame, text, (20, self.height - 20),
            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA,
        )
        text2 = f"Frame #{self._frame_count}"
        cv2.putText(
            frame, text2, (20, self.height - 55),
            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1, cv2.LINE_AA,
        )

        return frame

    def encode_jpeg(self, frame: np.ndarray) -> bytes:
        """Encode a BGR frame to JPEG bytes."""
        encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality]
        success, buf = cv2.imencode(".jpg", frame, encode_params)
        if not success:
            raise RuntimeError("Failed to encode JPEG frame")
        return buf.tobytes()

    def get_fps(self) -> float:
        """Return the configured FPS (mock always runs at target)."""
        return float(self.fps)
