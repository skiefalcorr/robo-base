# Frozen API Contract — Modular Robot Platform

> **Source of truth** for all REST, WebSocket, and LLM tool schemas.
> Both `pi-node` (server) and `pc-dash` (client) must conform to this document.

---

## 1. REST Endpoints

### `GET /api/v1/manifest`

Returns active profile metadata, loaded modules, servo configurations/limits,
and JSON Schemas for all available controller actions (formatted so a local
LLM can consume them directly as tool definitions).

**Response (200 OK):**
```json
{
  "robot": {
    "name": "pan-tilt-tower-v1",
    "type": "pan_tilt",
    "control_hz": 50,
    "telemetry_hz": 15,
    "watchdog_timeout_ms": 1000
  },
  "modules": {
    "system_stats": { "enabled": true },
    "servo_bus": {
      "enabled": true,
      "port": "/dev/ttyUSB0",
      "baudrate": 1000000,
      "servos": {
        "pan": {
          "id": 1,
          "center_tick": 2048,
          "min_deg": -135.0,
          "max_deg": 135.0,
          "default_speed": 600,
          "max_temp_c": 65
        },
        "tilt": {
          "id": 2,
          "center_tick": 2048,
          "min_deg": -45.0,
          "max_deg": 60.0,
          "default_speed": 500,
          "max_temp_c": 65
        }
      }
    },
    "camera": {
      "enabled": true,
      "device": 0,
      "width": 1280,
      "height": 720,
      "fps": 30,
      "jpeg_quality": 80
    },
    "audio_in": {
      "enabled": true,
      "device": null,
      "sample_rate": 16000,
      "channels": 1
    }
  },
  "controllers": [
    {
      "name": "pan_tilt",
      "actions": [
        {
          "name": "look_at",
          "description": "Move the pan-tilt head to a specific angle.",
          "parameters": {
            "type": "object",
            "properties": {
              "pan_deg": { "type": "number", "description": "Pan angle in degrees (-135 to 135)" },
              "tilt_deg": { "type": "number", "description": "Tilt angle in degrees (-45 to 60)" },
              "speed": { "type": "integer", "description": "Servo speed (0-1023)", "default": 600 }
            },
            "required": ["pan_deg", "tilt_deg"]
          }
        },
        {
          "name": "center",
          "description": "Return the pan-tilt head to the center position (0, 0).",
          "parameters": {
            "type": "object",
            "properties": {
              "speed": { "type": "integer", "description": "Servo speed (0-1023)", "default": 600 }
            }
          }
        },
        {
          "name": "sweep",
          "description": "Perform a horizontal sweep from min to max pan angle.",
          "parameters": {
            "type": "object",
            "properties": {
              "speed": { "type": "integer", "description": "Servo speed (0-1023)", "default": 400 }
            }
          }
        },
        {
          "name": "set_torque",
          "description": "Enable or disable torque on a specific servo.",
          "parameters": {
            "type": "object",
            "properties": {
              "servo": { "type": "string", "enum": ["pan", "tilt"] },
              "enabled": { "type": "boolean" }
            },
            "required": ["servo", "enabled"]
          }
        }
      ]
    }
  ],
  "authority": "manual",
  "estop": false
}
```

---

### `GET /api/v1/camera/stream`

**Response:** `multipart/x-mixed-replace` MJPEG video stream.

---

### `GET /api/v1/camera/snapshot`

Returns a single JPEG frame.

| Query Param | Values | Description |
|---|---|---|
| `format` | `jpeg` (default) / `base64` | `jpeg` returns raw `image/jpeg`; `base64` returns `{"image_b64": "..."}` |

---

### `POST /api/v1/actions/{controller}/{action}`

Executes a named controller action.

**Request Body:**
```json
{
  "source": "manual",
  "params": {
    "pan_deg": -20.0,
    "tilt_deg": 15.0,
    "speed": 600
  }
}
```

| Field | Type | Description |
|---|---|---|
| `source` | `"manual"` \| `"llm"` | Origin of the command. Rejected with `403` if `source: "llm"` and authority is `"manual"`. |
| `params` | `object` | Action-specific parameters (see manifest for JSON Schema). |

**Response (200 OK):**
```json
{
  "ok": true,
  "clamped": false,
  "state": {
    "pan_deg": -20.0,
    "tilt_deg": 15.0
  }
}
```

