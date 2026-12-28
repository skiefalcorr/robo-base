"""Feetech STS3215-12V servo bus driver using the official ``scservo_sdk``.

Implements the ``ServoBusDriver`` interface for real STS3215 servos connected
via a half-duplex UART adapter (e.g. Feetech U2D2 or any USB-to-TTL adapter
with a direction-control GPIO).

Uses the ``ftservo-python-sdk`` package (``scservo_sdk`` module) which wraps
the Feetech SCS/STS serial protocol.  All serial I/O is delegated to
``PortHandler`` + ``sms_sts``; this module adds the pi-node abstractions
(per-servo drivers, compliance setup, batched writes, state polling).

Register map (STS3215):
    5  : ID (1 byte)
    21 : P_Coefficient (1 byte, default 32)
    22 : D_Coefficient (1 byte, default 32)
    23 : I_Coefficient (1 byte, default 0)
    40 : Torque_Enable (1 byte: 0=off, 1=on)
    41 : Acceleration (1 byte: 0=max/disabled)
    42 : Goal_Position (2 bytes LE, 0..4095)
    46 : Goal_Speed (2 bytes LE, 0..4095, 0=unlimited)
    48 : Torque_Limit (2 bytes LE, 0..1000)
    55 : Lock (1 byte: 1=RAM only, 0=EEPROM write)
    56 : Present_Position (2 bytes LE, 0..4095)
    60 : Present_Load (2 bytes LE: bit 10=sign, bits 0-9=magnitude 0..1000)
    62 : Present_Voltage (1 byte, 0.1V units)
    63 : Present_Temperature (1 byte, °C)
    69 : Present_Current (2 bytes LE, 6.5mA units)
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from drivers.servo_base import ServoBusDriver, ServoDriver, ServoState
from drivers.servo_mock import deg_to_tick, tick_to_deg

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Register constants (explicit, for compliance setup and state reads)
# ---------------------------------------------------------------------------

REG_P_COEFF = 21
REG_D_COEFF = 22
REG_TORQUE_ENABLE = 40
REG_TORQUE_LIMIT = 48
REG_LOCK = 55
REG_PRESENT_POSITION = 56

# STS3215: 4096 ticks = 360°
TICKS_PER_DEG: float = 4096.0 / 360.0

# Maximum consecutive failures before logging a bus error
MAX_CONSECUTIVE_FAILURES = 5


# ---------------------------------------------------------------------------
# Single servo driver (state holder; I/O delegated to the bus driver)
# ---------------------------------------------------------------------------


class STS3215ServoDriver(ServoDriver):
    """Driver for a single STS3215 servo on the bus.

    This class does NOT own the serial port — it delegates all I/O to the
    parent ``STS3215ServoBusDriver`` via ``scservo_sdk``.
    """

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
        self._connected: bool = False
        self._torque: bool = True
        self._target_tick: int = center_tick
        self._target_deg: float = 0.0
        self._lock: threading.Lock = threading.Lock()

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def set_target(self, tick: int, speed: int = 600) -> None:
        with self._lock:
            self._target_tick = tick
            self._target_deg = tick_to_deg(tick, self.center_tick)

    def set_torque(self, enabled: bool) -> None:
        with self._lock:
            self._torque = enabled

    def read_state(self) -> ServoState:
        """Read state — overridden by bus driver for actual hardware reads."""
        raise NotImplementedError(
            "Use STS3215ServoBusDriver.read_all_states() for hardware reads"
        )

    def is_connected(self) -> bool:
        return self._connected


# ---------------------------------------------------------------------------
# Bus driver
# ---------------------------------------------------------------------------


class STS3215ServoBusDriver(ServoBusDriver):
    """Multi-servo bus driver for Feetech STS3215 servos via ``scservo_sdk``.

    Manages the shared serial port (via ``PortHandler``) and dispatches
    commands to individual servos (via ``sms_sts``).  Uses SyncWrite for
    batched position/speed writes and individual reads for state polling.
    """

    def __init__(
        self,
        port: str,
        baudrate: int,
        servo_configs: dict[str, Any],
        compliance: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(port, baudrate, servo_configs)
        self._port_handler: Any = None  # scservo_sdk.PortHandler, lazily created
        self._packet_handler: Any = None  # scservo_sdk.sms_sts, lazily created
        self._connected: bool = False
        self._lock: threading.Lock = threading.Lock()
        self._consecutive_failures: int = 0
        self._compliance: dict[str, Any] = compliance or {}
        self._last_known_states: dict[str, ServoState] = {}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Open the serial port and initialise all servo drivers."""
        from scservo_sdk import PortHandler, sms_sts  # lazy import — hardware only

        self._port_handler = PortHandler(self.port)
        if not self._port_handler.openPort():
            raise RuntimeError(f"Failed to open serial port {self.port}")
        if not self._port_handler.setBaudRate(self.baudrate):
            self._port_handler.closePort()
            raise RuntimeError(
                f"Failed to set baud rate {self.baudrate} on {self.port}"
            )

        self._packet_handler = sms_sts(self._port_handler)

        # Create per-servo drivers
        for name, cfg in self.servo_configs.items():
            driver = STS3215ServoDriver(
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
        self._consecutive_failures = 0

        # Apply compliance settings (RAM-only writes)
        if self._compliance.get("enabled", False):
            self._apply_compliance_settings()

        logger.info("STS3215 bus connected on %s @ %d baud", self.port, self.baudrate)

    def disconnect(self) -> None:
        for driver in self._drivers.values():
            driver.disconnect()
        self._drivers.clear()
        if self._port_handler is not None:
            try:
                self._port_handler.closePort()
            except Exception:
                pass
            self._port_handler = None
        self._packet_handler = None
        self._connected = False

    def is_connected(self) -> bool:
        return (
            self._connected
            and self._port_handler is not None
            and self._port_handler.is_open
        )

    def get_driver(self, servo_name: str) -> ServoDriver:
        return self._drivers[servo_name]

    # ------------------------------------------------------------------
    # Compliance setup
    # ------------------------------------------------------------------

    def _apply_compliance_settings(self) -> None:
        """Write RAM compliance parameters to all servos on the bus."""
        p_gain = self._compliance.get("p_gain", 14)
        d_gain = self._compliance.get("d_gain", 8)
        torque_limit_pct = self._compliance.get("torque_limit_pct", 45)
        torque_limit = int(torque_limit_pct * 10)  # 0..100% → 0..1000

        with self._lock:
            for name, driver in self._drivers.items():
                servo_id = driver.servo_id
                try:
                    # Lock = 1 (RAM only, don't wear EEPROM)
                    self._packet_handler.write1ByteTxRx(servo_id, REG_LOCK, 1)
                    # P_Coefficient
                    self._packet_handler.write1ByteTxRx(servo_id, REG_P_COEFF, p_gain)
                    # D_Coefficient
                    self._packet_handler.write1ByteTxRx(servo_id, REG_D_COEFF, d_gain)
                    # Torque_Limit (2 bytes LE)
                    self._packet_handler.write2ByteTxRx(
                        servo_id, REG_TORQUE_LIMIT, torque_limit
                    )
                    logger.info(
                        "Applied compliance to servo %s (ID=%d): P=%d, D=%d, TorqueLimit=%d",
                        name, servo_id, p_gain, d_gain, torque_limit,
                    )
                except Exception as exc:
                    logger.warning(
                        "Failed to apply compliance to servo %s (ID=%d): %s",
                        name, servo_id, exc,
                    )

    # ------------------------------------------------------------------
    # High-level operations
    # ------------------------------------------------------------------

    def write_all_targets(
        self,
        ticks: dict[str, int],
        speeds: dict[str, int],
        accel: int = 0,
    ) -> None:
        """Write position + speed targets to all specified servos in one SyncWrite.

        Parameters
        ----------
        ticks : dict[str, int]
            Map of servo name → target tick (0..4095).
        speeds : dict[str, int]
            Map of servo name → speed (0..4095, 0=unlimited).
        accel : int
            Acceleration byte (0..254, 0=disabled/max).
        """
        if self._packet_handler is None:
            return

        accel = max(0, min(254, accel))

        with self._lock:
            for name, tick in ticks.items():
                driver = self._drivers.get(name)
                if driver is None:
                    continue
                speed = speeds.get(name, driver.default_speed)
                tick = max(0, min(4095, tick))
                speed = max(0, min(4095, speed))
                servo_id = driver.servo_id

                self._packet_handler.SyncWritePosEx(servo_id, tick, speed, accel)

                # Update per-servo driver state
                driver.set_target(tick, speed)

            # Transmit all queued SyncWrite commands in one packet
            self._packet_handler.groupSyncWrite.txPacket()
            self._packet_handler.groupSyncWrite.clearParam()

    def set_torque(self, servo_name: str, enabled: bool) -> None:
        """Enable or disable torque on a single servo."""
        driver = self._drivers.get(servo_name)
        if driver is None or self._packet_handler is None:
            return
        driver.set_torque(enabled)
        with self._lock:
            self._packet_handler.write1ByteTxRx(
                driver.servo_id,
                REG_TORQUE_ENABLE,
                1 if enabled else 0,
            )

    def estop(self) -> None:
        """Emergency stop: broadcast torque-off to all servos in one packet."""
        if self._packet_handler is None:
            return
        # Mark all drivers as torque-off
        for driver in self._drivers.values():
            driver.set_torque(False)
        # Broadcast torque-off in one packet
        with self._lock:
            from scservo_sdk import BROADCAST_ID

            self._packet_handler.write1ByteTxOnly(
                BROADCAST_ID, REG_TORQUE_ENABLE, 0
            )

    def read_all_states(self) -> dict[str, ServoState]:
        """Read state from all servos on the bus.

        Reads registers 56..63 (8 bytes: pos(2) + speed(2) + load(2) +
        voltage(1) + temp(1)) per servo via ``readTxRx``.
        """
        if self._packet_handler is None:
            return {}

        states: dict[str, ServoState] = {}

        with self._lock:
            for name, driver in self._drivers.items():
                servo_id = driver.servo_id
                try:
                    data, comm_result, _error = self._packet_handler.readTxRx(
                        servo_id, REG_PRESENT_POSITION, 8
                    )

                    if comm_result != 0 or len(data) < 8:
                        # Transient failure — track but don't permanently disconnect
                        self._consecutive_failures += 1
                        if self._consecutive_failures > MAX_CONSECUTIVE_FAILURES:
                            logger.error(
                                "Servo bus: %d consecutive read failures "
                                "(port still open, continuing to retry)",
                                self._consecutive_failures,
                            )
                        # Return last known state if available
                        if name in self._last_known_states:
                            states[name] = self._last_known_states[name]
                        else:
                            states[name] = ServoState(id=servo_id)
                        continue

                    # Successful read — reset failure counter
                    self._consecutive_failures = 0

                    # Parse registers
                    pos_tick = data[0] | (data[1] << 8)
                    # speed = data[2] | (data[3] << 8)  # not needed for telemetry
                    load_raw = data[4] | (data[5] << 8)
                    voltage_raw = data[6]
                    temp_c = data[7]

                    # Decode load: bit 10 = sign, bits 0-9 = magnitude (0..1000 → 0..100%)
                    load_magnitude = load_raw & 0x03FF
                    load_sign = (load_raw >> 10) & 0x01
                    load_pct = load_magnitude / 10.0
                    if load_sign:
                        load_pct = -load_pct

                    voltage_v = voltage_raw * 0.1

                    with driver._lock:
                        torque = driver._torque
                        target_tick = driver._target_tick
                        target_deg = driver._target_deg

                    state = ServoState(
                        id=servo_id,
                        deg=round(tick_to_deg(pos_tick, driver.center_tick), 2),
                        target_deg=round(target_deg, 2),
                        load_pct=round(load_pct, 1),
                        voltage_v=round(voltage_v, 1),
                        temp_c=temp_c,
                        torque=torque,
                        tick=pos_tick,
                        target_tick=target_tick,
                    )
                    states[name] = state
                    self._last_known_states[name] = state

                except Exception as exc:
                    logger.warning(
                        "Failed to read state from servo %s (ID=%d): %s",
                        name, servo_id, exc,
                    )
                    if name in self._last_known_states:
                        states[name] = self._last_known_states[name]
                    else:
                        states[name] = ServoState(id=servo_id)

        return states
