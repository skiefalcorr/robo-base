# Orange Pi 4 Pro — Hardware Bring-Up Guide

## Prerequisites

- Orange Pi 4 Pro running Ubuntu Server 22.04 LTS (or later)
- Feetech STS3215-12V servos (×2) connected via half-duplex UART adapter
- IMX335 5MP USB camera
- USB microphone (or onboard audio)
- 12V power supply for servos (separate from Orange Pi power)

---

## 1. Install System Dependencies

```bash
sudo apt update
sudo apt install -y python3-venv portaudio19-dev libgl1 v4l-utils alsa-utils
```

## 2. Add User to Required Groups

```bash
sudo usermod -aG dialout,video,audio orangepi
# Log out and back in for group changes to take effect
```

## 3. Check Hardware Devices

```bash
# Serial port (USB-to-TTL adapter for servo bus)
ls /dev/ttyUSB*

# Camera
ls /dev/video*
v4l2-ctl --list-devices

# Audio input
arecord -l

# Audio output
aplay -l

# Audio mixer (check mic levels)
alsamixer
```

## 4. Install Python Dependencies

```bash
cd /home/orangepi/robo-base
python3 -m venv .venv
.venv/bin/pip install -r pi-node/requirements.txt -r pi-node/requirements-pi.txt
```

## 5. Servo ID Assignment

All factory-new Feetech STS3215 servos ship with **ID = 1**. You must assign
unique IDs before connecting multiple servos to the same bus.

**Important:** Connect **one servo at a time** for ID assignment.

```bash
cd /home/orangepi/robo-base/pi-node

# Step 1: Connect ONLY the pan servo. Scan to confirm ID=1 is present.
.venv/bin/python tools/servo_setup.py --port /dev/ttyUSB0 --scan

# Step 2: Keep pan servo as ID=1 (no change needed).
# Disconnect pan servo.

# Step 3: Connect ONLY the tilt servo. Change its ID from 1 to 2.
.venv/bin/python tools/servo_setup.py --port /dev/ttyUSB0 --set-id --from 1 --to 2

# Step 4: Verify — connect BOTH servos and scan.
.venv/bin/python tools/servo_setup.py --port /dev/ttyUSB0 --scan
# Expected output:
#   ID=  1  pos= 2048  voltage= 12.0V  temp= 30°C
#   ID=  2  pos= 2048  voltage= 12.0V  temp= 30°C

# Step 5: Center both servos gently for mechanical assembly.
.venv/bin/python tools/servo_setup.py --port /dev/ttyUSB0 --center 1 --speed 200
.venv/bin/python tools/servo_setup.py --port /dev/ttyUSB0 --center 2 --speed 200
```

## 6. First Live Test

Before full operation, reduce torque limit for safety:

```yaml
# Edit shared/profiles/pan_tilt_v1.yaml
modules:
  servo_bus:
    compliance:
      torque_limit_pct: 30   # Start low (30% instead of 45%)
```

Run pi-node in the foreground:

```bash
cd /home/orangepi/robo-base/pi-node
.venv/bin/python main.py --profile ../shared/profiles/pan_tilt_v1.yaml
```

Open `pc-dash` on your Windows PC, connect to `http://<orangepi-ip>:8000`,
and verify:
- All modules report `"status": "ok"`
- Camera stream is visible
- Mic audio is live
- Pan/tilt servos move smoothly with organic motion

Once verified, restore `torque_limit_pct: 45` in the profile.

## 7. Install as systemd Service

```bash
sudo cp deploy/pi-node.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable pi-node
sudo systemctl start pi-node
sudo systemctl status pi-node
```

View logs:

```bash
sudo journalctl -u pi-node -f
```

## 8. Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| `Permission denied` on `/dev/ttyUSB0` | User not in `dialout` group | Re-login after `usermod` |
| No servos found on scan | Wrong baud rate or wiring | Check 1 Mbps, verify TX/RX/GND |
| Camera not detected | USB cable or power issue | Try different USB port, check `dmesg` |
| Audio not working | ALSA device not found | Run `arecord -l`, check `alsamixer` |
| Servo jitter / stutter | P/D gains too high | Lower `p_gain` and `d_gain` in profile |
| Servo won't move | Torque disabled or E-STOP | Check telemetry `torque: true`, reset E-STOP |
