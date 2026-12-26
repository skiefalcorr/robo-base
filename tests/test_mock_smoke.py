"""Smoke test: verify ServoBusModule works in mock mode with motion smoothing."""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pi-node"))

from core.config import load_profile
from core.state_bus import StateBus
from modules.servo_bus import ServoBusModule


def test_mock_mode_smoke() -> None:
    """Verify ServoBusModule starts, runs, and responds in mock mode."""
    profile = load_profile(
        os.path.join(os.path.dirname(__file__), "..", "shared", "profiles", "pan_tilt_v1.yaml")
    )
    assert profile.modules.servo_bus.motion.preset == "organic"
    assert profile.modules.servo_bus.compliance.enabled is True

    state_bus = StateBus()
    servo_bus = ServoBusModule(profile, state_bus, mock=True)
    servo_bus.start()

    # Let it run for 0.5 seconds
    time.sleep(0.5)

    telemetry = servo_bus.get_telemetry()
    assert telemetry["status"] == "ok", f"Expected ok, got {telemetry}"
    assert "pan" in telemetry["servos"]
    assert "tilt" in telemetry["servos"]

    # Send a target command
    result = servo_bus.enqueue_targets({"pan": 30.0, "tilt": -10.0})
    assert result["clamped"] is False

    # Let the motion filter smooth toward the target
    time.sleep(1.0)

    telemetry = servo_bus.get_telemetry()
    pan = telemetry["servos"]["pan"]
    tilt = telemetry["servos"]["tilt"]

    # After 1 second with organic preset (f=2.2), the servo should be
    # moving toward the target.  commanded_deg may include compliance yield
    # offset, so we check that the actual position is in the right direction
    # and that commanded_deg is in a reasonable range around the target.
    assert pan["deg"] > 10.0, f"Pan not moving toward target: deg={pan['deg']}"
    assert tilt["deg"] < -2.0, f"Tilt not moving toward target: deg={tilt['deg']}"
    # commanded_deg should be within max_yield_deg (25) of the desired target
    assert abs(pan["target_deg"] - 30.0) < 30.0, f"Pan commanded_deg out of range: {pan['target_deg']}"
    assert abs(tilt["target_deg"] - (-10.0)) < 30.0, f"Tilt commanded_deg out of range: {tilt['target_deg']}"

    servo_bus.stop()
