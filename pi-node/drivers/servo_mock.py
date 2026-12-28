"""Smooth simulated STS3215 servo driver for Windows development.

Simulates realistic servo behaviour: smooth interpolation toward target,
fluctuating voltage/load/temperature, and proper tick↔degree conversion.
"""

from __future__ import annotations

import math
import random
import threading
import time
from typing import Any

from drivers.servo_base import ServoBusDriver, ServoDriver, ServoState

# STS3215: 4096 ticks = 360°, so ~0.08789° per tick
TICKS_PER_DEG: float = 4096.0 / 360.0


def deg_to_tick(deg: float, center_tick: int = 2048) -> int:
    return int(round(center_tick + deg * TICKS_PER_DEG))


def tick_to_deg(tick: int, center_tick: int = 2048) -> float:
    return (tick - center_tick) / TICKS_PER_DEG


class MockServoDriver(ServoDriver):
    """Simulates a single STS3215 servo with smooth motion."""

    def __init__(
        self,
        servo_id: int,
        center_tick: int = 2048,
        min_deg: float = -135.0,
        max_deg: float = 135.0,
        default_speed: int = 600,
        max_temp_c: int = 65,
    ) -> None:
        super().__init__(servo_id, center_tick)
        self.min_deg = min_deg
        self.max_deg = max_deg
        self.default_speed = default_speed
        self.max_temp_c = max_temp_c

        self._tick: float = float(center_tick)
        self._target_tick: float = float(center_tick)
        self._speed: int = default_speed
        self._torque: bool = True
        self._connected: bool = False
        self._lock: threading.Lock = threading.Lock()

        # Simulated environmental values
        self._voltage_v: float = 12.0
        self._load_pct: float = 0.0
        self._temp_c: int = 30
        self._last_update: float = time.time()

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def set_target(self, tick: int, speed: int = 600) -> None:
        with self._lock:
            self._target_tick = float(tick)
            self._speed = speed

    def set_torque(self, enabled: bool) -> None:
        with self._lock:
            self._torque = enabled

    def read_state(self) -> ServoState:
        """Advance simulation and return current state."""
        now = time.time()
        with self._lock:
            dt = now - self._last_update
            self._last_update = now

            # Smooth interpolation toward target
            if self._torque:
                # Speed is in ticks/sec (STS3215 speed register is roughly ticks/sec).
                # speed=0 means "unlimited" on real hardware — use default_speed.
                effective_speed = self._speed if self._speed > 0 else self.default_speed
                max_delta = effective_speed * dt
                diff = self._target_tick - self._tick
                if abs(diff) <= max_delta:
                    self._tick = self._target_tick
                else:
                    self._tick += math.copysign(max_delta, diff)

                # Load is proportional to how far from target, with sign
                # matching the direction of motion (physically consistent)
                if abs(diff) > 0.01:
                    self._load_pct = math.copysign(
                        min(100.0, abs(diff) / 10.0 + random.uniform(0, 3)),
                        diff,
                    )
                else:
                    self._load_pct = 0.0
            else:
                self._load_pct = 0.0

            # Fluctuating voltage
            self._voltage_v = 12.0 + random.uniform(-0.3, 0.3)

            # Temperature drifts slowly toward a load-dependent equilibrium
            target_temp = 30 + int(self._load_pct * 0.3)
            self._temp_c += int((target_temp - self._temp_c) * 0.01) + random.randint(-1, 1)
            self._temp_c = max(25, min(self.max_temp_c, self._temp_c))

            tick_int = int(round(self._tick))
            target_tick_int = int(round(self._target_tick))

            return ServoState(
                id=self.servo_id,
                deg=round(tick_to_deg(tick_int, self.center_tick), 2),
                target_deg=round(tick_to_deg(target_tick_int, self.center_tick), 2),
                load_pct=round(self._load_pct, 1),
                voltage_v=round(self._voltage_v, 1),
                temp_c=self._temp_c,
                torque=self._torque,
                tick=tick_int,
                target_tick=target_tick_int,
            )

    def is_connected(self) -> bool:
        return self._connected


class MockServoBusDriver(ServoBusDriver):
    """Simulated multi-servo bus."""

    def __init__(self, port: str, baudrate: int, servo_configs: dict[str, Any]) -> None:
        super().__init__(port, baudrate, servo_configs)
        self._connected: bool = False

    def connect(self) -> None:
        for name, cfg in self.servo_configs.items():
            driver = MockServoDriver(
                servo_id=cfg.get("id", 1),
                center_tick=cfg.get("center_tick", 2048),
                min_deg=cfg.get("min_deg", -135.0),
                max_deg=cfg.get("max_deg", 135.0),
                default_speed=cfg.get("default_speed", 600),
                max_temp_c=cfg.get("max_temp_c", 65),
            )
            driver.connect()
            self._drivers[name] = driver
        self._connected = True

    def disconnect(self) -> None:
        for driver in self._drivers.values():
            driver.disconnect()
        self._drivers.clear()
        self._connected = False

    def get_driver(self, servo_name: str) -> ServoDriver:
        return self._drivers[servo_name]

    def read_all_states(self) -> dict[str, ServoState]:
        return {name: driver.read_state() for name, driver in self._drivers.items()}

    def is_connected(self) -> bool:
        return self._connected
