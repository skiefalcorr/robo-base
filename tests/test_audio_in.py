"""Integration tests for WS /ws/audio_in — live PCM audio streaming."""

from __future__ import annotations

import asyncio
import json

import pytest
import websockets


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _connect_audio(ws_url: str) -> websockets.WebSocketClientProtocol:
    return await websockets.connect(f"{ws_url}/ws/audio_in")


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_audio_in_metadata_header(ws_url: str) -> None:
    """First frame must be a JSON audio_config header."""
    async with await _connect_audio(ws_url) as ws:
        raw = await asyncio.wait_for(ws.recv(), timeout=5)
        assert isinstance(raw, str), f"Expected text frame, got {type(raw)}"
        cfg = json.loads(raw)
        assert cfg["type"] == "audio_config"
        assert cfg["format"] == "pcm_s16le"
        assert cfg["sample_rate"] == 16000
        assert cfg["channels"] == 1
        assert cfg["chunk_samples"] == 1024


@pytest.mark.asyncio
async def test_audio_in_pcm_chunks(ws_url: str) -> None:
    """Subsequent frames must be binary PCM chunks of the expected size."""
    async with await _connect_audio(ws_url) as ws:
        # Consume metadata header
        meta_raw = await asyncio.wait_for(ws.recv(), timeout=5)
        cfg = json.loads(meta_raw)
        expected_bytes = cfg["chunk_samples"] * cfg["channels"] * 2

        # Read 5 PCM chunks
        for i in range(5):
            chunk = await asyncio.wait_for(ws.recv(), timeout=5)
            assert isinstance(chunk, bytes), f"Chunk {i}: expected bytes, got {type(chunk)}"
            assert len(chunk) == expected_bytes, (
                f"Chunk {i}: expected {expected_bytes} bytes, got {len(chunk)}"
            )


@pytest.mark.asyncio
async def test_audio_in_pcm_content_nonzero(ws_url: str) -> None:
    """PCM data should contain non-trivial signal (not all zeros)."""
    import numpy as np

    async with await _connect_audio(ws_url) as ws:
        await asyncio.wait_for(ws.recv(), timeout=5)  # metadata

        # Collect a few chunks and verify the signal has energy
        chunks: list[bytes] = []
        for _ in range(10):
            chunk = await asyncio.wait_for(ws.recv(), timeout=5)
            chunks.append(chunk)

        pcm = np.frombuffer(b"".join(chunks), dtype=np.int16)
        assert pcm.size > 0
        # At least some samples should be non-zero
        assert np.count_nonzero(pcm) > pcm.size * 0.5, "PCM signal is mostly zeros"
        # Peak should be well below clipping (mock generates ~-20 dBFS ping)
        peak = np.max(np.abs(pcm.astype(np.float64))) / 32768.0
        assert peak < 0.9, f"Unexpected clipping: peak={peak:.3f}"


@pytest.mark.asyncio
async def test_audio_in_telemetry_matches_stream(ws_url: str) -> None:
    """Telemetry rms_db should be in a reasonable range for the mock signal."""
    import httpx

    async with httpx.AsyncClient(base_url=ws_url.replace("ws://", "http://")) as client:
        resp = await client.get("/api/v1/manifest", timeout=5)
        assert resp.status_code == 200

    # Connect to telemetry WS and check audio_in module
    async with websockets.connect(f"{ws_url}/ws/telemetry") as ws:
        raw = await asyncio.wait_for(ws.recv(), timeout=5)
        data = json.loads(raw)
        audio = data["modules"]["audio_in"]
        assert audio["status"] == "ok"
        assert "rms_db" in audio
        assert "peak" in audio
        assert "clipping" in audio
        # Mock signal: ambient noise + ping → rms_db should be between -60 and -10
        assert -60.0 <= audio["rms_db"] <= -10.0, f"Unexpected rms_db: {audio['rms_db']}"
        assert 0.0 <= audio["peak"] <= 1.0
        assert audio["clipping"] is False
