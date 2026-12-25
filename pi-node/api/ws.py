"""WebSocket endpoints for pi-node: /ws/telemetry and /ws/control."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from core.config import RobotProfile
from core.state_bus import StateBus
from core.watchdog import Watchdog
from modules.servo_bus import ServoBusModule


def create_ws_router(
    profile: RobotProfile,
    state_bus: StateBus,
    servo_bus: ServoBusModule | None,
    watchdog: Watchdog,
) -> APIRouter:
    router = APIRouter()

    # ------------------------------------------------------------------
    # WS /ws/telemetry — server pushes at telemetry_hz
    # ------------------------------------------------------------------

    @router.websocket("/ws/telemetry")
    async def telemetry_ws(websocket: WebSocket) -> None:
        await websocket.accept()
        telemetry_hz = profile.robot.telemetry_hz
        interval = 1.0 / telemetry_hz

        try:
            while True:
                snapshot = state_bus.snapshot()
                await websocket.send_json(snapshot)
                await asyncio.sleep(interval)
        except WebSocketDisconnect:
            pass
        except Exception:
            pass

    # ------------------------------------------------------------------
    # WS /ws/control — client sends commands
    # ------------------------------------------------------------------

    @router.websocket("/ws/control")
    async def control_ws(websocket: WebSocket) -> None:
        await websocket.accept()

        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg: dict[str, Any] = json.loads(raw)
                except json.JSONDecodeError:
                    await websocket.send_json({"error": "Invalid JSON"})
                    continue

                msg_type = msg.get("type", "")

                if msg_type == "heartbeat":
                    watchdog.heartbeat()
                    continue

                # Reject all control commands if E-STOP is active or authority is locked
                if state_bus.estop:
                    await websocket.send_json({"error": "E-STOP active"})
                    continue
                if state_bus.authority == "locked":
                    await websocket.send_json({"error": "Control locked"})
                    continue

                if servo_bus is None:
                    await websocket.send_json({"error": "Servo bus unavailable"})
                    continue

                if msg_type == "set_pose":
                    pan_deg = float(msg.get("pan_deg", 0.0))
                    tilt_deg = float(msg.get("tilt_deg", 0.0))
                    speed = msg.get("speed")
                    result = servo_bus.enqueue_targets(
                        {"pan": pan_deg, "tilt": tilt_deg}, speed,
                    )
                    await websocket.send_json({"ok": True, **result})

                elif msg_type == "set_torque":
                    servo = msg.get("servo", "")
                    enabled = msg.get("enabled", True)
                    servo_bus.enqueue_set_torque(servo, enabled)
                    await websocket.send_json({"ok": True})

                else:
                    await websocket.send_json({"error": f"Unknown message type: {msg_type}"})

        except WebSocketDisconnect:
            pass
        except Exception:
            pass

    return router
