# Phase 5 Implementation Plan: `audio_out` Module + `pc-brain` (Voice & LLM/VLM Orchestrator)

> **Instructions for AI Coding Agents (VS Code / Cline / Roo / Copilot):**
> Read `shared/protocol.md` and `plans/Robot_Platform_Agent_Blueprint.md` first.
> Execute Steps **5A**, **5B**, and **5C** sequentially, verifying exit criteria at the end of each step.

---

## Architecture Overview

```text
[Orange Pi 4 Pro: pi-node]                      [Windows PC: pc-brain]
  WS /ws/audio_in (16kHz PCM) ───────────────►  Echo Gate + Silero VAD (+ PTT / WakeWord)
                                                      │
                                                      ▼
                                                Faster-Whisper (STT)
                                                      │
  GET /api/v1/manifest        ───────────────►  Dynamic OpenAI Tool Registry (`pan_tilt__look_at`)
  GET /api/v1/camera/snapshot ───────────────►  Local LLM / VLM (OpenAI-compatible API)
  POST /api/v1/actions/*      ◄───────────────  Tool Executor (Move → Settle → Snapshot)
  WS /ws/telemetry            ───────────────►  Live State & Echo-Gate (`audio_out.playing`)
                                                      │
                                                      ▼
                                                Sentence-Buffered Streaming TTS (Silero / Piper)
                                                      │
  WS /ws/audio_out (PCM)      ◄───────────────  PCM Streamer + Barge-in / E-STOP `clear`
```

---

## Step 5A: Extend `shared/` & `pi-node/` (`audio_out` + `move_relative`)

### 1. Update `shared/protocol.md` & `shared/profiles/pan_tilt_v1.yaml`
* Add `audio_out` block to `shared/profiles/pan_tilt_v1.yaml`:
  ```yaml
  audio_out:
    enabled: true
    device: null
    sample_rate: 22050
    channels: 1
  ```
* Document **`WS /ws/audio_out`** (Client → Server) in `shared/protocol.md`:
  * Client sends a JSON header frame before streaming audio:
    `{"type": "audio_config", "sample_rate": 22050, "channels": 1, "format": "pcm_s16le"}`
  * Client sends raw binary `pcm_s16le` chunks.
  * Client may send `{"type": "clear"}` at any time to immediately flush the playback buffer and silence the speaker.
* Document `audio_out` telemetry in `WS /ws/telemetry`:
  ```json
  "audio_out": {
    "status": "ok",
    "playing": false,
    "buffered_ms": 0
  }
  ```
* Document the `move_relative` action on `pan_tilt` controller (`d_pan_deg`, `d_tilt_deg`, optional `speed`).

### 2. Implement `audio_out` in `pi-node/`
* Update `pi-node/core/config.py` with `AudioOutConfig` (`enabled`, `device`, `sample_rate`, `channels`).
* Create `pi-node/drivers/audio_out_base.py` (abstract interface: `connect()`, `disconnect()`, `write_pcm(pcm_bytes, sample_rate, channels)`, `clear()`, `is_playing()`, `buffered_ms()`).
* Create `pi-node/drivers/audio_out_mock.py`:
  * Simulates real-time playback drain based on byte count and `sample_rate` (so `playing` and `buffered_ms` behave realistically in `--mock` and in headless `pytest` without requiring an audio device).
  * Optional `--play-mock-audio` or env flag `PI_NODE_MOCK_PLAYBACK=1` to optionally output through PC speakers via `sounddevice` during manual dev testing.
* Create `pi-node/modules/audio_out.py` (`AudioOutModule(BaseModule)`):
  * Thread-safe bounded queue/ring-buffer for incoming PCM chunks.
  * `clear()` immediately empties the queue and silences the driver.
  * `get_telemetry()` returns `{"status": ..., "playing": bool, "buffered_ms": int}`.
* Expose **`WS /ws/audio_out`** in `pi-node/api/ws.py`:
  * Reject/close with code `1011` if `audio_out` is `None` or `status != "ok"`.
  * Handle text frames (`audio_config`, `clear`) and binary frames (PCM chunks).
