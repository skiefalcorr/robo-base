"""Unit tests for pi-node/core/motion.py.

Tests SecondOrderDynamics convergence, overshoot behaviour, raw pass-through,
AdmittanceCompliance yield and spring-back, and E-STOP filter reset.
"""

from __future__ import annotations

import math
import os
import sys

import pytest

# Ensure pi-node is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pi-node"))

from core.motion import (
    AdmittanceCompliance,
    SecondOrderDynamics,
    resolve_preset,
)


# ---------------------------------------------------------------------------
# SecondOrderDynamics
# ---------------------------------------------------------------------------


class TestSecondOrderDynamics:
    """Tests for the second-order dynamics filter."""

    def test_raw_passthrough(self) -> None:
        """freq_hz=0 should pass the target through unchanged."""
        filt = SecondOrderDynamics(freq_hz=0.0, damping=1.0, response=0.0)
        assert filt.update(0.02, 45.0) == 45.0
        assert filt.update(0.02, -30.0) == -30.0
        assert filt.update(0.02, 0.0) == 0.0

    def test_convergence(self) -> None:
        """Filter should converge to the target within a reasonable time."""
        filt = SecondOrderDynamics(freq_hz=2.2, damping=0.82, response=-0.2)
        filt.reset(0.0)
        target = 90.0
        dt = 1.0 / 50.0  # 50 Hz

        # Run for 3 seconds (150 ticks)
        for _ in range(150):
            pos = filt.update(dt, target)

        # Should be very close to target
        assert abs(pos - target) < 0.5, f"Did not converge: pos={pos}, target={target}"

    def test_critical_damping_no_overshoot(self) -> None:
        """With damping=1.0, the filter should not overshoot the target."""
        filt = SecondOrderDynamics(freq_hz=4.0, damping=1.0, response=0.0)
        filt.reset(0.0)
        target = 60.0
        dt = 1.0 / 50.0

        max_pos = 0.0
        for _ in range(200):
            pos = filt.update(dt, target)
            max_pos = max(max_pos, pos)

        # Allow tiny numerical overshoot (< 0.5 deg)
        assert max_pos <= target + 0.5, f"Overshoot detected: max_pos={max_pos}, target={target}"

    def test_underdamped_overshoot(self) -> None:
        """With damping < 1.0, the filter should overshoot slightly."""
        filt = SecondOrderDynamics(freq_hz=2.2, damping=0.5, response=0.0)
        filt.reset(0.0)
        target = 60.0
        dt = 1.0 / 50.0

        max_pos = 0.0
        for _ in range(200):
            pos = filt.update(dt, target)
            max_pos = max(max_pos, pos)

        # Underdamped should overshoot
        assert max_pos > target, f"Expected overshoot but max_pos={max_pos}, target={target}"

    def test_reset_snaps_to_position(self) -> None:
        """reset() should snap the filter state to the given position."""
        filt = SecondOrderDynamics(freq_hz=2.2, damping=0.82, response=-0.2)
        # Move the filter somewhere
        for _ in range(50):
            filt.update(0.02, 90.0)

        # Reset to a new position
        filt.reset(-30.0)
        assert filt.position == -30.0

        # Next update with the same target should stay at -30
        pos = filt.update(0.02, -30.0)
        assert abs(pos - (-30.0)) < 0.1

    def test_step_response_monotonic_for_critical(self) -> None:
        """Critically damped filter should approach target monotonically."""
        filt = SecondOrderDynamics(freq_hz=4.0, damping=1.0, response=0.0)
        filt.reset(0.0)
        target = 50.0
        dt = 1.0 / 50.0

        prev_pos = 0.0
        for _ in range(100):
            pos = filt.update(dt, target)
            # Position should be non-decreasing (monotonic approach)
            assert pos >= prev_pos - 0.01, f"Non-monotonic: {prev_pos} -> {pos}"
            prev_pos = pos

    def test_stability_at_large_dt(self) -> None:
        """Filter should remain stable even at large dt (k2 clamping)."""
        filt = SecondOrderDynamics(freq_hz=2.2, damping=0.82, response=-0.2)
        filt.reset(0.0)
        target = 90.0

        # Very large dt (0.5 s) — should not blow up
        for _ in range(20):
            pos = filt.update(0.5, target)
            assert math.isfinite(pos), f"Filter diverged: pos={pos}"

    def test_organic_preset_convergence_time(self) -> None:
        """Organic preset (f=2.2, zeta=0.82) should settle in ~1.5s."""
        filt = SecondOrderDynamics(freq_hz=2.2, damping=0.82, response=-0.2)
        filt.reset(0.0)
        target = 90.0
        dt = 1.0 / 50.0

        # After 1.5 seconds (75 ticks), should be within 5% of target
        for _ in range(75):
            pos = filt.update(dt, target)

        assert abs(pos - target) < target * 0.05, (
            f"Not settled after 1.5s: pos={pos}, target={target}"
        )


