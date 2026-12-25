"""pi-node entrypoint.

Usage:
    python main.py --profile ../shared/profiles/pan_tilt_v1.yaml --mock
    python main.py --profile ../shared/profiles/pan_tilt_v1.yaml --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.config import load_profile
from core.state_bus import StateBus
from core.watchdog import Watchdog
from modules.system_stats import SystemStatsModule
from modules.servo_bus import ServoBusModule
from modules.camera import CameraModule
from modules.audio_in import AudioInModule
from controllers.pan_tilt import PanTiltController
from api.rest import create_rest_router
from api.ws import create_ws_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("pi-node")


def build_app(profile_path: str, mock: bool = False) -> FastAPI:
    """Build the FastAPI application with all modules wired up."""

    # --- Load profile ---
    profile = load_profile(profile_path)
    logger.info("Loaded profile: %s (%s)", profile.robot.name, profile.robot.type)

    # --- State bus ---
    state_bus = StateBus()

    # --- Controllers (created early so watchdog can reference them) ---
    controllers: dict[str, PanTiltController] = {}

    # --- Watchdog ---
    # Arm only after first heartbeat; on timeout, cancel sweeps and log.
    def _on_watchdog_timeout() -> None:
        logger.warning("Watchdog tripped: no heartbeat — cancelling active sweeps")
        for ctrl in controllers.values():
            if hasattr(ctrl, "stop"):
                ctrl.stop()

    watchdog = Watchdog(
        timeout_ms=profile.robot.watchdog_timeout_ms,
        on_timeout=_on_watchdog_timeout,
    )
    watchdog.start()

    # --- Modules (graceful degradation: register before start) ---
    modules: dict[str, object] = {}

    # System stats
    if profile.modules.system_stats.enabled:
        sys_stats = SystemStatsModule(profile.modules.system_stats.model_dump())
        modules["system_stats"] = sys_stats
        try:
            sys_stats.start()
        except Exception as exc:
            logger.error("Failed to start system_stats: %s", exc)
            sys_stats.set_error(str(exc))

    # Servo bus
    servo_bus: ServoBusModule | None = None
    if profile.modules.servo_bus.enabled:
        servo_bus = ServoBusModule(profile, state_bus, mock=mock)
        modules["servo_bus"] = servo_bus
        try:
            servo_bus.start()
        except Exception as exc:
            logger.error("Failed to start servo_bus: %s", exc)
            servo_bus.set_error(str(exc))

    # Camera
    camera: CameraModule | None = None
    if profile.modules.camera.enabled:
        camera = CameraModule(profile, mock=mock)
        modules["camera"] = camera
        try:
            camera.start()
        except Exception as exc:
            logger.error("Failed to start camera: %s", exc)
            camera.set_error(str(exc))

    # Audio input
    audio_in: AudioInModule | None = None
    if profile.modules.audio_in.enabled:
        audio_in = AudioInModule(profile, mock=mock)
        modules["audio_in"] = audio_in
        try:
            audio_in.start()
        except Exception as exc:
            logger.error("Failed to start audio_in: %s", exc)
            audio_in.set_error(str(exc))

    # --- Telemetry aggregator thread ---
    def _telemetry_aggregator():
        """Periodically collect module telemetry into the state bus."""
        while True:
            for name, module in modules.items():
                try:
                    telemetry = module.get_telemetry()  # type: ignore[attr-defined]
                    state_bus.update_module(name, telemetry)
                except Exception as exc:
                    state_bus.update_module(name, {"status": "error", "error": str(exc)})
            time.sleep(1.0 / profile.robot.telemetry_hz)

    agg_thread = threading.Thread(target=_telemetry_aggregator, daemon=True)
    agg_thread.start()

    # --- Controllers (now that servo_bus may be available) ---
    if servo_bus is not None:
        controllers["pan_tilt"] = PanTiltController(profile, servo_bus)

    # --- FastAPI app ---
    app = FastAPI(title="pi-node", version="0.1.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Always mount REST and WS routers; individual endpoints return 503
    # when their required module is unavailable.
    rest_router = create_rest_router(
        profile, state_bus, servo_bus, camera, controllers,
    )
    app.include_router(rest_router)

    ws_router = create_ws_router(profile, state_bus, servo_bus, watchdog, audio_in, controllers)
    app.include_router(ws_router)

    # Shutdown hook
    @app.on_event("shutdown")
    def shutdown():
        logger.info("Shutting down pi-node...")
        watchdog.stop()
        for ctrl in controllers.values():
            if hasattr(ctrl, "stop"):
                ctrl.stop()
        for module in modules.values():
            try:
                module.stop()  # type: ignore[attr-defined]
            except Exception:
                pass

    logger.info("pi-node ready (mock=%s)", mock)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="pi-node — Modular Robot Edge Controller")
    parser.add_argument(
        "--profile",
        type=str,
        default="../shared/profiles/pan_tilt_v1.yaml",
        help="Path to YAML hardware profile",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run in mock mode (no physical hardware required)",
    )
    parser.add_argument(
        "--host",
        type=str,
        default=os.environ.get("PI_NODE_HOST", "0.0.0.0"),
        help="Bind host (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PI_NODE_PORT", "8000")),
        help="Bind port (default: 8000)",
    )
    args = parser.parse_args()

    app = build_app(args.profile, mock=args.mock)

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
