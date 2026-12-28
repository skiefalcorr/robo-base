"""YAML profile loader and Pydantic config models."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Pydantic models for the hardware profile
# ---------------------------------------------------------------------------


class RobotConfig(BaseModel):
    name: str = "robot"
    type: str = "unknown"
    control_hz: int = 50
    telemetry_hz: int = 15
    watchdog_timeout_ms: int = 1000


class ServoConfig(BaseModel):
    id: int
    center_tick: int = 2048
    min_deg: float = -135.0
    max_deg: float = 135.0
    default_speed: int = 600
    max_temp_c: int = 65


class MotionConfig(BaseModel):
    """Second-order dynamics smoothing parameters.

    ``freq_hz``, ``damping``, and ``response`` are optional — when left as
    ``None``, the preset's built-in values are used.  Set them explicitly
    only to override individual preset parameters.
    """

    preset: str = "organic"  # organic | snappy | raw
    freq_hz: float | None = None
    damping: float | None = None
    response: float | None = None
    idle_breathing: bool = False


class ComplianceConfig(BaseModel):
    """Hardware RAM compliance + software admittance parameters."""

    enabled: bool = True
    p_gain: int = 14
    d_gain: int = 8
    torque_limit_pct: int = 45
    admittance_enabled: bool = True
    load_deadband_pct: float = 18.0
    yield_gain: float = 1.5
    max_yield_deg: float = 25.0
    return_rate: float = 0.92


class ServoBusConfig(BaseModel):
    enabled: bool = True
    port: str = "/dev/ttyUSB0"
    baudrate: int = 1000000
    motion: MotionConfig = Field(default_factory=MotionConfig)
    compliance: ComplianceConfig = Field(default_factory=ComplianceConfig)
    servos: dict[str, ServoConfig] = Field(default_factory=dict)


class CameraConfig(BaseModel):
    enabled: bool = True
    device: int = 0
    width: int = 1280
    height: int = 720
    fps: int = 30
    jpeg_quality: int = 80


class AudioInConfig(BaseModel):
    enabled: bool = True
    device: int | None = None
    sample_rate: int = 16000
    channels: int = 1


class SystemStatsConfig(BaseModel):
    enabled: bool = True


class ModulesConfig(BaseModel):
    system_stats: SystemStatsConfig = Field(default_factory=SystemStatsConfig)
    servo_bus: ServoBusConfig = Field(default_factory=ServoBusConfig)
    camera: CameraConfig = Field(default_factory=CameraConfig)
    audio_in: AudioInConfig = Field(default_factory=AudioInConfig)


class RobotProfile(BaseModel):
    robot: RobotConfig = Field(default_factory=RobotConfig)
    modules: ModulesConfig = Field(default_factory=ModulesConfig)


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------


def load_profile(path: str | Path) -> RobotProfile:
    """Load and validate a YAML hardware profile."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Profile file not found: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        raw: dict[str, Any] = yaml.safe_load(fh)
    return RobotProfile.model_validate(raw)


def profile_to_dict(profile: RobotProfile) -> dict[str, Any]:
    """Serialize the profile back to a plain dict (for manifest endpoint)."""
    return profile.model_dump(mode="json")
