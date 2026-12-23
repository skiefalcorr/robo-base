"""Pan-tilt controller — high-level actions: look_at, center, sweep, set_torque.

This controller delegates all hardware I/O to the ServoBusModule via its
command queue.  It also provides JSON Schema definitions for the manifest
endpoint so that LLM agents can discover available actions.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from core.config import RobotProfile
from modules.servo_bus import ServoBusModule


class PanTiltController:
    """High-level pan-tilt actions."""

    name: str = "pan_tilt"

    def __init__(self, profile: RobotProfile, servo_bus: ServoBusModule) -> None:
        self._profile = profile
        self._servo_bus = servo_bus
        self._sweep_thread: threading.Thread | None = None
        self._sweep_running: bool = False

    # ------------------------------------------------------------------
    # Action dispatch
    # ------------------------------------------------------------------

    def execute(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        """Execute a named action. Returns result dict with 'ok', 'clamped', 'state'."""
        if action == "look_at":
            return self._look_at(params)
        elif action == "center":
            return self._center(params)
        elif action == "sweep":
            return self._sweep(params)
        elif action == "set_torque":
            return self._set_torque(params)
        else:
            raise ValueError(f"Unknown action: {action!r}")

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _look_at(self, params: dict[str, Any]) -> dict[str, Any]:
        pan_deg = float(params.get("pan_deg", 0.0))
        tilt_deg = float(params.get("tilt_deg", 0.0))
        speed = params.get("speed")

        result = self._servo_bus.enqueue_set_pose(pan_deg, tilt_deg, speed)
        return {
            "ok": True,
            "clamped": result["clamped"],
            "state": {
                "pan_deg": result["pan_deg"],
                "tilt_deg": result["tilt_deg"],
            },
        }

    def _center(self, params: dict[str, Any]) -> dict[str, Any]:
        speed = params.get("speed")
        result = self._servo_bus.enqueue_set_pose(0.0, 0.0, speed)
        return {
            "ok": True,
            "clamped": result["clamped"],
            "state": {
                "pan_deg": result["pan_deg"],
                "tilt_deg": result["tilt_deg"],
            },
        }

    def _sweep(self, params: dict[str, Any]) -> dict[str, Any]:
        """Start a horizontal sweep from min to max pan angle."""
        speed = params.get("speed", 400)
        pan_cfg = self._profile.modules.servo_bus.servos.get("pan")
        if pan_cfg is None:
            return {"ok": False, "error": "No pan servo configured"}

        # Stop any existing sweep
        self._sweep_running = False
        if self._sweep_thread is not None:
            self._sweep_thread.join(timeout=1.0)

        self._sweep_running = True
        self._sweep_thread = threading.Thread(
            target=self._sweep_loop,
            args=(pan_cfg.min_deg, pan_cfg.max_deg, speed),
            daemon=True,
        )
        self._sweep_thread.start()

        return {
            "ok": True,
            "clamped": False,
            "state": {"sweep": "started"},
        }

    def _sweep_loop(self, min_deg: float, max_deg: float, speed: int) -> None:
        """Oscillate pan between min and max."""
        direction = 1
        current = min_deg
        step = 1.0  # 1 degree per step

        while self._sweep_running:
            self._servo_bus.enqueue_set_pose(current, 0.0, speed)
            current += direction * step
            if current >= max_deg:
                current = max_deg
                direction = -1
            elif current <= min_deg:
                current = min_deg
                direction = 1
            time.sleep(0.05)  # 20 Hz sweep updates

    def _set_torque(self, params: dict[str, Any]) -> dict[str, Any]:
        servo = params.get("servo", "")
        enabled = params.get("enabled", True)
        self._servo_bus.enqueue_set_torque(servo, enabled)
        return {
            "ok": True,
            "clamped": False,
            "state": {"servo": servo, "torque": enabled},
        }

    # ------------------------------------------------------------------
    # Manifest / JSON Schema
    # ------------------------------------------------------------------

    @staticmethod
    def get_action_schemas() -> list[dict[str, Any]]:
        """Return JSON Schema definitions for all actions (for manifest)."""
        return [
            {
                "name": "look_at",
                "description": "Move the pan-tilt head to a specific angle.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pan_deg": {
                            "type": "number",
                            "description": "Pan angle in degrees (-135 to 135)",
                        },
                        "tilt_deg": {
                            "type": "number",
                            "description": "Tilt angle in degrees (-45 to 60)",
                        },
                        "speed": {
                            "type": "integer",
                            "description": "Servo speed (0-1023)",
                            "default": 600,
                        },
                    },
                    "required": ["pan_deg", "tilt_deg"],
                },
            },
            {
                "name": "center",
                "description": "Return the pan-tilt head to the center position (0, 0).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "speed": {
                            "type": "integer",
                            "description": "Servo speed (0-1023)",
                            "default": 600,
                        },
                    },
                },
            },
            {
                "name": "sweep",
                "description": "Perform a horizontal sweep from min to max pan angle.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "speed": {
                            "type": "integer",
                            "description": "Servo speed (0-1023)",
                            "default": 400,
                        },
                    },
                },
            },
            {
                "name": "set_torque",
                "description": "Enable or disable torque on a specific servo.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "servo": {
                            "type": "string",
                            "enum": ["pan", "tilt"],
                        },
                        "enabled": {"type": "boolean"},
                    },
                    "required": ["servo", "enabled"],
                },
            },
        ]
