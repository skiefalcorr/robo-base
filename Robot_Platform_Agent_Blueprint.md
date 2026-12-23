# Modular Robot Platform — Agent Blueprint & Architecture Spec

> **Instructions for AI Coding Agents (VS Code / Cline / Roo / Copilot):**
> Read this entire document before creating files. Follow the **Engineering Guardrails** strictly and execute the **Phased Build Plan** one phase at a time, verifying each phase's exit criteria before moving to the next.

---

## 1. Project Vision & Long-Term Roadmap

This repository is a **modular robotics platform** split into two independent applications communicating over Wi-Fi:
1. **`pi-node` (Edge Controller):** Runs on an **Orange Pi 4 Pro** (Ubuntu Server). Handles low-level hardware I/O, safety watchdogs, telemetry, video/audio capture, and exposes a unified REST + WebSocket API for both the PC dashboard and local LLM/VLM agents.
2. **`pc-dash` (Control Center):** Runs on a **Windows PC**. Provides a real-time monitoring dashboard, manual control interface, E-STOP, and acts as the host environment for future high-level AI (local LLM/VLM, Faster-Whisper STT, TTS).

### Evolutionary Roadmap (Design for Modularity from Day 1)
The architecture **must** remain hardware-agnostic via YAML profiles and a plugin-based module system so the codebase scales without rewrites:

| Milestone | Hardware Modules | Controllers | Safety Rules |
| :--- | :--- | :--- | :--- |
| **v1 (Current): Pan-Tilt Tower** | `system_stats`, `servo_bus` (2× STS3215), `camera` (USB UVC), `audio_in` (Mic) | `pan_tilt` (`look_at`, `center`, `sweep`) | Soft pan/tilt angle bounds, over-temp/load alerts, comms watchdog |
| **v2 (Planned): Wheeled Rover** | + `laser_tof`, `imu_gyro`, `audio_out` (speaker), `drive_esc` | + `diff_drive` (`set_velocity`, `stop_on_obstacle`) | + ToF collision cutoff, comms-loss stop |
| **v3 (Planned): DIY Robot Dog** | `servo_bus` (12+ IDs), `imu_gyro`, `camera`, `audio_in/out`, `battery_bms` | `quadruped_locomotion` (IK / ONNX RL policy loop) | + Tilt-angle fall cutoff, safe sit-down failsafe |

---

## 2. Target Hardware (v1)

* **Edge Computer:** Orange Pi 4 Pro (Allwinner A733, 4 GB RAM, Ubuntu Server, Wi-Fi 6).
* **Actuators:** 2× **Feetech STS3215-12V** serial bus servos connected via USB-to-TTL serial bus adapter (`/dev/ttyUSB0` or `/dev/ttyACM0`, baudrate `1000000`, half-duplex).
  * `ID 1`: Pan (base rotation)
  * `ID 2`: Tilt (camera pitch)
  * Position range: `0..4095` ticks (`2048` = center, $360^\circ / 4096 \approx 0.0879^\circ$ per tick).
* **Camera:** `IMX335 5MP USB Camera (B)` (standard V4L2 UVC device, `/dev/video0`).
* **Microphone:** USB / ALSA audio input device.
* **Host Machine:** Windows PC (runs `pc-dash`, VS Code, and local LLM/VLM).

---

## 3. Monorepo Structure

Scaffold the workspace with this exact layout:

```text
robot-platform/
├── PROJECT_BLUEPRINT.md         # This file
├── shared/
│   ├── protocol.md              # Frozen REST + WS + LLM tool schemas (source of truth)
│   └── profiles/
│       └── pan_tilt_v1.yaml     # Active hardware profile for v1
├── pi-node/                     # Python 3.11+ (FastAPI + Uvicorn + Pydantic v2)
│   ├── main.py                  # Entrypoint: supports --profile and --mock flags
│   ├── requirements.txt
│   ├── core/
│   │   ├── base_module.py       # Abstract BaseModule plugin contract
│   │   ├── config.py            # YAML profile loader & Pydantic config models
│   │   ├── state_bus.py         # Thread-safe telemetry & authority state store
│   │   └── watchdog.py          # Comms & safety watchdog
│   ├── drivers/
│   │   ├── servo_base.py        # Abstract ServoDriver interface
│   │   ├── servo_mock.py        # Smooth simulated STS3215 driver (for Windows dev)
│   │   ├── servo_sts3215.py     # Real Feetech STS3215 driver
│   │   ├── camera_mock.py       # Synthetic test-pattern frame generator
│   │   ├── camera_uvc.py        # Real OpenCV V4L2 UVC camera driver
│   │   ├── audio_mock.py        # Simulated mic RMS/peak generator
│   │   └── audio_alsa.py        # Real sounddevice/PortAudio mic monitor
│   ├── modules/
│   │   ├── system_stats.py      # CPU, RAM, SoC temp, Wi-Fi RSSI, disk
│   │   ├── servo_bus.py         # Dedicated single-writer 50 Hz servo loop
│   │   ├── camera.py            # MJPEG stream + snapshot buffer
│   │   └── audio_in.py          # Live RMS/dB/clipping telemetry
│   ├── controllers/
│   │   └── pan_tilt.py          # High-level actions: look_at, center, sweep, set_torque
│   └── api/
│       ├── rest.py              # /manifest, /actions, /camera/snapshot, /camera/stream, /estop
│       └── ws.py                # /ws/telemetry, /ws/control
└── pc-dash/                     # React + TypeScript + Vite + Tailwind CSS
    ├── package.json
    ├── vite.config.ts
    └── src/
        ├── api/                 # Typed REST + WebSocket client & auto-reconnect hook
        ├── types/               # TypeScript interfaces matching shared/protocol.md
        ├── components/          # Header bar, E-STOP, Authority toggle, Sparklines
        ├── panels/              # VisionPanel, ServoPanel, PiHealthPanel, MicPanel, LogPanel
        └── App.tsx
```