* Hook `audio_out.clear()` into **`POST /api/v1/estop`** in `pi-node/api/rest.py` so E-STOP immediately silences the speaker.

### 3. Add `move_relative` to `PanTiltController`
* In `pi-node/controllers/pan_tilt.py`, add action `move_relative(d_pan_deg: float, d_tilt_deg: float, speed: int | None)`:
  * Reads current `pan` and `tilt` `deg` from `servo_bus.get_telemetry()` (falling back to `0.0` if unavailable).
  * Enqueues `{"pan": cur_pan + d_pan_deg, "tilt": cur_tilt + d_tilt_deg}` via `servo_bus.enqueue_targets(...)` (which enforces YAML soft limits).
  * Expose `move_relative` in `get_action_schemas()`.

### 4. Add Integration Tests (`tests/test_audio_out.py`)
* Verify `WS /ws/audio_out` accepts `audio_config` + binary PCM chunks and updates `modules.audio_out.playing` / `buffered_ms` in `/ws/telemetry`.
* Verify `{"type": "clear"}` and `POST /api/v1/estop` immediately flush `buffered_ms` to `0` and set `playing: false`.
* Verify `POST /api/v1/actions/pan_tilt/move_relative` adjusts angles relative to current position and respects soft limits.

---

## Step 5B: Build `pc-brain/` (PC-Side Voice & LLM/VLM Orchestrator)

Create a new standalone Python package at `pc-brain/` in the monorepo root:

```text
pc-brain/
├── main.py                  # Entrypoint: CLI args (--config, --mode ptt|vad|text, --mock-tts)
├── config.yaml              # All endpoints, model names, VAD/STT/TTS settings (zero hardcoding)
├── requirements.txt
├── core/
│   ├── config.py            # Pydantic config loader
│   ├── pi_client.py         # Async client for pi-node (REST + /ws/telemetry + /ws/audio_in + /ws/audio_out)
│   └── tool_bridge.py       # Converts /api/v1/manifest → OpenAI tools (`ctrl__action`) + Move→Settle→Snapshot
├── voice/
│   ├── echo_gate.py         # Half-duplex echo suppression using `audio_out.playing` + 400 ms tail
│   ├── vad.py               # Silero VAD speech segmenter (16 kHz int16 PCM → utterance bytes)
│   ├── stt.py               # Faster-Whisper wrapper (lazy-loaded, configurable device/compute_type)
│   └── tts.py               # Pluggable TTS interface: MockTTS (tone/silence), PiperTTS, SileroTTS
└── agent/
    ├── llm_loop.py          # OpenAI-compatible streaming chat + tool-calling loop + sentence splitter
    └── prompts.py           # System prompt template + live telemetry state injection
```

### Key Implementation Rules for `pc-brain/`

1. **Tool Naming & Dynamic Discovery (`core/tool_bridge.py`):**
   * On startup, fetch `GET /api/v1/manifest`.
   * Convert every `controllers[].actions[]` entry into an OpenAI tool named **`{controller}__{action}`** (double underscore, **never** a dot `.`, to stay compatible with strict local llama.cpp / Ollama / vLLM tool-name regexes).
   * Add one built-in vision tool: `camera__capture_snapshot` (fetches `GET /api/v1/camera/snapshot?format=base64`).
   * **Move → Settle → Snapshot:** When executing `pan_tilt__look_at`, `pan_tilt__move_relative`, or `pan_tilt__center`:
     1. Call `POST /api/v1/actions/pan_tilt/{action}` with `{"source": "llm", "params": ...}`.
     2. If HTTP `403` (authority is `manual`) or `409` (E-STOP / `locked`), return `{"ok": false, "error": "Control is currently locked or in manual mode by operator"}` to the LLM without crashing.
     3. Wait using `/ws/telemetry` until all commanded servos are within `2.0°` of `target_deg` (or `1.5 s` timeout), then sleep `0.15 s` for camera motion-blur settle.
     4. Return final angles; if `llm.vision_enabled` is `true`, also fetch `/api/v1/camera/snapshot?format=base64` and attach the fresh image to the follow-up message.

