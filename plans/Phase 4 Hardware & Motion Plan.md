# Phase 4 Implementation Plan: Real Hardware Drivers, Organic Motion & Soft Compliance

> **Instructions for AI Coding Agents (VS Code / Cline / Roo / Copilot):**
> Read `shared/protocol.md`, `plans/Robot_Platform_Agent_Blueprint.md`, and `pi-node/modules/servo_bus.py` first.
> Execute Steps **4A**, **4B**, and **4C** sequentially. Ensure `--mock` mode continues to work cleanly on Windows at every step.

---

## Overview

Phase 4 transitions `pi-node` from `--mock` mode to real hardware on the **Orange Pi 4 Pro (Ubuntu Server)** while adding a hardware-agnostic motion & compliance layer inside `ServoBusModule`:

1. **Step 4A — Organic Motion & Soft Compliance (`pi-node/core/motion.py`):** Second-order dynamics smoothing + software admittance compliance + YAML presets (`organic`, `snappy`, `raw`). Works in both `--mock` and real hardware.
2. **Step 4B — Real Hardware Drivers (`pi-node/drivers/`):**
   - `servo_sts3215.py`: Feetech STS3215-12V half-duplex serial bus driver using `SyncWrite` / `SyncRead` at 50–100 Hz.
   - `camera_uvc.py`: OpenCV V4L2 UVC driver tuned for low-latency `IMX335 5MP USB Camera (B)` (`MJPG` fourcc, 1-frame buffer).
   - `audio_alsa.py` & `audio_out_alsa.py`: `sounddevice` (PortAudio/ALSA) live mic capture and speaker playback.
3. **Step 4C — Hardware Bring-Up Utility & Deployment (`pi-node/tools/` + `deploy/`):**
   - CLI tool `servo_setup.py` to scan the bus and safely change a servo's factory `ID=1` to `ID=2`.
   - `systemd` unit template and Orange Pi deployment checklist.

---

## Step 4A: Organic Motion Smoothing & Soft Compliance

### 1. Extend `shared/profiles/pan_tilt_v1.yaml` & `pi-node/core/config.py`
Add a `motion` section under `modules.servo_bus` (with safe defaults so existing profiles remain valid):

```yaml
  servo_bus:
    enabled: true
    port: "/dev/ttyUSB0"
    baudrate: 1000000
    motion:
      preset: "organic"        # organic | snappy | raw
      freq_hz: 2.2             # Second-order natural frequency (f)
      damping: 0.82            # Damping ratio (zeta): 1.0 = no overshoot, 0.75-0.85 = subtle organic follow-through
      response: 0.0            # Initial response (r): <0 gives subtle anticipation
      idle_breathing: false    # Optional subtle 0.4 deg sine wave on tilt when idle
    compliance:
      enabled: true
      p_gain: 14               # Hardware RAM P_Coefficient (factory 32; lower = softer, less judder)
      d_gain: 8                # Hardware RAM D_Coefficient
      torque_limit_pct: 45     # Hardware RAM Torque_Limit (0..100% -> 0..1000)
      admittance_enabled: true # Software yield when external load exceeds deadband
      load_deadband_pct: 18.0  # Ignore load below this threshold
      yield_gain: 0.35         # Degrees of yield per % excess load per tick
      max_yield_deg: 25.0      # Clamp maximum software yield offset
      return_rate: 0.92        # Exponential spring-back factor per tick when load drops
```

### 2. Implement `pi-node/core/motion.py`
* **`SecondOrderDynamics`:**
  * Per-servo stateful filter implementing discrete second-order dynamics parameterized by $f$ (`freq_hz`), $\zeta$ (`damping`), and $r$ (`response`):
    * Precompute $k_1 = \frac{\zeta}{\pi f}$, $k_2 = \frac{1}{(2\pi f)^2}$, $k_3 = \frac{r \zeta}{2\pi f}$.
    * Clamp $k_2$ dynamically for stability: $k_{2,\text{stable}} = \max(k_2, \frac{dt^2}{2} + \frac{dt \cdot k_1}{2}, dt \cdot k_1)$.
    * `update(dt, target_deg) -> float` returns the smoothed angle.
    * `reset(current_deg)` snaps internal position to `current_deg` with zero velocity (call on boot and when re-enabling torque after E-STOP so the turret never violently snaps).
* **`AdmittanceCompliance`:**
  * Per-servo software compliance filter reading `state.load_pct` (signed or directional from load/position error):
    * If `abs(load_pct) > load_deadband_pct`, accumulate `yield_offset` in the direction of the external push, clamped to `[-max_yield_deg, +max_yield_deg]`.
    * Otherwise decay `yield_offset *= return_rate` back toward `0.0`.
    * `reset()` zeroes `yield_offset`.
