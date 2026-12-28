"""Abstract servo driver interface.

All servo drivers (mock, STS3215, etc.) must implement this interface.
The servo_bus module owns the single-writer loop and delegates actual
hardware I/O to the driver.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ServoState:
    """Snapshot of a single servo's state."""

    id: int
    deg: float = 0.0
    target_deg: float = 0.0
    load_pct: float = 0.0
    voltage_v: float = 0.0
    temp_c: int = 0
    torque: bool = True
    tick: int = 2048
    target_tick: int = 2048


class ServoDriver(ABC):
    """Abstract interface for a single servo on the bus."""

    def __init__(self, servo_id: int, center_tick: int = 2048) -> None:
        self.servo_id: int = servo_id
        self.center_tick: int = center_tick

    @abstractmethod
    def connect(self) -> None:
        """Open the communication channel (serial port, etc.)."""

    @abstractmethod
    def disconnect(self) -> None:
        """Close the communication channel."""

    @abstractmethod
    def set_target(self, tick: int, speed: int = 600) -> None:
        """Command the servo to move to *tick* at *speed*."""

    @abstractmethod
    def set_torque(self, enabled: bool) -> None:
        """Enable or disable torque on this servo."""

    @abstractmethod
    def read_state(self) -> ServoState:
        """Read the current state from the servo."""

    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if the driver is connected and healthy."""


class ServoBusDriver(ABC):
    """Abstract interface for a multi-servo bus driver.

    The bus driver manages the shared serial port and dispatches
    commands to individual servos.
    """

    def __init__(self, port: str, baudrate: int, servo_configs: dict[str, Any]) -> None:
        self.port: str = port
        self.baudrate: int = baudrate
        self.servo_configs: dict[str, Any] = servo_configs
        self._drivers: dict[str, ServoDriver] = {}

    @abstractmethod
    def connect(self) -> None:
        """Open the serial port and initialise all servo drivers."""

    @abstractmethod
    def disconnect(self) -> None:
        """Close the serial port and release all servo drivers."""

    @abstractmethod
    def get_driver(self, servo_name: str) -> ServoDriver:
        """Return the driver for the named servo."""

    @abstractmethod
    def read_all_states(self) -> dict[str, ServoState]:
        """Read state from all servos on the bus."""

    def write_all_targets(
        self,
        ticks: dict[str, int],
        speeds: dict[str, int],
        accel: int = 0,
    ) -> None:
        """Write position + speed targets to multiple servos in one batched call.

        Default implementation falls back to individual ``set_target`` calls.
        Real drivers should override this with a SyncWrite for efficiency.
        """
        for name, tick in ticks.items():
            speed = speeds.get(name, 600)
            try:
                driver = self.get_driver(name)
                driver.set_target(tick, speed)
            except KeyError:
                pass

    def set_torque(self, servo_name: str, enabled: bool) -> None:
        """Enable or disable torque on a single servo by name.

        Default implementation delegates to the per-servo driver.
        Real drivers should override this to send the serial command.
        """
        try:
            driver = self.get_driver(servo_name)
            driver.set_torque(enabled)
        except KeyError:
            pass

    def estop(self) -> None:
        """Emergency stop: disable torque on all servos.

        Default implementation iterates all drivers and disables torque.
        Real drivers should override this to broadcast torque-off in one packet.
        """
        for driver in self._drivers.values():
            try:
                driver.set_torque(False)
            except Exception:
                pass

    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if the bus is connected and healthy."""