---

## 4. Engineering Guardrails (Non-Negotiable)

1. **Single-Writer Serial Bus:** HTTP/WebSocket routes must **never** write directly to the serial port. All STS3215 reads/writes must happen inside a single dedicated background loop (`modules/servo_bus.py`, running at 50 Hz) via thread-safe command queues and state snapshots.
2. **Mock Mode First (`--mock`):** `pi-node` must run cleanly on Windows without any physical hardware attached (`python main.py --profile ../shared/profiles/pan_tilt_v1.yaml --mock`). Mock drivers must simulate realistic telemetry (moving servo angles, fluctuating CPU/temp, animated test-pattern video, mic VU levels).
3. **Server-Side Soft Limits:** Min/max angle/tick limits live in `pan_tilt_v1.yaml` and **must** be clamped inside `pi-node` before any serial write. Never rely solely on frontend slider limits.
4. **Graceful Degradation:** If a camera is unplugged or a servo fails to respond, that module reports `"status": "error"` with a human-readable `error` string in telemetry. The server must never crash.
5. **Zero Hardcoded Paths or IPs:** Serial ports, video devices, baudrates, servo IDs, and Pi host/port must come from YAML config, CLI args, or environment variables.
6. **Control Authority & E-STOP:** Maintain an explicit control mode: `"manual" | "llm" | "locked"`.
   * In `"manual"` mode, `/api/v1/actions/*` calls with `source: "llm"` are rejected (`403 Forbidden`).
   * `POST /api/v1/estop` immediately disables torque on all servos, sets mode to `"locked"`, and overrides all active commands.

---

## 5. Starter Hardware Profile (`shared/profiles/pan_tilt_v1.yaml`)

Create this file during Phase 1:

```yaml
robot:
  name: "pan-tilt-tower-v1"
  type: "pan_tilt"
  control_hz: 50
  telemetry_hz: 15
  watchdog_timeout_ms: 1000

modules:
  system_stats:
    enabled: true
  servo_bus:
    enabled: true
    port: "/dev/ttyUSB0"
    baudrate: 1000000
    servos:
      pan:
        id: 1
        center_tick: 2048
        min_deg: -135.0
        max_deg: 135.0
        default_speed: 600
        max_temp_c: 65
      tilt:
        id: 2
        center_tick: 2048
        min_deg: -45.0
        max_deg: 60.0
        default_speed: 500
        max_temp_c: 65
  camera:
    enabled: true
    device: 0
    width: 1280
    height: 720
    fps: 30
    jpeg_quality: 80
  audio_in:
    enabled: true
    device: null
    sample_rate: 16000
    channels: 1
```

---

## 6. Frozen API Contract (`shared/protocol.md` Spec)

### REST Endpoints
* `GET /api/v1/manifest`
  * Returns active profile metadata, loaded modules, servo configs/limits, and JSON Schemas for all available controller actions (formatted so a local LLM can consume them directly as tool definitions).
* `GET /api/v1/camera/stream`
  * `multipart/x-mixed-replace` MJPEG video stream.
* `GET /api/v1/camera/snapshot`
  * Returns a single JPEG frame (`image/jpeg`), or `{"image_b64": "..."}` when `?format=base64` is passed (for VLM inference).
* `POST /api/v1/actions/{controller}/{action}`
  * Example: `POST /api/v1/actions/pan_tilt/look_at`
  * Body: `{"source": "llm" | "manual", "params": {"pan_deg": -20.0, "tilt_deg": 15.0, "speed": 600}}`
  * Returns: `{"ok": true, "clamped": false, "state": {...}}`
* `POST /api/v1/authority`
  * Body: `{"mode": "manual" | "llm" | "locked"}`
* `POST /api/v1/estop`
  * Disables torque immediately and locks control until explicitly reset via `/api/v1/authority`.