# ---------------------------------------------------------------------------
# AdmittanceCompliance
# ---------------------------------------------------------------------------


class TestAdmittanceCompliance:
    """Tests for the software admittance compliance filter."""

    def test_no_yield_below_deadband(self) -> None:
        """Load below deadband should produce zero yield."""
        comp = AdmittanceCompliance(
            load_deadband_pct=18.0,
            yield_gain=1.5,
            max_yield_deg=25.0,
            return_rate=0.92,
        )
        for _ in range(50):
            offset = comp.update(0.02, 10.0)  # 10% < 18% deadband
        assert offset == 0.0

    def test_yield_above_deadband(self) -> None:
        """Load above deadband should accumulate yield in the OPPOSITE direction."""
        comp = AdmittanceCompliance(
            load_deadband_pct=18.0,
            yield_gain=1.5,
            max_yield_deg=25.0,
            return_rate=0.92,
        )
        # 50% load, 18% deadband → 32% excess → 32 * 1.5 * 0.02 = 0.96 deg
        # Positive load → yield in negative direction (opposite)
        offset = comp.update(0.02, 50.0)
        assert offset < 0.0, f"Expected negative yield (opposite of positive load), got {offset}"

    def test_yield_negative_direction(self) -> None:
        """Negative load should yield in the positive direction (opposite)."""
        comp = AdmittanceCompliance(
            load_deadband_pct=18.0,
            yield_gain=1.5,
            max_yield_deg=25.0,
            return_rate=0.92,
        )
        offset = comp.update(0.02, -50.0)
        assert offset > 0.0, f"Expected positive yield (opposite of negative load), got {offset}"

    def test_yield_clamped_to_max(self) -> None:
        """Yield offset should not exceed max_yield_deg."""
        comp = AdmittanceCompliance(
            load_deadband_pct=18.0,
            yield_gain=1.5,
            max_yield_deg=25.0,
            return_rate=0.92,
        )
        # Apply extreme load for many ticks
        for _ in range(100):
            offset = comp.update(0.02, 100.0)
        assert abs(offset) <= 25.0, f"Yield exceeded max: {offset}"

    def test_spring_back(self) -> None:
        """After load drops below deadband, yield should decay to zero."""
        comp = AdmittanceCompliance(
            load_deadband_pct=18.0,
            yield_gain=1.5,
            max_yield_deg=25.0,
            return_rate=0.92,
        )
        # Build up yield
        for _ in range(20):
            comp.update(0.02, 80.0)
        assert comp.yield_offset != 0.0

        # Now drop load to zero — should decay
        for _ in range(200):
            offset = comp.update(0.02, 0.0)

        assert abs(offset) < 0.01, f"Spring-back incomplete: offset={offset}"

    def test_reset(self) -> None:
        """reset() should zero the yield offset immediately."""
        comp = AdmittanceCompliance(
            load_deadband_pct=18.0,
            yield_gain=1.5,
            max_yield_deg=25.0,
            return_rate=0.92,
        )
        for _ in range(20):
            comp.update(0.02, 80.0)
        assert comp.yield_offset != 0.0

        comp.reset()
        assert comp.yield_offset == 0.0

    def test_dt_scaling(self) -> None:
        """Yield should scale with dt (time-based, not per-tick)."""
        comp = AdmittanceCompliance(
            load_deadband_pct=18.0,
            yield_gain=1.5,
            max_yield_deg=25.0,
            return_rate=0.92,
        )
        # One tick at dt=0.02 with 50% load: 32 * 1.5 * 0.02 = 0.96 deg
        offset_1 = comp.update(0.02, 50.0)

        comp.reset()
        # Two ticks at dt=0.01 should produce the same total yield
        comp.update(0.01, 50.0)
        offset_2 = comp.update(0.01, 50.0)

        assert abs(offset_1 - offset_2) < 0.01, (
            f"dt scaling mismatch: single tick={offset_1}, two half-ticks={offset_2}"
        )

    def test_invert_load_sign(self) -> None:
        """invert_load_sign=True should flip the yield direction."""
        comp = AdmittanceCompliance(
            load_deadband_pct=18.0,
            yield_gain=1.5,
            max_yield_deg=25.0,
            return_rate=0.92,
            invert_load_sign=True,
        )
        # Positive load with invert → treated as negative → yields positive
        offset = comp.update(0.02, 50.0)
        assert offset > 0.0, f"Expected positive yield with inverted sign, got {offset}"


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------