| Field | Type | Description |
|---|---|---|
| `ok` | `boolean` | Whether the action was accepted. |
| `clamped` | `boolean` | `true` if any parameter was clamped to soft limits. |
| `state` | `object` | Current servo state after the command. |

**Error Responses:**
| Status | Condition |
|---|---|
| `403 Forbidden` | `source: "llm"` but authority is `"manual"` or `"locked"`. |
| `409 Conflict` | Authority is `"locked"` (E-STOP active). |
| `404 Not Found` | Unknown controller or action name. |
| `422 Unprocessable Entity` | Invalid/missing parameters. |

---

### `POST /api/v1/authority`

Changes the control authority mode.

**Request Body:**
```json
{ "mode": "llm" }
```

| Value | Description |
|---|---|
| `"manual"` | Only human-initiated commands accepted. |
| `"llm"` | LLM-initiated commands accepted. |
| `"locked"` | All commands rejected. Set automatically by E-STOP. |

**Response (200 OK):**
```json
{ "ok": true, "authority": "llm" }
```

---

### `POST /api/v1/estop`

Immediately disables torque on all servos and sets authority to `"locked"`.

**Request Body:** (optional)
```json
{ "source": "manual" }
```

**Response (200 OK):**
```json
{ "ok": true, "estop": true, "authority": "locked" }
```

---

## 2. WebSocket Endpoints

### `WS /ws/telemetry` (Server → Client)

Pushes a full telemetry snapshot at `telemetry_hz` (default 15 Hz).

**Message Schema:**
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
        "pan": {
          "id": 1,
          "deg": 0.0,
          "target_deg": 0.0,
          "load_pct": 2.1,
          "voltage_v": 12.1,
          "temp_c": 32,
          "torque": true
        },
        "tilt": {
          "id": 2,
          "deg": 0.0,
          "target_deg": 0.0,
          "load_pct": 5.4,
          "voltage_v": 12.1,
          "temp_c": 34,
          "torque": true
        }
      }
    },
    "camera": {
      "status": "ok",
      "fps": 29.8,
      "width": 1280,
      "height": 720
    },
    "audio_in": {
      "status": "ok",
      "rms_db": -38.2,
      "peak": 0.12,
      "clipping": false
    }
  }
}
```

> **Module status values:** `"ok"` | `"error"` | `"disabled"`
> When `"error"`, an additional `"error"` string field is present.

---

### `WS /ws/control` (Client → Server)

Low-latency manual control channel. Messages are JSON objects with a `type` field.

#### `set_pose`
```json
{
  "type": "set_pose",
  "pan_deg": 15.0,
  "tilt_deg": -10.0,
  "speed": 800,
  "ts": 1735000000.200
}
```

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | `"set_pose"` | ✅ | Message type discriminator. |
| `pan_deg` | `number` | ✅ | Target pan angle (clamped server-side). |
| `tilt_deg` | `number` | ✅ | Target tilt angle (clamped server-side). |
| `speed` | `integer` | ❌ | Servo speed (0–1023). Defaults to per-servo `default_speed`. |
| `ts` | `number` | ❌ | Client timestamp for latency measurement. |

#### `set_torque`
```json
{
  "type": "set_torque",
  "servo": "pan",
  "enabled": false
}
```

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | `"set_torque"` | ✅ | Message type discriminator. |
| `servo` | `string` | ✅ | Servo name (`"pan"` or `"tilt"`). |
| `enabled` | `boolean` | ✅ | `true` to enable torque, `false` to disable. |

#### `heartbeat`
```json
{
  "type": "heartbeat",
  "ts": 1735000000.250
}
```

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | `"heartbeat"` | ✅ | Message type discriminator. |
| `ts` | `number` | ❌ | Client timestamp. |

> The server uses heartbeats to track the last-seen time for the comms watchdog.
> If no heartbeat is received within `watchdog_timeout_ms`, the server may
> trigger a safety stop (configurable per profile).

#### `set_targets`
```json
{
  "type": "set_targets",
  "targets": { "pan": 10.0, "tilt": -5.0 },
  "speed": 600,
  "ts": 1735000000.200
}
```

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | `"set_targets"` | ✅ | Message type discriminator. |
| `targets` | `object` | ✅ | Map of servo name → target angle in degrees. Only the listed servos are moved. |
| `speed` | `integer` | ❌ | Servo speed (0–1023). Defaults to per-servo `default_speed`. |
| `ts` | `number` | ❌ | Client timestamp for latency measurement. |

> Generic multi-servo target command. Unlike `set_pose` (which is pan-tilt
> specific), `set_targets` accepts any subset of servo names from the manifest.
> This is the preferred message for individual servo sliders.

#### `ping` / `pong`
```json
// Client → Server
{ "type": "ping", "ts": 1735000000.300 }