* **Preset Helper:**
  * `"raw"`: bypasses second-order smoothing (direct target pass-through).
  * `"snappy"`: $f = 4.0$, $\zeta = 1.0$, $r = 0.0$.
  * `"organic"`: $f = 2.2$, $\zeta = 0.82$, $r = -0.2$.

### 3. Wire into `ServoBusModule` (`pi-node/modules/servo_bus.py`)
* Separate `desired_deg` (updated by `set_targets` commands) from `commanded_deg` (sent to the driver every tick).
* Inside `_control_loop()`:
  1. Drain command queue (`set_targets`, `set_torque`, `estop`).
  2. Read current servo states via `driver.read_all_states()`.
  3. If `not estop` and `authority != "locked"` and `torque` is enabled:
     * Compute `filtered_deg = motion_filter.update(dt, desired_deg)` (or raw pass-through if preset is `"raw"`).
     * Compute `yield_offset = compliance.update(dt, state)` if `admittance_enabled`.
     * Compute `cmd_deg = clamp(filtered_deg + yield_offset, cfg.min_deg, cfg.max_deg)`.
     * Send all servo targets in one batched call: `driver.write_all_targets(ticks_dict, speeds_dict)`.
  4. When torque is disabled or E-STOP triggers, continuously sync `desired_deg` and `motion_filter.reset(state.deg)` to actual `state.deg` so re-enabling torque holds the current pose smoothly without jumping.
* Note on STS3215 speed register: when `preset != "raw"`, pass `accel = 0` and `speed = 0` (no internal trapezoidal limiter) to the hardware driver so the 50–100 Hz `SecondOrderDynamics` filter has clean, stutter-free control. In `"raw"` mode, clamp hardware speed to `max(1, min(speed, 4095))` so `speed=0` is never accidentally interpreted as unlimited max speed.

---

## Step 4B: Implement Real Hardware Drivers (`pi-node/drivers/`)

Add a separate `pi-node/requirements-pi.txt` (extending `requirements.txt`) for hardware packages:
- `feetech-servo-sdk>=1.0.0` (or `pyserial>=3.5` if using a lightweight self-contained Feetech SCS/STS protocol wrapper)
- `sounddevice>=0.4.6`

### 1. `pi-node/drivers/servo_sts3215.py` (`STS3215ServoBusDriver`)
Implement `ServoBusDriver` for Feetech STS3215-12V (Protocol 0 / STS half-duplex UART at `1000000` baud):
* **Key STS3215 Register Map:**
  * `21`: `P_Coefficient` (1 byte, default 32)
  * `22`: `D_Coefficient` (1 byte, default 32)
  * `23`: `I_Coefficient` (1 byte, default 0)
  * `40`: `Torque_Enable` (1 byte: `0` = off, `1` = on)
  * `41`: `Acceleration` (1 byte: `0` = max/disabled)
  * `42`: `Goal_Position` (2 bytes LE, `0..4095`)
  * `46`: `Goal_Speed` (2 bytes LE, `0..4095`, `0` = unlimited)
  * `48`: `Torque_Limit` (2 bytes LE, `0..1000`)
  * `55`: `Lock` (1 byte: keep `1` so writes to `21..23` stay in RAM and do not wear EEPROM)
  * `56`: `Present_Position` (2 bytes LE, `0..4095`)
  * `60`: `Present_Load` (2 bytes LE: bit 10 is sign/direction, bits 0–9 are magnitude `0..1000` → `-100%..+100%`)
  * `62`: `Present_Voltage` (1 byte, units of `0.1 V`)
  * `63`: `Present_Temperature` (1 byte, `°C`)
  * `69`: `Present_Current` (2 bytes LE, units of `6.5 mA`)
* **Performance & Safety:**
  * Use **`SyncWrite`** for `write_all_targets()` (writing `Goal_Position` + `Goal_Speed` in a single bus packet) to easily sustain 50–100 Hz.
  * Read registers `56..69` in one contiguous block per servo (or `SyncRead`) instead of 5 separate serial round-trips.
  * On `connect()`, apply RAM compliance settings (`Lock=1`, `P_Coefficient`, `D_Coefficient`, `Torque_Limit`) if `compliance.enabled` is true.
  * Tolerate single dropped packets (retry once or retain last known state with a warning counter; only mark bus `"error"` after N consecutive failures).

### 2. `pi-node/drivers/camera_uvc.py` (`UVCCameraDriver`)
Implement the same interface as `MockCameraDriver` (`connect`, `disconnect`, `is_connected`, `read_frame`, `encode_jpeg`):
* Open device with `cv2.VideoCapture(device, cv2.CAP_V4L2)` on Linux (fallback to default backend on Windows).
* Set `CAP_PROP_FOURCC = cv2.VideoWriter_fourcc(*'MJPG')` before setting width/height/fps so the IMX335 USB camera streams compressed MJPEG over USB instead of saturating USB 2.0 with raw YUYV.
* Set `CAP_PROP_BUFFERSIZE = 1` to minimize frame latency.
* If `read()` fails repeatedly (e.g., USB cable bumped), mark `is_connected() = False` and let `CameraModule` report `status: "error"` and attempt periodic reconnect every 3 seconds without crashing.

