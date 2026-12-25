"""WebSocket endpoints for pi-node: /ws/telemetry, /ws/control, /ws/audio_in."""

from __future__ import annotations

import asyncio
import json
import queue
import time
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from core.config import RobotProfile
from core.state_bus import StateBus
from core.watchdog import Watchdog
from modules.servo_bus import ServoBusModule
from modules.audio_in import AudioInModule


def create_ws_router(
    profile: RobotProfile,
    state_bus: StateBus,
    servo_bus: ServoBusModule | None,
    watchdog: Watchdog,
    audio_in: AudioInModule | None = None,
    controllers: dict[str, Any] | None = None,
) -> APIRouter:
    router = APIRouter()
    controllers = controllers or {}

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

                if msg_type == "ping":
                    await websocket.send_json({"type": "pong", "ts": msg.get("ts")})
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
                    # Cancel active sweeps before manual control
                    for ctrl in controllers.values():
                        if hasattr(ctrl, "stop"):
                            ctrl.stop()
                    pan_deg = float(msg.get("pan_deg", 0.0))
                    tilt_deg = float(msg.get("tilt_deg", 0.0))
                    speed = msg.get("speed")
                    result = servo_bus.enqueue_targets(
                        {"pan": pan_deg, "tilt": tilt_deg}, speed,
                    )
                    await websocket.send_json({"ok": True, **result})

                elif msg_type == "set_targets":
                    # Cancel active sweeps before manual control
                    for ctrl in controllers.values():
                        if hasattr(ctrl, "stop"):
                            ctrl.stop()
                    targets = msg.get("targets", {})
                    if not isinstance(targets, dict):
                        await websocket.send_json({"error": "targets must be an object"})
                        continue
                    speed = msg.get("speed")
                    result = servo_bus.enqueue_targets(targets, speed)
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

    # ------------------------------------------------------------------
    # WS /ws/audio_in — on-demand PCM audio stream (Server → Client)
    # ------------------------------------------------------------------

    @router.websocket("/ws/audio_in")
    async def audio_in_ws(websocket: WebSocket) -> None:
        await websocket.accept()

        # --- Guard: module must exist and be healthy ---
        if audio_in is None:
            await websocket.send_json({"error": "audio_in module not available"})
            await websocket.close(code=1011)
            return

        if audio_in.status != "ok":
            await websocket.send_json(
                {"error": f"audio_in module is {audio_in.status}"}
            )
            await websocket.close(code=1011)
            return

        # --- Send metadata header ---
        await websocket.send_json(audio_in.audio_config())

        # --- Subscribe to PCM stream ---
        sub_queue: queue.Queue[bytes] = audio_in.subscribe()

        try:
            while True:
                # Drain all available chunks from the subscriber queue
                sent_any = False
                while True:
                    try:
                        pcm_bytes = sub_queue.get_nowait()
                        await websocket.send_bytes(pcm_bytes)
                        sent_any = True
                    except queue.Empty:
                        break
                    except WebSocketDisconnect:
                        raise
                if not sent_any:
                    # No chunk yet — yield to the event loop briefly
                    await asyncio.sleep(0.002)
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            audio_in.unsubscribe(sub_queue)

    return router
