"""Integration tests for WS /ws/telemetry and /ws/control."""

from __future__ import annotations

import asyncio
import json

import pytest
import websockets


# ---------------------------------------------------------------------------
# /ws/telemetry
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_telemetry_snapshot(ws_url: str) -> None:
    """Telemetry WS should push snapshots with expected top-level fields."""
    async with websockets.connect(f"{ws_url}/ws/telemetry") as ws:
        raw = await asyncio.wait_for(ws.recv(), timeout=5)
        data = json.loads(raw)

        assert "ts" in data
        assert "authority" in data
        assert "estop" in data
        assert "modules" in data
        assert isinstance(data["modules"], dict)


@pytest.mark.asyncio
async def test_telemetry_modules_present(ws_url: str) -> None:
    """All enabled modules should appear in the telemetry snapshot."""
    async with websockets.connect(f"{ws_url}/ws/telemetry") as ws:
        raw = await asyncio.wait_for(ws.recv(), timeout=5)
        data = json.loads(raw)

        modules = data["modules"]
        for expected in ("system_stats", "servo_bus", "camera", "audio_in"):
            assert expected in modules, f"Module '{expected}' missing from telemetry"
            assert "status" in modules[expected]


@pytest.mark.asyncio
async def test_telemetry_multiple_messages(ws_url: str) -> None:
    """Should receive multiple telemetry messages at ~telemetry_hz."""
    async with websockets.connect(f"{ws_url}/ws/telemetry") as ws:
        count = 0
        for _ in range(3):
            raw = await asyncio.wait_for(ws.recv(), timeout=5)
            data = json.loads(raw)
            assert "ts" in data
            count += 1
        assert count == 3


# ---------------------------------------------------------------------------
# /ws/control
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_control_set_pose(ws_url: str) -> None:
    """set_pose should be accepted and return ok."""
    async with websockets.connect(f"{ws_url}/ws/control") as ws:
        await ws.send(json.dumps({
            "type": "set_pose",
            "pan_deg": 45.0,
            "tilt_deg": -20.0,
            "speed": 800,
        }))
        resp = await asyncio.wait_for(ws.recv(), timeout=5)
        data = json.loads(resp)
        assert data.get("ok") is True


@pytest.mark.asyncio
async def test_control_set_torque(ws_url: str) -> None:
    """set_torque should be accepted and return ok."""
    async with websockets.connect(f"{ws_url}/ws/control") as ws:
        await ws.send(json.dumps({
            "type": "set_torque",
            "servo": "pan",
            "enabled": False,
        }))
        resp = await asyncio.wait_for(ws.recv(), timeout=5)
        data = json.loads(resp)
        assert data.get("ok") is True


@pytest.mark.asyncio
async def test_control_heartbeat(ws_url: str) -> None:
    """Heartbeat should be silently accepted (no error response)."""
    async with websockets.connect(f"{ws_url}/ws/control") as ws:
        await ws.send(json.dumps({"type": "heartbeat"}))
        # Heartbeat is consumed silently — send a follow-up command to verify
        # the connection is still alive
        await ws.send(json.dumps({
            "type": "set_pose",
            "pan_deg": 0.0,
            "tilt_deg": 0.0,
        }))
        resp = await asyncio.wait_for(ws.recv(), timeout=5)
        data = json.loads(resp)
        assert data.get("ok") is True


@pytest.mark.asyncio
async def test_control_unknown_type(ws_url: str) -> None:
    """Unknown message type should return an error."""
    async with websockets.connect(f"{ws_url}/ws/control") as ws:
        await ws.send(json.dumps({"type": "nonexistent_command"}))
        resp = await asyncio.wait_for(ws.recv(), timeout=5)
        data = json.loads(resp)
        assert "error" in data


@pytest.mark.asyncio
async def test_control_invalid_json(ws_url: str) -> None:
    """Invalid JSON should return an error."""
    async with websockets.connect(f"{ws_url}/ws/control") as ws:
        await ws.send("not valid json {{{")
        resp = await asyncio.wait_for(ws.recv(), timeout=5)
        data = json.loads(resp)
        assert "error" in data
