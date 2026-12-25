"""REST API endpoints for pi-node."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from core.config import RobotProfile, profile_to_dict
from core.state_bus import StateBus
from controllers.pan_tilt import PanTiltController
from modules.camera import CameraModule
from modules.servo_bus import ServoBusModule


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class ActionRequest(BaseModel):
    source: str = "manual"
    params: dict[str, Any] = {}


class AuthorityRequest(BaseModel):
    mode: str


class EstopRequest(BaseModel):
    source: str = "manual"


# ---------------------------------------------------------------------------
# Router factory
# ---------------------------------------------------------------------------


def create_rest_router(
    profile: RobotProfile,
    state_bus: StateBus,
    servo_bus: ServoBusModule | None,
    camera_module: CameraModule | None,
    controllers: dict[str, PanTiltController],
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    # ------------------------------------------------------------------
    # GET /api/v1/manifest
    # ------------------------------------------------------------------

    @router.get("/manifest")
    async def get_manifest() -> JSONResponse:
        """Return active profile metadata, modules, and action schemas."""
        manifest: dict[str, Any] = profile_to_dict(profile)

        # Add controller action schemas
        controller_schemas = []
        for name, ctrl in controllers.items():
            controller_schemas.append({
                "name": name,
                "actions": ctrl.get_action_schemas(),
            })
        manifest["controllers"] = controller_schemas
        manifest["authority"] = state_bus.authority
        manifest["estop"] = state_bus.estop

        return JSONResponse(content=manifest)

    # ------------------------------------------------------------------
    # GET /api/v1/camera/stream (MJPEG)
    # ------------------------------------------------------------------

    @router.get("/camera/stream")
    async def camera_stream() -> StreamingResponse:
        """MJPEG multipart stream — blocks on new frames, no busy-loop."""
        if camera_module is None:
            raise HTTPException(status_code=503, detail="Camera module unavailable")

        async def generate():
            boundary = b"--frame\r\n"
            last_seq = -1
            while True:
                # Break out if camera module is no longer healthy
                if camera_module.status != "ok":
                    break
                # Block until a new frame arrives (or timeout)
                jpeg, seq = await asyncio.to_thread(
                    camera_module.wait_for_new_frame, last_seq, 2.0,
                )
                if seq <= last_seq:
                    # No new frame within timeout — skip
                    continue
                last_seq = seq
                if jpeg:
                    yield (
                        boundary
                        + b"Content-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(jpeg)}\r\n\r\n".encode()
                        + jpeg
                        + b"\r\n"
                    )

        return StreamingResponse(
            generate(),
            media_type="multipart/x-mixed-replace; boundary=frame",
        )

    # ------------------------------------------------------------------
    # GET /api/v1/camera/snapshot
    # ------------------------------------------------------------------

    @router.get("/camera/snapshot")
    async def camera_snapshot(format: str = "jpeg") -> Response:
        """Return a single JPEG frame or base64-encoded JSON."""
        if camera_module is None:
            raise HTTPException(status_code=503, detail="Camera module unavailable")
        if format == "base64":
            data = camera_module.get_snapshot(as_base64=True)
            return JSONResponse(content=data)
        jpeg = camera_module.get_snapshot(as_base64=False)
        return Response(content=jpeg, media_type="image/jpeg")

    # ------------------------------------------------------------------
    # POST /api/v1/actions/{controller}/{action}
    # ------------------------------------------------------------------

    @router.post("/actions/{controller_name}/{action_name}")
    async def execute_action(
        controller_name: str,
        action_name: str,
        body: ActionRequest,
    ) -> JSONResponse:
        """Execute a named controller action."""

        # Authority checks
        if state_bus.estop:
            raise HTTPException(status_code=409, detail="E-STOP is active. Reset via /api/v1/authority.")

        if state_bus.authority == "locked":
            raise HTTPException(status_code=409, detail="Control is locked. Reset via /api/v1/authority.")

        if body.source == "llm" and state_bus.authority == "manual":
            raise HTTPException(
                status_code=403,
                detail="LLM source rejected: authority is 'manual'.",
            )

        # Find controller
        ctrl = controllers.get(controller_name)
        if ctrl is None:
            raise HTTPException(status_code=404, detail=f"Unknown controller: {controller_name}")

        # Execute
        try:
            result = ctrl.execute(action_name, body.params)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

        return JSONResponse(content=result)

    # ------------------------------------------------------------------
    # POST /api/v1/authority
    # ------------------------------------------------------------------

    @router.post("/authority")
    async def set_authority(body: AuthorityRequest) -> JSONResponse:
        """Change the control authority mode."""
        if body.mode not in ("manual", "llm", "locked"):
            raise HTTPException(status_code=422, detail=f"Invalid mode: {body.mode!r}")

        if body.mode != "locked":
            # Resetting from locked clears E-STOP
            state_bus.reset_estop(body.mode)
        else:
            state_bus.authority = "locked"

        return JSONResponse(content={"ok": True, "authority": state_bus.authority})

    # ------------------------------------------------------------------
    # POST /api/v1/estop
    # ------------------------------------------------------------------

    @router.post("/estop")
    async def trigger_estop(body: EstopRequest | None = None) -> JSONResponse:
        """Trigger E-STOP: disable torque, lock authority, cancel sweeps."""
        state_bus.trigger_estop()
        if servo_bus is not None:
            servo_bus.enqueue_estop()
        # Cancel any active sweeps on all controllers
        for ctrl in controllers.values():
            if hasattr(ctrl, "stop"):
                ctrl.stop()
        return JSONResponse(content={
            "ok": True,
            "estop": True,
            "authority": "locked",
        })

    return router
