#!/usr/bin/env python3
"""Servo ID setup utility for Feetech STS3215 servos.

Standalone CLI tool for first-time hardware bring-up.  All factory-new
Feetech STS3215 servos ship with ID = 1, so you must assign unique IDs
before connecting multiple servos to the same bus.

Usage:
    # Scan bus (IDs 1..20) and print found servos
    python tools/servo_setup.py --port /dev/ttyUSB0 --scan

    # Change a SINGLE connected servo from ID 1 to ID 2
    python tools/servo_setup.py --port /dev/ttyUSB0 --set-id --from 1 --to 2

    # Move a servo gently to center (tick 2048) at low speed (200)
    python tools/servo_setup.py --port /dev/ttyUSB0 --center 1
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# Ensure pi-node is on sys.path so we can import drivers
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from drivers.servo_sts3215 import (
    BROADCAST_ID,
    REG_ID,
    REG_LOCK,
    REG_PRESENT_POSITION,
    REG_PRESENT_TEMPERATURE,
    REG_PRESENT_VOLTAGE,
    REG_TORQUE_ENABLE,
    REG_GOAL_POSITION,
    REG_GOAL_SPEED,
    _build_packet,
    _parse_status_packet,
    _checksum,
)


def _open_serial(port: str, baudrate: int = 1000000):
    """Open a serial connection."""
    import serial

    ser = serial.Serial(
        port=port,
        baudrate=baudrate,
        timeout=0.1,
        write_timeout=0.1,
    )
    ser.reset_input_buffer()
    ser.reset_output_buffer()
    return ser


def _send_and_read(ser, packet: bytes, expect_response: bool = True) -> bytes | None:
    """Send a packet and optionally read the response."""
    ser.write(packet)
    if not expect_response:
        return b""
    header = ser.read(4)
    if len(header) < 4 or header[0] != 0xFF or header[1] != 0xFF:
        return None
    length = header[3]
    remaining = length - 1
    rest = ser.read(remaining)
    if len(rest) < remaining:
        return None
    return header + rest


def _ping(ser, servo_id: int) -> bool:
    """Ping a servo. Returns True if it responds."""
    packet = _build_packet(servo_id, 0x01)
    response = _send_and_read(ser, packet)
    if response is None:
        return False
    parsed = _parse_status_packet(response)
    return parsed is not None and parsed[1] == 0


def _read_register(ser, servo_id: int, address: int, length: int) -> bytes | None:
    """Read bytes from a servo register."""
    params = bytes([address, length])
    packet = _build_packet(servo_id, 0x02, params)
    response = _send_and_read(ser, packet)
    if response is None:
        return None
    parsed = _parse_status_packet(response)
    if parsed is None:
        return None
    _, error, data = parsed
    if error != 0:
        return None
    return data


def _write_register(ser, servo_id: int, address: int, data: bytes) -> None:
    """Write bytes to a servo register."""
    params = bytes([address]) + data
    packet = _build_packet(servo_id, 0x03, params)
    _send_and_read(ser, packet, expect_response=False)


def _scan(ser, max_id: int = 20) -> None:
    """Scan the bus for servos and print their info."""
    print(f"Scanning bus for servos (IDs 1..{max_id})...")
    print()
    found = 0
    for servo_id in range(1, max_id + 1):
        if _ping(ser, servo_id):
            found += 1
            # Read position, voltage, temperature
            pos_raw = _read_register(ser, servo_id, REG_PRESENT_POSITION, 2)
            volt_raw = _read_register(ser, servo_id, REG_PRESENT_VOLTAGE, 1)
            temp_raw = _read_register(ser, servo_id, REG_PRESENT_TEMPERATURE, 1)

            pos = int.from_bytes(pos_raw, "little") if pos_raw and len(pos_raw) >= 2 else -1
            volt = volt_raw[0] * 0.1 if volt_raw and len(volt_raw) >= 1 else -1
            temp = temp_raw[0] if temp_raw and len(temp_raw) >= 1 else -1

            print(f"  ID={servo_id:3d}  pos={pos:5d}  voltage={volt:5.1f}V  temp={temp:3d}°C")
        time.sleep(0.01)  # Small delay between pings

    print()
    if found == 0:
        print("No servos found on the bus.")
    else:
        print(f"Found {found} servo(s).")


def _set_id(ser, from_id: int, to_id: int) -> None:
    """Change a servo's ID from from_id to to_id.

    Safety: pings from_id first and verifies only one servo responds
    before unlocking EEPROM.
    """
    print(f"Changing servo ID from {from_id} to {to_id}...")

    # Safety check: verify from_id responds
    if not _ping(ser, from_id):
        print(f"ERROR: No servo responded at ID={from_id}. Aborting.")
        return

    # Safety check: verify to_id does NOT already exist
    if _ping(ser, to_id):
        print(f"ERROR: A servo already exists at ID={to_id}. Aborting.")
        return

    print(f"  Servo at ID={from_id} found. ID={to_id} is free.")

    # Unlock EEPROM
    print("  Unlocking EEPROM (Lock=0)...")
    _write_register(ser, from_id, REG_LOCK, bytes([0]))
    time.sleep(0.1)

    # Write new ID
    print(f"  Writing new ID={to_id}...")
    _write_register(ser, from_id, REG_ID, bytes([to_id]))
    time.sleep(0.1)

    # Re-lock EEPROM
    print("  Re-locking EEPROM (Lock=1)...")
    _write_register(ser, to_id, REG_LOCK, bytes([1]))
    time.sleep(0.1)

    # Verify
    if _ping(ser, to_id):
        print(f"  SUCCESS: Servo now responds at ID={to_id}.")
    else:
        print(f"  WARNING: Servo does not respond at ID={to_id}. Check wiring.")

    if _ping(ser, from_id):
        print(f"  WARNING: Servo still responds at old ID={from_id}!")


def _center(ser, servo_id: int, speed: int = 200) -> None:
    """Move a servo gently to center position (tick 2048)."""
    print(f"Centering servo ID={servo_id} at tick 2048, speed={speed}...")

    if not _ping(ser, servo_id):
        print(f"ERROR: No servo responded at ID={servo_id}. Aborting.")
        return

    # Enable torque
    _write_register(ser, servo_id, REG_TORQUE_ENABLE, bytes([1]))
    time.sleep(0.05)

    # Write goal position and speed
    _write_register(ser, servo_id, REG_GOAL_POSITION, (2048).to_bytes(2, "little"))
    _write_register(ser, servo_id, REG_GOAL_SPEED, speed.to_bytes(2, "little"))

    print("  Command sent. Servo should be moving to center.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Feetech STS3215 servo setup utility",
    )
    parser.add_argument(
        "--port",
        type=str,
        default="/dev/ttyUSB0",
        help="Serial port (default: /dev/ttyUSB0)",
    )
    parser.add_argument(
        "--baudrate",
        type=int,
        default=1000000,
        help="Baud rate (default: 1000000)",
    )
    parser.add_argument(
        "--scan",
        action="store_true",
        help="Scan the bus for servos",
    )
    parser.add_argument(
        "--set-id",
        action="store_true",
        help="Change a servo's ID",
    )
    parser.add_argument(
        "--from",
        type=int,
        dest="from_id",
        default=1,
        help="Current servo ID (default: 1)",
    )
    parser.add_argument(
        "--to",
        type=int,
        dest="to_id",
        default=2,
        help="New servo ID (default: 2)",
    )
    parser.add_argument(
        "--center",
        type=int,
        metavar="ID",
        default=None,
        help="Move servo with given ID to center position",
    )
    parser.add_argument(
        "--speed",
        type=int,
        default=200,
        help="Speed for --center command (default: 200)",
    )

    args = parser.parse_args()

    if not (args.scan or args.set_id or args.center is not None):
        parser.print_help()
        sys.exit(1)

    try:
        ser = _open_serial(args.port, args.baudrate)
    except Exception as exc:
        print(f"ERROR: Failed to open {args.port}: {exc}")
        sys.exit(1)

    try:
        if args.scan:
            _scan(ser)

        if args.set_id:
            _set_id(ser, args.from_id, args.to_id)

        if args.center is not None:
            _center(ser, args.center, args.speed)
    finally:
        ser.close()


if __name__ == "__main__":
    main()