### 3. `pi-node/drivers/audio_alsa.py` (`ALSAAudioInDriver`) & `audio_out_alsa.py` (`ALSAAudioOutDriver`)
* **`ALSAAudioInDriver`:**
  * Uses `sounddevice.InputStream(device=device, samplerate=sample_rate, channels=channels, dtype='int16', blocksize=chunk_samples)`.
  * Callback pushes raw `bytes` into a bounded `queue.Queue` (drop oldest on overflow).
  * `read_pcm_chunk()` blocks up to `0.5 s` waiting for the next chunk from the callback queue.
* **`ALSAAudioOutDriver`:**
  * Uses `sounddevice.OutputStream` with a thread-safe ring buffer / deque of `int16` chunks.
  * `clear()` immediately empties the buffer and outputs silence on the next audio callback (zero latency E-STOP / barge-in).
  * `is_playing()` and `buffered_ms()` accurately reflect queued audio frames.

### 4. Wire Real Drivers into Modules
Update `ServoBusModule.start()`, `CameraModule.start()`, `AudioInModule.start()`, and `AudioOutModule.start()` so `mock=False` instantiates the real drivers cleanly (importing hardware libraries lazily inside the `else:` branch so `--mock` on Windows never requires Linux/hardware dependencies).

---

## Step 4C: Servo ID Setup Utility & Orange Pi Deployment

### 1. Create `pi-node/tools/servo_setup.py`
A standalone CLI utility for first-time hardware bring-up (remember: all factory-new Feetech STS3215 servos ship with `ID = 1`):

```bash
# Scan bus (IDs 1..20) and print found servos, positions, voltage, temp
python tools/servo_setup.py --port /dev/ttyUSB0 --scan

# Change a SINGLE connected servo from ID 1 to ID 2 (unlocks EEPROM, writes ID, relocks)
python tools/servo_setup.py --port /dev/ttyUSB0 --set-id --from 1 --to 2

# Move a servo gently to center (tick 2048) at low speed (200) for mechanical assembly
python tools/servo_setup.py --port /dev/ttyUSB0 --center 1
```

Safety check inside `--set-id`: ping `--from` first and verify only one servo responds before unlocking EEPROM (`Lock = 0`), writing register `5` (`ID`), and re-locking (`Lock = 1`).

### 2. Create `deploy/pi-node.service` & `deploy/README.md`
* `deploy/pi-node.service`: `systemd` unit running `pi-node` from `/home/orangepi/robo-base/pi-node` with `Restart=on-failure`, `RestartSec=3`, and `User=orangepi`.
* `deploy/README.md`: Concise Orange Pi 4 Pro bring-up steps:
  1. `sudo apt install -y python3-venv portaudio19-dev libgl1 v4l-utils alsa-utils`
  2. `sudo usermod -aG dialout,video,audio orangepi`
  3. Checking devices (`ls /dev/ttyUSB* /dev/video*`, `arecord -l`, `aplay -l`, `alsamixer`).
  4. Running `servo_setup.py` with one servo at a time to assign `ID 1` (pan) and `ID 2` (tilt).
  5. First live test with `compliance.torque_limit_pct: 30` and low speed before full operation.

---

## Exit Criteria (Verify Before Finishing)

1. **Mock Mode Regression (Windows):**
   - `pytest` passes all existing tests plus new unit tests in `tests/test_motion.py` verifying `SecondOrderDynamics` convergence/overshoot, `AdmittanceCompliance` yield & spring-back, and E-STOP filter reset.
   - `python main.py --profile ../shared/profiles/pan_tilt_v1.yaml --mock` runs smoothly with `preset: "organic"` and connects cleanly to `pc-dash`.
2. **Real Hardware Bring-Up (Orange Pi 4 Pro):**
   - `servo_setup.py --scan` detects `ID 1` (pan) and `ID 2` (tilt) at `1000000` baud.
   - `python main.py --profile ../shared/profiles/pan_tilt_v1.yaml` starts with all 4+ modules (`system_stats`, `servo_bus`, `camera`, `audio_in`, `audio_out`) reporting `"status": "ok"`.
   - `pc-dash` on Windows connects over Wi-Fi, streams the `IMX335` camera smoothly, plays live mic audio, and moves the pan-tilt tower with organic smoothing and soft compliance.
   - Pressing `Spacebar` (E-STOP) immediately cuts torque on both STS3215s and silences any active speaker output.