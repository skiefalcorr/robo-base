"""Servo bus module — single-writer 50 Hz loop for STS3215 servos.

This module owns the serial port (or mock equivalent).  All reads and
writes to the servo bus happen inside a single dedicated background
thread running at ``control_hz``.  External callers enqueue commands
via thread-safe queues; the loop drains them each tick.

Command queue items are tuples:
    ("set_targets", {"targets": {servo_name: deg, ...}, "speed": int | None})
    ("set_torque", {"servo": str, "enabled": bool})
    ("estop", {})

Motion smoothing (SecondOrderDynamics) and software admittance compliance
are applied inside the control loop between ``desired_deg`` (updated by
commands) and ``commanded_deg`` (sent to the driver each tick).
"""

from __future__ import annotations

import math
import queue
import threading
import time
from typing import Any

from core.base_module import BaseModule
from core.config import RobotProfile
from core.motion import (
    AdmittanceCompliance,
    SecondOrderDynamics,
    ServoMotionState,
    resolve_preset,
)
from core.state_bus import StateBus
from drivers.servo_base import ServoBusDriver, ServoState
from drivers.servo_mock import MockServoBusDriver, deg_to_tick, tick_to_deg


class ServoBusModule(BaseModule):
    """Single-writer servo bus at 50 Hz with organic motion smoothing.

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

        # --- Motion / compliance state (per servo) ---
        self._motion_states: dict[str, ServoMotionState] = {}
        self._motion_preset: str = profile.modules.servo_bus.motion.preset
        self._compliance_cfg = profile.modules.servo_bus.compliance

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
            from drivers.servo_sts3215 import STS3215ServoBusDriver

            compliance_cfg = self._profile.modules.servo_bus.compliance
            self._driver = STS3215ServoBusDriver(
                port=self._profile.modules.servo_bus.port,
                baudrate=self._profile.modules.servo_bus.baudrate,
                servo_configs=servo_configs,
                compliance=compliance_cfg.model_dump() if compliance_cfg.enabled else None,
            )

        self._driver.connect()

        # Initialise per-servo motion state
        motion_cfg = self._profile.modules.servo_bus.motion
        # Only pass non-None overrides so preset defaults are used when unset
        overrides: dict[str, Any] = {}
        if motion_cfg.freq_hz is not None:
            overrides["freq_hz"] = motion_cfg.freq_hz
        if motion_cfg.damping is not None:
            overrides["damping"] = motion_cfg.damping
        if motion_cfg.response is not None:
            overrides["response"] = motion_cfg.response
        preset_params = resolve_preset(motion_cfg.preset, overrides)
        comp_cfg = self._profile.modules.servo_bus.compliance

        for name, cfg in self._profile.modules.servo_bus.servos.items():
            motion_filter = SecondOrderDynamics(
                freq_hz=preset_params["freq_hz"],
                damping=preset_params["damping"],
                response=preset_params["response"],
            )
            compliance_filter = AdmittanceCompliance(
                load_deadband_pct=comp_cfg.load_deadband_pct,
                yield_gain=comp_cfg.yield_gain,
                max_yield_deg=comp_cfg.max_yield_deg,
                return_rate=comp_cfg.return_rate,
            )
            self._motion_states[name] = ServoMotionState(
                motion=motion_filter,
                compliance=compliance_filter,
                desired_deg=0.0,
                commanded_deg=0.0,
                yield_offset=0.0,
            )

        # Read initial positions and reset filters to actual servo positions
        try:
            initial_states = self._driver.read_all_states()
            for name, state in initial_states.items():
                if name in self._motion_states:
                    ms = self._motion_states[name]
                    ms.desired_deg = state.deg
                    ms.commanded_deg = state.deg
                    ms.motion.reset(state.deg)
        except Exception:
            pass  # Will be handled on first control loop tick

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
        if self.status == "error":
            return {"status": "error", "error": self.error, "servos": {}}
        with self._lock:
            return dict(self._telemetry)

    # ------------------------------------------------------------------
    # 50 Hz control loop
    # ------------------------------------------------------------------

    def _control_loop(self) -> None:
        period = 1.0 / self._control_hz
        servo_cfg = self._profile.modules.servo_bus.servos
        motion_cfg = self._profile.modules.servo_bus.motion
        comp_cfg = self._profile.modules.servo_bus.compliance

        while self._running:
            loop_start = time.monotonic()
            dt = period  # nominal dt; could use actual elapsed for accuracy

            # 1. Drain command queue
            while not self._command_queue.empty():
                try:
                    cmd_type, params = self._command_queue.get_nowait()
                    self._handle_command(cmd_type, params, servo_cfg)
                except queue.Empty:
                    break

            # 2. Read all servo states
            if self._driver is not None and self._driver.is_connected():
                try:
                    states = self._driver.read_all_states()
                except Exception as exc:
                    self.set_error(str(exc))
                    with self._lock:
                        self._telemetry = {
                            "status": "error",
                            "error": str(exc),
                            "servos": {},
                        }
                    states = {}

                if states:
                    # 3. Apply motion smoothing + compliance, then write targets
                    estop_active = self._state_bus.estop
                    authority_locked = self._state_bus.authority == "locked"

                    # Collect batched targets for write_all_targets()
                    batch_ticks: dict[str, int] = {}
                    batch_speeds: dict[str, int] = {}

                    for name, state in states.items():
                        ms = self._motion_states.get(name)
                        cfg = servo_cfg.get(name)
                        if ms is None or cfg is None:
                            continue

                        if estop_active or authority_locked or not state.torque:
                            # Sync desired/commanded to actual position so
                            # re-enabling torque holds current pose smoothly
                            ms.desired_deg = state.deg
                            ms.commanded_deg = state.deg
                            ms.motion.reset(state.deg)
                            ms.compliance.reset()
                            ms.yield_offset = 0.0
                        else:
                            # Apply second-order dynamics smoothing
                            if motion_cfg.preset != "raw":
                                filtered_deg = ms.motion.update(dt, ms.desired_deg)
                            else:
                                filtered_deg = ms.desired_deg
                                ms.motion.reset(ms.desired_deg)

                            # Apply admittance compliance only when near the
                            # filtered trajectory (not during commanded moves)
                            if comp_cfg.admittance_enabled and abs(ms.desired_deg - filtered_deg) < 2.0:
                                ms.yield_offset = ms.compliance.update(dt, state.load_pct)
                            else:
                                ms.yield_offset = 0.0

                            # Idle breathing: gentle sine wave on tilt when settled
                            breathing_offset = 0.0
                            if (
                                motion_cfg.idle_breathing
                                and name == "tilt"
                                and abs(ms.desired_deg - filtered_deg) < 0.5
                            ):
                                breathing_offset = 0.4 * math.sin(
                                    2 * math.pi * time.monotonic() / 4.5
                                )

                            # Combine and clamp
                            cmd_deg = filtered_deg + ms.yield_offset + breathing_offset
                            cmd_deg = max(cfg.min_deg, min(cfg.max_deg, cmd_deg))
                            ms.commanded_deg = cmd_deg

                            # Collect for batched write
                            tick = deg_to_tick(cmd_deg, cfg.center_tick)
                            if motion_cfg.preset != "raw":
                                # Let the 50-100 Hz filter do all the work;
                                # disable hardware trapezoidal limiter
                                speed = 0
                            else:
                                speed = max(1, min(ms.commanded_speed or cfg.default_speed, 4095))
                            batch_ticks[name] = tick
                            batch_speeds[name] = speed

                    # Send all servo targets in one batched call
                    if batch_ticks:
                        self._driver.write_all_targets(batch_ticks, batch_speeds)

                    # Build telemetry
                    servos_telemetry: dict[str, Any] = {}
                    for name, state in states.items():
                        ms = self._motion_states.get(name)
                        servos_telemetry[name] = {
                            "id": state.id,
                            "deg": state.deg,
                            "target_deg": ms.commanded_deg if ms else state.target_deg,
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
                if name in self._motion_states:
                    self._motion_states[name].desired_deg = deg
                    if speed is not None:
                        self._motion_states[name].commanded_speed = speed

        elif cmd_type == "set_torque":
            servo_name = params.get("servo", "")
            enabled = params.get("enabled", True)
            self._driver.set_torque(servo_name, enabled)

        elif cmd_type == "estop":
            self._driver.estop()
            # Reset all motion filters to current positions
            for ms in self._motion_states.values():
                ms.compliance.reset()
                ms.yield_offset = 0.0