### WebSocket Endpoints
* **`WS /ws/telemetry`** (Server → Client at `telemetry_hz`):
  ```json
  {
    "ts": 1735000000.123,
    "authority": "manual",
    "estop": false,
    "modules": {
      "system_stats": {
        "status": "ok",
        "cpu_pct": 18.4,
        "ram_pct": 34.2,
        "soc_temp_c": 46.5,
        "wifi_rssi_dbm": -54,
        "uptime_s": 1420
      },
      "servo_bus": {
        "status": "ok",
        "servos": {
          "pan":  { "id": 1, "deg": 0.0, "target_deg": 0.0, "load_pct": 2.1, "voltage_v": 12.1, "temp_c": 32, "torque": true },
          "tilt": { "id": 2, "deg": 0.0, "target_deg": 0.0, "load_pct": 5.4, "voltage_v": 12.1, "temp_c": 34, "torque": true }
        }
      },
      "camera": { "status": "ok", "fps": 29.8, "width": 1280, "height": 720 },
      "audio_in": { "status": "ok", "rms_db": -38.2, "peak": 0.12, "clipping": false }
    }
  }
  ```
* **`WS /ws/control`** (Client → Server for low-latency manual control):
  ```json
  { "type": "set_pose", "pan_deg": 15.0, "tilt_deg": -10.0, "speed": 800, "ts": 1735000000.200 }
  ```
  ```json
  { "type": "set_torque", "servo": "pan", "enabled": false }
  ```
  ```json
  { "type": "heartbeat", "ts": 1735000000.250 }
  ```

---

## 7. PC Dashboard (`pc-dash`) UI Specification

Build a clean, dark-themed engineering dashboard in **React + TypeScript + Vite + Tailwind CSS**:
* **Top Bar:** Pi IP/Port input + Connect button, live WebSocket status & ping, **Authority Switch** (`Manual` / `LLM` / `Locked`), and a prominent red **E-STOP** button (also bound to `Spacebar`).
* **Vision & Aim Panel:** Live MJPEG feed from `/api/v1/camera/stream`, FPS/resolution badge, Snapshot button, and optional WASD / arrow-key jog controls.
* **STS3215 Servo Panel:** Dynamically rendered from `/api/v1/manifest`. Each servo card displays a target angle slider (bounded by `min_deg`/`max_deg`), current vs. target angle, voltage, load bar, temperature badge (amber > 55 °C, red > 65 °C), and a Torque On/Off toggle.
* **Orange Pi Health Panel:** CPU %, RAM %, SoC temp, Wi-Fi RSSI, uptime, plus lightweight 60-second rolling sparklines.
* **Mic Monitor Panel:** Real-time VU/RMS meter bar, dB readout, and clipping indicator.
* **Event & Action Log:** Scrollable log showing executed commands (`manual` vs `llm`), E-STOP triggers, and module errors.

---

## 8. Phased Build Plan (Execute Sequentially)

### Phase 1: Workspace & Shared Contract
1. Create the monorepo folder structure (`shared/`, `pi-node/`, `pc-dash/`).
2. Write `shared/profiles/pan_tilt_v1.yaml` and `shared/protocol.md`.
3. **Exit Criteria:** Directory tree exists and YAML parses cleanly.

### Phase 2: `pi-node` Core + Mock Mode
1. Initialize Python venv inside `pi-node/` and install `fastapi`, `uvicorn[standard]`, `pydantic`, `pyyaml`, `psutil`, `numpy`, `opencv-python-headless`.
2. Implement `BaseModule`, `StateBus`, `ServoBusModule` (50 Hz single-writer loop), `PanTiltController`, mock drivers (`servo_mock`, `camera_mock`, `audio_mock`), and FastAPI REST + WS endpoints with CORS enabled.
3. **Exit Criteria:** Running `python main.py --profile ../shared/profiles/pan_tilt_v1.yaml --mock` starts without errors; `GET /api/v1/manifest` returns valid JSON; `/api/v1/camera/stream` renders a live mock frame; `/ws/telemetry` streams at 15 Hz; sending `set_pose` over `/ws/control` smoothly moves mock servo angles within soft limits.

### Phase 3: `pc-dash` Against Mock Server
1. Scaffold `pc-dash/` with Vite (`react-ts`) and Tailwind CSS.
2. Implement typed REST/WS client and all 5 dashboard panels + top bar + E-STOP (`Spacebar`).
3. **Exit Criteria:** `npm run dev` opens the dashboard, connects to `localhost:8000`, displays live mock video/stats/VU meter, moves mock servos via sliders and WASD, and triggers E-STOP cleanly with zero console errors.

### Phase 4: Real Hardware Drivers (Orange Pi Deployment)
1. Implement `servo_sts3215.py` (wrapping `feetech-servo-sdk` or `st3215`), `camera_uvc.py` (OpenCV V4L2), and `audio_alsa.py` (`sounddevice`).
2. Add a `deploy/` README or systemd unit template for running `pi-node` on Ubuntu Server.
3. **Exit Criteria:** `pi-node` runs on Orange Pi 4 Pro without `--mock`, reads real STS3215 telemetry from ID 1 & ID 2, streams the IMX335 USB camera, and is controllable from `pc-dash` over Wi-Fi.

### Phase 5: Local LLM Tool Bridge (Optional Next Step)
1. Add a lightweight Python script (`pc-llm-bridge/`) that fetches `GET /api/v1/manifest`, registers the actions as OpenAI-compatible function-calling tools, and lets a local LLM/VLM inspect `/api/v1/camera/snapshot` and call `/api/v1/actions/pan_tilt/*` when Authority is set to `llm`.