class TestPresets:
    """Tests for the preset resolution helper."""

    def test_raw_preset(self) -> None:
        params = resolve_preset("raw")
        assert params["freq_hz"] == 0.0

    def test_snappy_preset(self) -> None:
        params = resolve_preset("snappy")
        assert params["freq_hz"] == 4.0
        assert params["damping"] == 1.0
        assert params["response"] == 0.0

    def test_organic_preset(self) -> None:
        params = resolve_preset("organic")
        assert params["freq_hz"] == 2.2
        assert params["damping"] == 0.82
        assert params["response"] == -0.2

    def test_unknown_preset_falls_back_to_organic(self) -> None:
        params = resolve_preset("nonexistent")
        assert params["freq_hz"] == 2.2

    def test_overrides_take_precedence(self) -> None:
        params = resolve_preset("organic", {"freq_hz": 5.0, "damping": 0.9})
        assert params["freq_hz"] == 5.0
        assert params["damping"] == 0.9
        assert params["response"] == -0.2  # from preset

    def test_snappy_preset_no_overrides(self) -> None:
        """preset='snappy' with no overrides should use snappy defaults."""
        params = resolve_preset("snappy", {})
        assert params["freq_hz"] == 4.0
        assert params["damping"] == 1.0
        assert params["response"] == 0.0

    def test_raw_preset_no_overrides(self) -> None:
        """preset='raw' with no overrides should use raw defaults."""
        params = resolve_preset("raw", {})
        assert params["freq_hz"] == 0.0
        assert params["damping"] == 1.0
        assert params["response"] == 0.0

    def test_none_overrides_ignored(self) -> None:
        """None values in overrides should not clobber preset defaults."""
        params = resolve_preset("snappy", {"freq_hz": None, "damping": None, "response": None})
        # None values should be treated as "not provided" — preset defaults win
        assert params["freq_hz"] == 4.0
        assert params["damping"] == 1.0
        assert params["response"] == 0.0


# ---------------------------------------------------------------------------
# E-STOP filter reset integration
# ---------------------------------------------------------------------------


class TestEstopFilterReset:
    """Verify that resetting the motion filter after E-STOP holds position."""

    def test_filter_reset_holds_position(self) -> None:
        """After reset to current position, filter should not jump."""
        filt = SecondOrderDynamics(freq_hz=2.2, damping=0.82, response=-0.2)

        # Simulate moving to 45 degrees
        for _ in range(100):
            filt.update(0.02, 45.0)

        # E-STOP: reset to current position
        current_pos = filt.position
        filt.reset(current_pos)

        # Re-enable torque with same desired position
        for _ in range(10):
            pos = filt.update(0.02, current_pos)
            assert abs(pos - current_pos) < 0.1, (
                f"Filter jumped after reset: {pos} vs {current_pos}"
            )

    def test_compliance_reset_on_estop(self) -> None:
        """Compliance filter should reset to zero yield on E-STOP."""
        comp = AdmittanceCompliance(
            load_deadband_pct=18.0,
            yield_gain=1.5,
            max_yield_deg=25.0,
            return_rate=0.92,
        )
        # Build up yield
        for _ in range(20):
            comp.update(0.02, 80.0)
        assert comp.yield_offset != 0.0

        # E-STOP reset
        comp.reset()
        assert comp.yield_offset == 0.0
