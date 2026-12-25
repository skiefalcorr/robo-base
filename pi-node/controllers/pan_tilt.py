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
        self._sweep_lock: threading.Lock = threading.Lock()

    # ------------------------------------------------------------------
    # Lifecycle / cancellation
    # ------------------------------------------------------------------

    def stop(self) -> None:
        """Cancel any active sweep. Called on E-STOP or shutdown."""
        self.cancel_sweep()

    def cancel_sweep(self) -> None:
        """Stop the sweep thread if running."""
        with self._sweep_lock:
            self._sweep_running = False
            thread = self._sweep_thread
            self._sweep_thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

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
        self.cancel_sweep()
        pan_deg = float(params.get("pan_deg", 0.0))
        tilt_deg = float(params.get("tilt_deg", 0.0))
        speed = params.get("speed")

        result = self._servo_bus.enqueue_targets(
            {"pan": pan_deg, "tilt": tilt_deg}, speed,
        )
        return {
            "ok": True,
            "clamped": result["clamped"],
            "state": {
                "pan_deg": result["targets"].get("pan", 0.0),
                "tilt_deg": result["targets"].get("tilt", 0.0),
            },
        }

    def _center(self, params: dict[str, Any]) -> dict[str, Any]:
        self.cancel_sweep()
        speed = params.get("speed")
        result = self._servo_bus.enqueue_targets(
            {"pan": 0.0, "tilt": 0.0}, speed,
        )
        return {
            "ok": True,
            "clamped": result["clamped"],
            "state": {
                "pan_deg": result["targets"].get("pan", 0.0),
                "tilt_deg": result["targets"].get("tilt", 0.0),
            },
        }

    def _sweep(self, params: dict[str, Any]) -> dict[str, Any]:
        """Start a horizontal sweep from min to max pan angle."""
        speed = params.get("speed", 400)
        pan_cfg = self._profile.modules.servo_bus.servos.get("pan")
        if pan_cfg is None:
            return {"ok": False, "error": "No pan servo configured"}

        # Stop any existing sweep
        self.cancel_sweep()

        with self._sweep_lock:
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
            self._servo_bus.enqueue_targets(
                {"pan": current, "tilt": 0.0}, speed,
            )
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

    def get_action_schemas(self) -> list[dict[str, Any]]:
        """Return JSON Schema definitions for all actions (for manifest).

        Servo names, min/max degrees, and default speeds are populated
        dynamically from the loaded profile.
        """
        servos = self._profile.modules.servo_bus.servos
        servo_names = sorted(servos.keys())

        # Build look_at properties dynamically
        look_at_props: dict[str, Any] = {}
        look_at_required: list[str] = []
        for name, cfg in servos.items():
            look_at_props[f"{name}_deg"] = {
                "type": "number",
                "description": (
                    f"{name.capitalize()} angle in degrees "
                    f"({cfg.min_deg} to {cfg.max_deg})"
                ),
            }
            look_at_required.append(f"{name}_deg")

        # Default speed: use first servo's default
        default_speed = 600
        if servo_names:
            first_cfg = servos[servo_names[0]]
            default_speed = first_cfg.default_speed

        return [
            {
                "name": "look_at",
                "description": "Move the pan-tilt head to a specific angle.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        **look_at_props,
                        "speed": {
                            "type": "integer",
                            "description": "Servo speed (0-1023)",
                            "default": default_speed,
                        },
                    },
                    "required": look_at_required,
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
                            "default": default_speed,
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
                            "enum": servo_names,
                        },
                        "enabled": {"type": "boolean"},
                    },
                    "required": ["servo", "enabled"],
                },
            },
        ]
