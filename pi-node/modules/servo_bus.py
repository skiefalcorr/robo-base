"""Servo bus module — single-writer 50 Hz loop for STS3215 servos.

This module owns the serial port (or mock equivalent).  All reads and
writes to the servo bus happen inside a single dedicated background
thread running at `control_hz`.  External callers enqueue commands
via thread-safe queues; the loop drains them each tick.

Command queue items are tuples:
    ("set_targets", {"targets": {servo_name: deg, ...}, "speed": int | None})
    ("set_torque", {"servo": str, "enabled": bool})
    ("estop", {})
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Any

from core.base_module import BaseModule
from core.config import RobotProfile
from core.state_bus import StateBus
from drivers.servo_base import ServoBusDriver, ServoState
from drivers.servo_mock import MockServoBusDriver, deg_to_tick, tick_to_deg


class ServoBusModule(BaseModule):
    """Single-writer servo bus at 50 Hz.

    All servo names and limits are read from the profile — no hardcoding.
    """

    def __init__(
        self,
        profile: RobotProfile,
        state_bus: StateBus,
        mock: bool = False,
    ) -> None:
        super().__init__("servo_bus", profile.modules.servo_bus.model_dump())
        self._profile = profile
        self._state_bus = state_bus
        self._mock = mock
        self._command_queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._running: bool = False
        self._thread: threading.Thread | None = None
        self._driver: ServoBusDriver | None = None
        self._telemetry: dict[str, Any] = {"status": "disabled"}
        self._lock: threading.Lock = threading.Lock()
        self._control_hz: int = profile.robot.control_hz

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        if self.config.get("enabled", True) is False:
            self.set_error("Module disabled in profile")
            return

        # Create the appropriate driver
        servo_configs = {
            name: cfg.model_dump()
            for name, cfg in self._profile.modules.servo_bus.servos.items()
        }
        if self._mock:
            self._driver = MockServoBusDriver(
                port=self._profile.modules.servo_bus.port,
                baudrate=self._profile.modules.servo_bus.baudrate,
                servo_configs=servo_configs,
            )
        else:
            # Real driver will be implemented in Phase 4
            from drivers.servo_sts3215 import STS3215ServoBusDriver  # noqa: F401
            raise NotImplementedError(
                "Real STS3215 driver not yet implemented (Phase 4). "
                "Use --mock for development."
            )

        self._driver.connect()
        self._running = True
        self._thread = threading.Thread(target=self._control_loop, daemon=True)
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

    # ------------------------------------------------------------------
    # Command interface (called from REST/WS handlers)
    # ------------------------------------------------------------------

    def enqueue_targets(
        self,
        targets: dict[str, float],
        speed: int | None = None,
    ) -> dict[str, Any]:
        """Enqueue a multi-servo target command.

        *targets* maps servo names to desired degrees.  Each value is
        clamped against the servo's profile min/max.  Returns a dict with
        ``clamped`` flag and the clamped target values.
        """
        clamped = False
        clamped_targets: dict[str, float] = {}
        servo_cfg = self._profile.modules.servo_bus.servos

        for name, deg in targets.items():
            cfg = servo_cfg.get(name)
            if cfg is None:
                continue
            if deg < cfg.min_deg:
                deg = cfg.min_deg
                clamped = True
            elif deg > cfg.max_deg:
                deg = cfg.max_deg
                clamped = True
            clamped_targets[name] = deg

        self._command_queue.put((
            "set_targets",
            {"targets": clamped_targets, "speed": speed},
        ))
        return {"clamped": clamped, "targets": clamped_targets}

    def enqueue_set_torque(self, servo: str, enabled: bool) -> None:
        self._command_queue.put(("set_torque", {"servo": servo, "enabled": enabled}))

    def enqueue_estop(self) -> None:
        self._command_queue.put(("estop", {}))

    # ------------------------------------------------------------------
    # Telemetry
    # ------------------------------------------------------------------

    def get_telemetry(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._telemetry)

    # ------------------------------------------------------------------
    # 50 Hz control loop
    # ------------------------------------------------------------------

    def _control_loop(self) -> None:
        period = 1.0 / self._control_hz
        servo_cfg = self._profile.modules.servo_bus.servos

        while self._running:
            loop_start = time.monotonic()

            # Drain command queue
            while not self._command_queue.empty():
                try:
                    cmd_type, params = self._command_queue.get_nowait()
                    self._handle_command(cmd_type, params, servo_cfg)
                except queue.Empty:
                    break

            # Read all servo states
            if self._driver is not None and self._driver.is_connected():
                try:
                    states = self._driver.read_all_states()
                    servos_telemetry: dict[str, Any] = {}
                    for name, state in states.items():
                        servos_telemetry[name] = {
                            "id": state.id,
                            "deg": state.deg,
                            "target_deg": state.target_deg,
                            "load_pct": state.load_pct,
                            "voltage_v": state.voltage_v,
                            "temp_c": state.temp_c,
                            "torque": state.torque,
                        }
                    with self._lock:
                        self._telemetry = {
                            "status": "ok",
                            "servos": servos_telemetry,
                        }
                except Exception as exc:
                    self.set_error(str(exc))
                    with self._lock:
                        self._telemetry = {
                            "status": "error",
                            "error": str(exc),
                            "servos": {},
                        }
            else:
                with self._lock:
                    self._telemetry = {
                        "status": "error",
                        "error": "Servo bus not connected",
                        "servos": {},
                    }

            # Sleep to maintain control_hz
            elapsed = time.monotonic() - loop_start
            sleep_time = period - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)

    def _handle_command(
        self,
        cmd_type: str,
        params: dict[str, Any],
        servo_cfg: dict[str, Any],
    ) -> None:
        if self._driver is None:
            return

        if cmd_type == "set_targets":
            # Reject pose commands when E-STOP is active or authority is locked
            if self._state_bus.estop or self._state_bus.authority == "locked":
                return

            targets: dict[str, float] = params.get("targets", {})
            speed = params.get("speed")

            for name, deg in targets.items():
                cfg = servo_cfg.get(name)
                if cfg is None:
                    continue
                center_tick = cfg.center_tick
                tick = deg_to_tick(deg, center_tick)
                servo_speed = speed if speed is not None else cfg.default_speed
                try:
                    driver = self._driver.get_driver(name)
                    driver.set_target(tick, servo_speed)
                except KeyError:
                    pass

        elif cmd_type == "set_torque":
            servo_name = params.get("servo", "")
            enabled = params.get("enabled", True)
            try:
                driver = self._driver.get_driver(servo_name)
                driver.set_torque(enabled)
            except KeyError:
                pass

        elif cmd_type == "estop":
            # Disable torque on all servos
            for name in servo_cfg:
                try:
                    driver = self._driver.get_driver(name)
                    driver.set_torque(False)
                except KeyError:
                    pass