2. **Half-Duplex Echo Gating (`voice/echo_gate.py`):**
   * Track `audio_out.playing` from `/ws/telemetry`.
   * While `playing == True`, **and** for `echo_tail_ms` (default `400 ms`) after `playing` flips to `False`, drop incoming PCM chunks from `/ws/audio_in` so the robot never transcribes its own voice.
   * When `estop` flips to `True` in telemetry, immediately cancel any in-progress LLM stream / TTS playback and send `{"type": "clear"}` to `/ws/audio_out`.

3. **Activation Modes (`main.py`):**
   * `--mode text`: Terminal text chat (skips mic/STT, still runs LLM + tools + optional TTS) — best for testing tool calling and vision first.
   * `--mode ptt`: Push-to-Talk (press Enter or Space in terminal to start/stop recording an utterance from `/ws/audio_in`).
   * `--mode vad`: Hands-free Silero VAD listening continuously on `/ws/audio_in` (gated by `EchoGate`).

4. **Streaming LLM → Sentence-Buffered TTS (`agent/llm_loop.py` + `voice/tts.py`):**
   * Use the official `openai` Python SDK with `base_url` from `config.yaml` (e.g., `http://localhost:11434/v1` for Ollama or `http://localhost:8080/v1` for llama-server).
   * Inject a compact 1-line live state block into the system prompt on every turn (current `pan_deg`, `tilt_deg`, limits, `authority`, `estop`, servo temps).
   * Stream assistant text tokens into a sentence buffer splitting on `[.!?]\s+` or `\n`. Push each complete sentence immediately to an async TTS queue → synthesize PCM → stream binary chunks to `WS /ws/audio_out`.
   * Always include a `MockTTS` backend (generates a short gentle beep or silent PCM of proportional length) so the entire pipeline can be tested without downloading heavy TTS weights.

5. **Starter `pc-brain/config.yaml`:**
   ```yaml
   pi_node:
     host: "localhost:8000"

   llm:
     base_url: "http://localhost:11434/v1"
     api_key: "local"
     model: "qwen2.5:7b"
     vision_enabled: false
     max_history_turns: 10
     temperature: 0.4

   voice:
     mode: "text"              # text | ptt | vad
     echo_tail_ms: 400
     vad_threshold: 0.5
     min_silence_ms: 600
     stt_model: "small"        # faster-whisper model
     stt_device: "auto"        # auto | cuda | cpu
     stt_language: "ru"
     tts_backend: "mock"       # mock | piper | silero
     tts_sample_rate: 22050
   ```

---

## Step 5C: Small `pc-dash` Polish (Optional)

* Update `pc-dash/src/types/protocol.ts` to include `audio_out?: AudioOutTelemetry` in `TelemetrySnapshot`.
* In `MicPanel.tsx`, show a compact **`SPEAKING`** badge when `telemetry.modules.audio_out?.playing` is `true`.

---

## Exit Criteria (Verify Before Finishing)

1. `pytest` passes all existing tests plus the new `tests/test_audio_out.py` (`WS /ws/audio_out`, `clear`, E-STOP silence, `move_relative`).
2. Start `pi-node` in `--mock` mode (`python main.py --profile ../shared/profiles/pan_tilt_v1.yaml --mock`).
3. Run `pc-brain` in `--mode text` pointing at a local OpenAI-compatible server (or unit-test with a mocked LLM response):
   * Verify `pc-brain` loads tools from `/api/v1/manifest` using `pan_tilt__*` names.
   * When `authority` is `manual`, verify tool calls gracefully report locked/manual status to the LLM.
   * When `authority` is switched to `llm`, verify `pan_tilt__look_at` and `pan_tilt__move_relative` move the mock servos, wait for settle, and stream TTS PCM chunks to `WS /ws/audio_out` (with `audio_out.playing` toggling `true` → `false`).
   * Verify triggering E-STOP immediately stops TTS playback and flushes `buffered_ms` to `0`.