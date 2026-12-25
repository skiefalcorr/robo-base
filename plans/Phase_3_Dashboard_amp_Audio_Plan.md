# Phase 3 Implementation Plan: Live Audio Stream + `pc-dash` Dashboard

> **Instructions for AI Coding Agents (VS Code / Cline / Roo / Copilot):**
> Read `shared/protocol.md` and `Robot_Platform_Agent_Blueprint.md` first.
> Execute Steps **3A**, **3B**, and **3C** sequentially, verifying all exit criteria at the end.

---

## Step 3A: Add Live PCM Audio Streaming (`shared/` + `pi-node/`)

Extend the protocol and `pi-node` to support on-demand live mic listening without breaking existing telemetry or REST routes:

1. **Update `shared/protocol.md`:**
   - Document a new WebSocket endpoint: `WS /ws/audio_in` (Server → Client).
   - On connect, the server sends one JSON metadata header frame:
     `{"type": "audio_config", "sample_rate": 16000, "channels": 1, "format": "pcm_s16le", "chunk_samples": 1024}`
   - Subsequent frames are raw binary `pcm_s16le` (little-endian signed 16-bit PCM) audio chunks (~64 ms per chunk at 16 kHz).
   - Streaming is on-demand: chunks are only pushed while at least one client is connected to `/ws/audio_in`.

2. **Update `pi-node/drivers/audio_mock.py` & `pi-node/modules/audio_in.py`:**
   - Make `MockAudioDriver` generate real `np.int16` PCM chunks (1024 samples at `sample_rate`) containing gentle low-volume ambient noise plus a soft periodic ping tone (e.g., 440 Hz fade-in/out every 2 seconds at ~-20 dBFS so it is pleasant to test on headphones).
   - Compute `rms_db`, `peak`, and `clipping` directly from the generated PCM chunk so the VU meter and live audio match.
   - Add a thread-safe subscriber queue mechanism in `AudioInModule` (`subscribe()` / `unsubscribe()`) with bounded queues (drop oldest chunk if a slow client lags — never block the capture thread).
   - Expose `WS /ws/audio_in` in `pi-node/api/ws.py` (gracefully close with code `1011` / error JSON if `audio_in` is disabled or in error state).

---

## Step 3B: Scaffold `pc-dash/` Core & Transport Layer

Scaffold `pc-dash/` using **Vite + React + TypeScript + Tailwind CSS + `zustand` + `lucide-react`**.
Do **not** install heavy charting libraries — build a tiny custom `<Sparkline />` SVG component instead.

### Target Directory Layout

- `pc-dash/src/types/protocol.ts` — Strict TS interfaces matching `shared/protocol.md`
- `pc-dash/src/store/robotStore.ts` — Zustand store: connection, manifest, live telemetry, 60s history, event log
- `pc-dash/src/api/rest.ts` — Typed fetch helpers (`manifest`, `actions`, `authority`, `estop`, `snapshot`)
- `pc-dash/src/api/useRobotLink.ts` — Auto-reconnecting WS (`/ws/telemetry` + `/ws/control`), 300 ms heartbeat, throttled pose sender
- `pc-dash/src/api/useAudioListener.ts` — On-demand WS (`/ws/audio_in`) + Web Audio API PCM player + 5s WAV test recorder
- `pc-dash/src/components/TopBar.tsx` — Host bar, ping, Authority switch, E-STOP
- `pc-dash/src/components/Sparkline.tsx` — Lightweight 60-point SVG sparkline
- `pc-dash/src/components/StatusBadge.tsx` — `ok` / `error` / `disabled` indicator
- `pc-dash/src/panels/VisionPanel.tsx` — MJPEG + HUD + 2D aim pad / WASD + Center/Sweep
- `pc-dash/src/panels/ServoPanel.tsx` — Dynamic STS3215 cards from manifest
- `pc-dash/src/panels/PiHealthPanel.tsx` — CPU, RAM, SoC temp, Wi-Fi RSSI, uptime + sparklines
- `pc-dash/src/panels/MicPanel.tsx` — VU meter, peak hold, clipping, Listen toggle, 5s WAV recorder
- `pc-dash/src/panels/LogAndActionsPanel.tsx` — Event log + auto-generated Action Tester
- `pc-dash/src/App.tsx` — Main layout

### Transport & Safety Requirements (`api/` + `store/`)

