"""Organic motion smoothing and soft compliance filters.

Provides per-servo second-order dynamics smoothing and software admittance
compliance.  Both filters are hardware-agnostic and work in mock and real
hardware modes alike.

References:
    - Second-order dynamics: https://www.youtube.com/watch?v=9dJb4kB8e4c
      (discrete implementation from the "Second Order Dynamics" article by
      Alexander Prishchepov / "The Book of Shaders" style filter).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------

PRESETS: dict[str, dict[str, float]] = {
    "raw": {
        "freq_hz": 0.0,
        "damping": 1.0,
        "response": 0.0,
    },
    "snappy": {
        "freq_hz": 4.0,
        "damping": 1.0,
        "response": 0.0,
    },
    "organic": {
        "freq_hz": 2.2,
        "damping": 0.82,
        "response": -0.2,
    },
}


def resolve_preset(preset_name: str, overrides: dict[str, Any] | None = None) -> dict[str, float]:
    """Return motion parameters for *preset_name*, optionally overridden.

    If *overrides* contains ``freq_hz``, ``damping``, or ``response`` keys
    with non-None values, they take precedence over the preset defaults.
    """
    base = PRESETS.get(preset_name, PRESETS["organic"]).copy()
    if overrides:
        for key in ("freq_hz", "damping", "response"):
            if key in overrides and overrides[key] is not None:
                base[key] = float(overrides[key])
    return base


# ---------------------------------------------------------------------------
# Second-order dynamics filter
# ---------------------------------------------------------------------------


class SecondOrderDynamics:
    """Stateful second-order dynamics filter for a single servo axis.

    Implements the discrete second-order dynamics filter described in:
        https://www.youtube.com/watch?v=9dJb4kB8e4c

    Parameters
    ----------
    freq_hz : float
        Natural frequency (f) in Hz.
    damping : float
        Damping ratio (ζ).  1.0 = critically damped (no overshoot),
        0.75–0.85 = subtle organic follow-through.
    response : float
        Initial response (r).  Negative values give subtle anticipation.
    """

    def __init__(self, freq_hz: float, damping: float, response: float = 0.0) -> None:
        self.freq_hz = freq_hz
        self.damping = damping
        self.response = response

        # Internal state: position (y) and velocity (yd)
        self._y: float = 0.0   # current position (output)
        self._yd: float = 0.0  # current velocity
        self._xp: float = 0.0  # previous target (for input velocity estimation)

        # Precompute coefficients
        if freq_hz > 0:
            self._k1 = damping / (math.pi * freq_hz)
            self._k2 = 1.0 / ((2.0 * math.pi * freq_hz) ** 2)
            self._k3 = response * damping / (2.0 * math.pi * freq_hz)
        else:
            self._k1 = 0.0
            self._k2 = 0.0
            self._k3 = 0.0

    def update(self, dt: float, target: float) -> float:
        """Advance the filter one tick and return the smoothed position.

        Implements the discrete second-order dynamics filter using
        semi-implicit Euler integration, as described in:
            https://www.youtube.com/watch?v=KPoeNZZ6H4s
            (t3ssel8r, "Giving Personality to Procedural Animations using Math")

        The filter state is (y, yd) — position and velocity.  The input
        velocity xd is estimated from the change in target between ticks.

        Parameters
        ----------
        dt : float
            Time step in seconds.
        target : float
            Desired target position (degrees).

        Returns
        -------
        float
            Smoothed position in degrees.
        """
        if self.freq_hz <= 0:
            # Raw pass-through
            self._y = target
            self._yd = 0.0
            self._xp = target
            return target

        # Estimate input velocity from target change
        xd = (target - self._xp) / dt if dt > 0 else 0.0
        self._xp = target

        # Clamp k2 for stability (prevents numerical explosion at large dt)
        k2_stable = max(
            self._k2,
            (dt * dt) / 2.0 + (dt * self._k1) / 2.0,
            dt * self._k1,
        )

        # Semi-implicit Euler integration:
        #   1. Update position using current velocity
        #   2. Update velocity using new position
        self._y = self._y + dt * self._yd
        self._yd = self._yd + dt * (target + self._k3 * xd - self._y - self._k1 * self._yd) / k2_stable

        return self._y

    def reset(self, current_deg: float) -> None:
        """Snap internal state to *current_deg* with zero velocity."""
        self._y = current_deg
        self._yd = 0.0
        self._xp = current_deg

    @property
    def position(self) -> float:
        return self._y


# ---------------------------------------------------------------------------
# Admittance compliance filter
# ---------------------------------------------------------------------------


class AdmittanceCompliance:
    """Software compliance filter that yields under external load.

    When the servo's reported load exceeds a deadband threshold, the filter
    accumulates a yield offset in the OPPOSITE direction of the motor's
    resisting load (the servo yields away from the push).  When load drops
    below the deadband, the offset decays exponentially back to zero
    (spring-back).

    Parameters
    ----------
    load_deadband_pct : float
        Load magnitude below which no yield occurs.
    yield_gain : float
        Degrees of yield per second per % excess load (time-based).
    max_yield_deg : float
        Clamp on the absolute yield offset.
    return_rate : float
        Exponential decay factor per tick when load is below deadband
        (e.g. 0.92 means the offset shrinks to 92% of its previous value
        per tick at 50 Hz).
    invert_load_sign : bool
        If True, invert the sign of the load before computing yield
        direction.  Useful if the hardware reports load with the opposite
        sign convention.
    """

    def __init__(
        self,
        load_deadband_pct: float = 18.0,
        yield_gain: float = 1.5,
        max_yield_deg: float = 25.0,
        return_rate: float = 0.92,
        invert_load_sign: bool = False,
    ) -> None:
        self.load_deadband_pct = load_deadband_pct
        self.yield_gain = yield_gain
        self.max_yield_deg = max_yield_deg
        self.return_rate = return_rate
        self.invert_load_sign = invert_load_sign
        self._yield_offset: float = 0.0

    def update(self, dt: float, load_pct: float) -> float:
        """Advance the compliance filter one tick.

        Parameters
        ----------
        dt : float
            Time step in seconds.
        load_pct : float
            Signed load percentage from the servo state.  Positive means
            the servo is being pushed in the positive direction.

        Returns
        -------
        float
            The current yield offset in degrees.
        """
        if self.invert_load_sign:
            load_pct = -load_pct

        abs_load = abs(load_pct)
        if abs_load > self.load_deadband_pct:
            excess = abs_load - self.load_deadband_pct
            # Yield in the OPPOSITE direction of the resisting load
            direction = -1.0 if load_pct > 0 else 1.0
            self._yield_offset += direction * excess * self.yield_gain * dt
            self._yield_offset = max(
                -self.max_yield_deg,
                min(self.max_yield_deg, self._yield_offset),
            )
        else:
            # Time-based decay: return_rate is per-tick at 50 Hz
            self._yield_offset *= self.return_rate ** (dt * 50.0)
            # Snap to zero when very small to avoid infinite tail
            if abs(self._yield_offset) < 0.01:
                self._yield_offset = 0.0

        return self._yield_offset

    def reset(self) -> None:
        """Zero the yield offset."""
        self._yield_offset = 0.0

    @property
    def yield_offset(self) -> float:
        return self._yield_offset


# ---------------------------------------------------------------------------
# Per-servo motion state (convenience container)
# ---------------------------------------------------------------------------


@dataclass
class ServoMotionState:
    """Bundles the motion filter and compliance filter for one servo."""

    motion: SecondOrderDynamics
    compliance: AdmittanceCompliance
    desired_deg: float = 0.0
    commanded_deg: float = 0.0
    yield_offset: float = 0.0
    commanded_speed: int = 0
