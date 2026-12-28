#!/usr/bin/env python3
"""Servo ID setup utility for Feetech STS3215 servos.

Standalone CLI tool for first-time hardware bring-up.  All factory-new
Feetech STS3215 servos ship with ID = 1, so you must assign unique IDs
before connecting multiple servos to the same bus.

Uses the official ``scservo_sdk`` (``ftservo-python-sdk``) package.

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

# Register constants (STS3215)
REG_ID = 5
REG_LOCK = 55
REG_TORQUE_ENABLE = 40
REG_PRESENT_POSITION = 56


def _open_port(port: str, baudrate: int = 1000000):
    """Open a serial connection via scservo_sdk PortHandler."""
    from scservo_sdk import PortHandler, sms_sts

    port_handler = PortHandler(port)
    if not port_handler.openPort():
        raise RuntimeError(f"Failed to open port {port}")
    if not port_handler.setBaudRate(baudrate):
        port_handler.closePort()
        raise RuntimeError(f"Failed to set baud rate {baudrate}")

    packet_handler = sms_sts(port_handler)
    return port_handler, packet_handler


def _scan(packet_handler, max_id: int = 20) -> None:
    """Scan the bus for servos and print their info."""
    from scservo_sdk import COMM_SUCCESS

    print(f"Scanning bus for servos (IDs 1..{max_id})...")
    print()
    found = 0
    for servo_id in range(1, max_id + 1):
        model, comm_result, _ = packet_handler.ping(servo_id)
        if comm_result == COMM_SUCCESS:
            found += 1
            # Read registers 56..63 (8 bytes: pos, speed, load, voltage, temp)
            data, comm_result, _ = packet_handler.readTxRx(servo_id, REG_PRESENT_POSITION, 8)
            if comm_result == COMM_SUCCESS and len(data) >= 8:
                pos = data[0] | (data[1] << 8)
                volt = data[6] * 0.1
                temp = data[7]
            else:
                pos = -1
                volt = -1
                temp = -1

            print(f"  ID={servo_id:3d}  pos={pos:5d}  voltage={volt:5.1f}V  temp={temp:3d}°C")
        time.sleep(0.01)  # Small delay between pings

    print()
    if found == 0:
        print("No servos found on the bus.")
    else:
        print(f"Found {found} servo(s).")


def _set_id(packet_handler, from_id: int, to_id: int) -> None:
    """Change a servo's ID from from_id to to_id.

    Safety: pings from_id first and verifies to_id does not already exist
    before unlocking EEPROM.
    """
    from scservo_sdk import COMM_SUCCESS

    print(f"Changing servo ID from {from_id} to {to_id}...")

    # Safety check: verify from_id responds
    _, comm_result, _ = packet_handler.ping(from_id)
    if comm_result != COMM_SUCCESS:
        print(f"ERROR: No servo responded at ID={from_id}. Aborting.")
        return

    # Safety check: verify to_id does NOT already exist
    _, comm_result, _ = packet_handler.ping(to_id)
    if comm_result == COMM_SUCCESS:
        print(f"ERROR: A servo already exists at ID={to_id}. Aborting.")
        return

    print(f"  Servo at ID={from_id} found. ID={to_id} is free.")

    # Unlock EEPROM
    print("  Unlocking EEPROM (Lock=0)...")
    packet_handler.write1ByteTxRx(from_id, REG_LOCK, 0)
    time.sleep(0.1)

    # Write new ID
    print(f"  Writing new ID={to_id}...")
    packet_handler.write1ByteTxRx(from_id, REG_ID, to_id)
    time.sleep(0.1)

    # Re-lock EEPROM
    print("  Re-locking EEPROM (Lock=1)...")
    packet_handler.write1ByteTxRx(to_id, REG_LOCK, 1)
    time.sleep(0.1)

    # Verify
    _, comm_result, _ = packet_handler.ping(to_id)
    if comm_result == COMM_SUCCESS:
        print(f"  SUCCESS: Servo now responds at ID={to_id}.")
    else:
        print(f"  WARNING: Servo does not respond at ID={to_id}. Check wiring.")

    _, comm_result, _ = packet_handler.ping(from_id)
    if comm_result == COMM_SUCCESS:
        print(f"  WARNING: Servo still responds at old ID={from_id}!")


def _center(packet_handler, servo_id: int, speed: int = 200) -> None:
    """Move a servo gently to center position (tick 2048)."""
    from scservo_sdk import COMM_SUCCESS

    print(f"Centering servo ID={servo_id} at tick 2048, speed={speed}...")

    _, comm_result, _ = packet_handler.ping(servo_id)
    if comm_result != COMM_SUCCESS:
        print(f"ERROR: No servo responded at ID={servo_id}. Aborting.")
        return

    # Enable torque
    packet_handler.write1ByteTxRx(servo_id, REG_TORQUE_ENABLE, 1)
    time.sleep(0.05)

    # Write position, speed, and gentle acceleration atomically
    packet_handler.WritePosEx(servo_id, 2048, speed, 50)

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
        port_handler, packet_handler = _open_port(args.port, args.baudrate)
    except Exception as exc:
        print(f"ERROR: Failed to open {args.port}: {exc}")
        sys.exit(1)

    try:
        if args.scan:
            _scan(packet_handler)

        if args.set_id:
            _set_id(packet_handler, args.from_id, args.to_id)

        if args.center is not None:
            _center(packet_handler, args.center, args.speed)
    finally:
        port_handler.closePort()


if __name__ == "__main__":
    main()