- **Persistent Host:** Store `host:port` in `localStorage` (default: `localhost:8000`). Support connecting/disconnecting cleanly.
- **State Isolation:** Subscribe each panel to its own Zustand slice so 15 Hz telemetry updates do not re-render the video `<img>` element.
- **Heartbeat & Staleness:** Once `/ws/control` is open, send `{"type": "heartbeat", "ts": Date.now() / 1000}` every **300 ms**. Track round-trip latency and mark connection as `stale` if no telemetry arrives for >1.5 s.
- **Throttled Pose Control:** Throttle outgoing `set_pose` WS messages to max **20 Hz** (every 50 ms) while dragging sliders or holding WASD, always flushing the final target value on release.
- **Global E-STOP Hotkey:** Bind `Spacebar` to trigger `POST /api/v1/estop` globally, **ignoring** keystrokes when focus is inside `<input>`, `<textarea>`, or `<select>`. Exiting `locked` / E-STOP requires clicking an explicit `Unlock → Manual` button.
- **On-Demand Audio Playback (`useAudioListener.ts`):**
  - Off by default. Toggling **Listen ON** creates/resumes a Web Audio `AudioContext`, opens `WS /ws/audio_in` (`binaryType = "arraybuffer"`), converts incoming `Int16Array` → `Float32Array` (`sample / 32768`), and schedules gapless playback via `AudioBufferSourceNode` with a ~100 ms jitter buffer and a `GainNode` volume slider (0–100%).
  - Toggling **Listen OFF** (or unmounting) closes `/ws/audio_in` cleanly.
  - Include a **Record 5s WAV** button that captures 5 seconds of incoming PCM chunks, prepends a standard 44-byte RIFF/WAV header in the browser, and triggers a `.wav` download for quick mic verification.

---

## Step 3C: Build Dashboard Panels (Dark Engineering Theme)

Design a clean, dense, dark-mode desktop layout (`bg-slate-950` / `bg-slate-900` cards) that fits on a 1080p screen without cluttered scrolling, dynamically driven by `GET /api/v1/manifest`:

1. **`TopBar.tsx` (Sticky):**
   - `host:port` input + Connect/Disconnect button.
   - Connection badge (`Connected` / `Reconnecting` / `Disconnected`) + telemetry rate / ping readout.
   - **Authority Switch:** segmented control for `Manual` | `LLM` | `Locked` (visually highlight when `LLM` is active or `Locked`).
   - Prominent red **E-STOP (`SPACE`)** button.

2. **`VisionPanel.tsx` (Left column, primary focus):**
   - Live MJPEG stream (`http://{host}/api/v1/camera/stream?t={reconnectTimestamp}` — append cache-buster on reconnect so the browser never stalls on a dead stream).
   - Graceful fallback banner if `modules.camera.status !== "ok"`.
   - Top-left HUD badge: resolution & live FPS.
   - Bottom toolbar: **Snapshot** button (downloads JPEG from `/api/v1/camera/snapshot`), **Center** and **Sweep** quick buttons (calling `/api/v1/actions/pan_tilt/*`), and a toggleable **WASD / Arrow Keys** jog mode + interactive 2D click/drag aim pad mapped to `pan` (`min_deg..max_deg`) and `tilt` (`min_deg..max_deg`).

3. **`ServoPanel.tsx` (Right column, upper):**
   - Dynamically iterate over `manifest.modules.servo_bus.servos` (zero hardcoded `"pan"`/`"tilt"` UI assumptions so future rover/quadruped servos render automatically).
   - Shared speed slider (`100..1023`, default from profile).
   - Per-servo card: name & ID, angle slider bounded to `[min_deg, max_deg]`, live `deg` vs `target_deg` readout, voltage (`V`), load progress bar (`%`), temperature badge (green `<55 °C`, amber `55–64 °C`, red `≥65 °C`), and a **Torque** toggle switch (`set_torque`).
   - Disable sliders when `estop` is true or `authority === "locked"`.

4. **`PiHealthPanel.tsx` & `MicPanel.tsx` (Right column, lower — 2 compact side-by-side cards):**
   - **Pi Health:** CPU %, RAM %, SoC temp °C, Wi-Fi RSSI dBm, formatted uptime, plus 60-second `<Sparkline />` graphs for CPU and SoC temp.
   - **Mic Monitor:** Live horizontal VU meter mapped from `rms_db` (`-60 dB` to `0 dB`), peak hold marker, `CLIP` red badge, **Listen** toggle, volume slider, live mini waveform canvas (while listening), and **Record 5s WAV** button.

5. **`LogAndActionsPanel.tsx` (Bottom collapsible drawer):**
   - Tab 1 — **Event Log:** Timestamped scrollable feed of connection events, manual/LLM actions, E-STOP triggers, and module errors (`[MANUAL]`, `[LLM]`, `[SYS]`, `[ERR]`).
   - Tab 2 — **Action Tester:** Auto-generated form built from `manifest.controllers[].actions[]` JSON schemas so any controller action can be tested with `source: "manual"` or `source: "llm"` (verifying `403` rejection when authority is `manual`).

---

## Exit Criteria (Verify Before Finishing)

1. Start `pi-node` with `python main.py --profile ../shared/profiles/pan_tilt_v1.yaml --mock`.
2. Run `npm run build` inside `pc-dash/` — must compile with zero TypeScript errors.
3. Run `npm run dev` and verify against the mock server:
   - Manifest loads dynamically; all 5 panels populate with live telemetry and zero console errors.
   - Moving sliders, 2D aim pad, and WASD smoothly updates mock servo angles within YAML soft limits.
   - Toggling **Listen** plays the mock audio ping smoothly without clicks/stuttering, volume slider works, and **Record 5s WAV** downloads a playable `.wav` file.
   - Pressing `Spacebar` triggers E-STOP, locks controls, disables torque, and stops an active sweep; clicking `Unlock → Manual` restores control.
   - Stopping and restarting `pi-node` causes `pc-dash` to auto-reconnect and resume both telemetry and the MJPEG stream.