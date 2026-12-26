"""Feetech STS3215-12V servo bus driver (Protocol 0 / STS half-duplex UART).

Implements the ``ServoBusDriver`` interface for real STS3215 servos connected
via a half-duplex UART adapter (e.g. Feetech U2D2 or any USB-to-TTL adapter
with a direction-control GPIO).

Protocol reference: Feetech SCS/STS Serial Communication Protocol.

Packet format:
    [0xFF, 0xFF, ID, Length, Instruction, Parameters..., Checksum]

    Checksum = ~(ID + Length + Instruction + sum(Parameters)) & 0xFF

Instructions:
    0x01 = PING
    0x02 = READ
    0x03 = WRITE
    0x04 = REG_WRITE
    0x05 = ACTION
    0x06 = RESET
    0x83 = SYNC_WRITE
    0x84 = SYNC_READ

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
import time
from typing import Any

from drivers.servo_base import ServoBusDriver, ServoDriver, ServoState
from drivers.servo_mock import deg_to_tick, tick_to_deg

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Protocol constants
# ---------------------------------------------------------------------------

# Instructions
INST_PING = 0x01
INST_READ = 0x02
INST_WRITE = 0x03
INST_REG_WRITE = 0x04
INST_ACTION = 0x05
INST_RESET = 0x06
INST_SYNC_WRITE = 0x83
INST_SYNC_READ = 0x84

# Register addresses
REG_ID = 5
REG_P_COEFF = 21
REG_D_COEFF = 22
REG_I_COEFF = 23
REG_TORQUE_ENABLE = 40
REG_ACCELERATION = 41
REG_GOAL_POSITION = 42
REG_GOAL_SPEED = 46
REG_TORQUE_LIMIT = 48
REG_LOCK = 55
REG_PRESENT_POSITION = 56
REG_PRESENT_LOAD = 60
REG_PRESENT_VOLTAGE = 62
REG_PRESENT_TEMPERATURE = 63
REG_PRESENT_CURRENT = 69

# Broadcast ID
BROADCAST_ID = 0xFE

# STS3215: 4096 ticks = 360°
TICKS_PER_DEG: float = 4096.0 / 360.0

# Maximum consecutive failures before marking bus as error
MAX_CONSECUTIVE_FAILURES = 5


# ---------------------------------------------------------------------------
# Low-level packet helpers
# ---------------------------------------------------------------------------


def _checksum(data: bytes) -> int:
    """Compute STS protocol checksum: ~(sum of all bytes after header) & 0xFF."""
    return (~sum(data)) & 0xFF


def _build_packet(servo_id: int, instruction: int, params: bytes = b"") -> bytes:
    """Build a complete STS protocol packet."""
    length = len(params) + 2  # instruction + checksum
    body = bytes([servo_id, length, instruction]) + params
    return b"\xff\xff" + body + bytes([_checksum(body)])


def _parse_status_packet(data: bytes) -> tuple[int, int, bytes] | None:
    """Parse a status response packet.

    Returns (servo_id, error_code, params) or None if malformed.
    """
    if len(data) < 6:
        return None
    if data[0] != 0xFF or data[1] != 0xFF:
        return None
    servo_id = data[2]
    length = data[3]
    error = data[4]
    params = data[5 : 5 + length - 2]
    # Verify checksum
    expected_checksum = _checksum(data[2:-1])
    if data[-1] != expected_checksum:
        return None
    return servo_id, error, params


# ---------------------------------------------------------------------------
# Single servo driver
# ---------------------------------------------------------------------------


class STS3215ServoDriver(ServoDriver):
    """Driver for a single STS3215 servo on the bus.

    This class does NOT own the serial port — it delegates all I/O to the
    parent ``STS3215ServoBusDriver`` via a shared serial interface.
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
    """Multi-servo bus driver for Feetech STS3215 servos.

    Manages the shared serial port and dispatches commands to individual
    servos.  Uses SyncWrite for batched position/speed writes and SyncRead
    (or individual reads) for state polling.
    """

    def __init__(
        self,
        port: str,
        baudrate: int,
        servo_configs: dict[str, Any],
        compliance: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(port, baudrate, servo_configs)
        self._serial: Any = None  # serial.Serial, lazily imported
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
        import serial  # lazy import — only needed on real hardware

        self._serial = serial.Serial(
            port=self.port,
            baudrate=self.baudrate,
            timeout=0.05,  # 50 ms timeout per read
            write_timeout=0.05,
        )
        self._serial.reset_input_buffer()
        self._serial.reset_output_buffer()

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
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected and self._serial is not None and self._serial.is_open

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

        for name, driver in self._drivers.items():
            servo_id = driver.servo_id
            try:
                # Lock = 1 (RAM only, don't wear EEPROM)
                self._write_register(servo_id, REG_LOCK, bytes([1]))
                # P_Coefficient
                self._write_register(servo_id, REG_P_COEFF, bytes([p_gain]))
                # D_Coefficient
                self._write_register(servo_id, REG_D_COEFF, bytes([d_gain]))
                # Torque_Limit (2 bytes LE)
                self._write_register(
                    servo_id,
                    REG_TORQUE_LIMIT,
                    torque_limit.to_bytes(2, "little"),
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
    # Low-level I/O
    # ------------------------------------------------------------------

    def _send_packet(self, packet: bytes, expect_response: bool = True) -> bytes | None:
        """Send a packet and optionally read the response."""
        if self._serial is None:
            return None
        with self._lock:
            self._serial.write(packet)
            if not expect_response:
                return b""
            # Read response: header (2) + id (1) + length (1) + error (1) + params + checksum (1)
            # Minimum response: 6 bytes (no params)
            # Read first 4 bytes to determine length
            header = self._serial.read(4)
            if len(header) < 4 or header[0] != 0xFF or header[1] != 0xFF:
                return None
            length = header[3]
            remaining = length - 1  # error byte + params + checksum
            rest = self._serial.read(remaining)
            if len(rest) < remaining:
                return None
            return header + rest

    def _write_register(self, servo_id: int, address: int, data: bytes) -> None:
        """Write bytes to a servo register."""
        params = bytes([address]) + data
        packet = _build_packet(servo_id, INST_WRITE, params)
        self._send_packet(packet, expect_response=False)

    def _read_register(self, servo_id: int, address: int, length: int) -> bytes | None:
        """Read bytes from a servo register. Returns raw bytes or None."""
        params = bytes([address, length])
        packet = _build_packet(servo_id, INST_READ, params)
        response = self._send_packet(packet, expect_response=True)
        if response is None:
            return None
        parsed = _parse_status_packet(response)
        if parsed is None:
            return None
        _, error, data = parsed
        if error != 0:
            logger.debug("Servo %d read error: 0x%02X", servo_id, error)
            return None
        return data

    def _ping(self, servo_id: int) -> bool:
        """Ping a servo. Returns True if it responds."""
        packet = _build_packet(servo_id, INST_PING)
        response = self._send_packet(packet, expect_response=True)
        if response is None:
            return False
        parsed = _parse_status_packet(response)
        return parsed is not None and parsed[1] == 0

    # ------------------------------------------------------------------
    # High-level operations
    # ------------------------------------------------------------------

    def write_all_targets(
        self,
        ticks: dict[str, int],
        speeds: dict[str, int],
    ) -> None:
        """Write position + speed targets to all specified servos in one SyncWrite.

        Parameters
        ----------
        ticks : dict[str, int]
            Map of servo name → target tick (0..4095).
        speeds : dict[str, int]
            Map of servo name → speed (0..4095, 0=unlimited).
        """
        if self._serial is None:
            return

        # Build SyncWrite packet for Goal_Position (42) + Goal_Speed (46)
        # SyncWrite format: [0xFF, 0xFF, 0xFE, Length, 0x83, StartAddr, LengthPerServo,
        #                    ID1, Param1..., ID2, Param2..., Checksum]
        # We write 6 bytes per servo: Goal_Position (2) + Goal_Speed (2) + padding (2)
        # Actually, we need to write from address 42, 6 bytes per servo:
        #   bytes 0-1: Goal_Position
        #   bytes 2-3: Acceleration (skip, write 0)
        #   bytes 4-5: Goal_Speed
        # Wait — address 42 is Goal_Position (2 bytes), 44 is Acceleration (1 byte),
        # 45 is reserved, 46 is Goal_Speed (2 bytes). So from 42, we write 6 bytes.

        params = bytes([REG_GOAL_POSITION, 6])  # start addr + bytes per servo
        for name, tick in ticks.items():
            driver = self._drivers.get(name)
            if driver is None:
                continue
            speed = speeds.get(name, driver.default_speed)
            servo_id = driver.servo_id
            # Goal_Position (2 bytes LE) + Accel (1 byte) + Reserved (1 byte) + Goal_Speed (2 bytes LE)
            params += bytes([servo_id])
            params += tick.to_bytes(2, "little")
            params += bytes([0])  # Acceleration = 0 (disabled)
            params += bytes([0])  # Reserved
            params += speed.to_bytes(2, "little")

        packet = _build_packet(BROADCAST_ID, INST_SYNC_WRITE, params)
        self._send_packet(packet, expect_response=False)

    def read_all_states(self) -> dict[str, ServoState]:
        """Read state from all servos on the bus.

        Reads registers 56..69 (Present_Position through Present_Current)
        in one contiguous block per servo, then parses the results.
        """
        if self._serial is None:
            return {}

        states: dict[str, ServoState] = {}

        for name, driver in self._drivers.items():
            servo_id = driver.servo_id
            try:
                # Read registers 56..69 (14 bytes: pos(2) + speed(2) + load(2) + voltage(1) + temp(1) + current(2) + reserved(4))
                # Actually: 56=pos(2), 58=speed(2), 60=load(2), 62=voltage(1), 63=temp(1), 64=reserved(5), 69=current(2)
                # Read 56..69 = 14 bytes
                raw = self._read_register(servo_id, REG_PRESENT_POSITION, 14)

                if raw is None or len(raw) < 14:
                    # Tolerate single dropped packet
                    self._consecutive_failures += 1
                    if self._consecutive_failures > MAX_CONSECUTIVE_FAILURES:
                        self._connected = False
                        logger.error(
                            "Servo bus marked as error after %d consecutive failures",
                            self._consecutive_failures,
                        )
                    # Return last known state if available
                    if name in self._last_known_states:
                        states[name] = self._last_known_states[name]
                    else:
                        states[name] = ServoState(id=servo_id)
                    continue

                self._consecutive_failures = 0

                # Parse registers
                pos_tick = int.from_bytes(raw[0:2], "little")
                # speed = int.from_bytes(raw[2:4], "little")  # not needed for telemetry
                load_raw = int.from_bytes(raw[4:6], "little")
                voltage_raw = raw[6]
                temp_c = raw[7]
                # current = int.from_bytes(raw[13:15], "little")  # beyond 14 bytes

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
                logger.warning("Failed to read state from servo %s (ID=%d): %s", name, servo_id, exc)
                if name in self._last_known_states:
                    states[name] = self._last_known_states[name]
                else:
                    states[name] = ServoState(id=servo_id)

        return states

    # ------------------------------------------------------------------
    # Per-servo operations (delegated from ServoBusModule)
    # ------------------------------------------------------------------

    def _set_servo_target(self, servo_name: str, tick: int, speed: int) -> None:
        """Write a single servo's target position and speed."""
        driver = self._drivers.get(servo_name)
        if driver is None:
            return
        driver.set_target(tick, speed)
        # Write Goal_Position + Goal_Speed
        self._write_register(driver.servo_id, REG_GOAL_POSITION, tick.to_bytes(2, "little"))
        self._write_register(driver.servo_id, REG_GOAL_SPEED, speed.to_bytes(2, "little"))

    def _set_servo_torque(self, servo_name: str, enabled: bool) -> None:
        """Enable or disable torque on a single servo."""
        driver = self._drivers.get(servo_name)
        if driver is None:
            return
        driver.set_torque(enabled)
        self._write_register(
            driver.servo_id,
            REG_TORQUE_ENABLE,
            bytes([1 if enabled else 0]),
        )