// Server → Client
{ "type": "pong", "ts": 1735000000.300 }
```

| Field | Type | Required | Description |
|---|---|---|---|
| `type` | `"ping"` / `"pong"` | ✅ | Message type discriminator. |
| `ts` | `number` | ❌ | Client timestamp echoed back for RTT measurement. |

> The server echoes `ping` as `pong` with the same `ts` so the client can
> measure round-trip latency. Unlike `heartbeat`, `ping` receives a response.

---

### `WS /ws/audio_in` (Server → Client)

On-demand live microphone audio stream. The server pushes raw PCM audio chunks
only while at least one client is connected to this endpoint.

**Connection sequence:**

1. Client opens a WebSocket connection to `/ws/audio_in`.
2. Server immediately sends **one JSON metadata header frame**:

```json
{
  "type": "audio_config",
  "sample_rate": 16000,
  "channels": 1,
  "format": "pcm_s16le",
  "chunk_samples": 1024
}
```

| Field | Type | Description |
|---|---|---|
| `type` | `"audio_config"` | Message type discriminator. |
| `sample_rate` | `integer` | Samples per second (e.g. `16000`). |
| `channels` | `integer` | Number of interleaved channels (e.g. `1` for mono). |
| `format` | `"pcm_s16le"` | Little-endian signed 16-bit PCM. |
| `chunk_samples` | `integer` | Samples per binary frame (e.g. `1024` ≈ 64 ms at 16 kHz). |

3. Subsequent frames are **raw binary** `pcm_s16le` audio chunks of
   `chunk_samples × channels × 2` bytes each.

**Error handling:**

| Condition | Behaviour |
|---|---|
| `audio_in` module disabled in profile | Server closes with code `1011` and sends `{"error": "audio_in module disabled"}` before closing. |
| `audio_in` module in error state | Server closes with code `1011` and sends `{"error": "<message>"}` before closing. |

> **On-demand semantics:** PCM capture/broadcast is only active while ≥ 1
> client is connected. When the last client disconnects, streaming stops.
> Slow clients are handled by dropping oldest buffered chunks — the capture
> thread never blocks.

---

## 3. LLM Tool Schema (OpenAI-Compatible)

The `/api/v1/manifest` response includes controller actions in a format
compatible with OpenAI function-calling. Each action maps to a tool:

```json
{
  "type": "function",
  "function": {
    "name": "pan_tilt.look_at",
    "description": "Move the pan-tilt head to a specific angle.",
    "parameters": {
      "type": "object",
      "properties": {
        "pan_deg": { "type": "number", "description": "Pan angle in degrees (-135 to 135)" },
        "tilt_deg": { "type": "number", "description": "Tilt angle in degrees (-45 to 60)" },
        "speed": { "type": "integer", "description": "Servo speed (0-1023)", "default": 600 }
      },
      "required": ["pan_deg", "tilt_deg"]
    }
  }
}
```

The LLM bridge (Phase 5) will transform the manifest's `controllers[].actions[]`
into this format automatically.

---

## 4. Authority & E-STOP Semantics

| Authority | `/actions/*` with `source: "manual"` | `/actions/*` with `source: "llm"` | `/ws/control` |
|---|---|---|---|
| `"manual"` | ✅ Accepted | ❌ `403 Forbidden` | ✅ Accepted |
| `"llm"` | ✅ Accepted | ✅ Accepted | ✅ Accepted |
| `"locked"` | ❌ `409 Conflict` | ❌ `409 Conflict` | ❌ Ignored |

> **E-STOP** (`POST /api/v1/estop`) immediately:
> 1. Disables torque on all servos.
> 2. Sets authority to `"locked"`.
> 3. Overrides all active commands.
> 4. Must be explicitly reset via `POST /api/v1/authority` with `{"mode": "manual"}` or `{"mode": "llm"}`.

---

## 5. Versioning

All REST endpoints are prefixed with `/api/v1/`. WebSocket endpoints are
unversioned (`/ws/telemetry`, `/ws/control`) but their message schemas are
frozen under this document. Breaking changes require a new version prefix.
