"""Quick WebSocket telemetry + control test."""
import asyncio
import json
import websockets


async def test_telemetry():
    async with websockets.connect("ws://localhost:8000/ws/telemetry") as ws:
        for i in range(3):
            msg = await asyncio.wait_for(ws.recv(), timeout=5)
            data = json.loads(msg)
            print(f"Message {i+1}: authority={data['authority']}, estop={data['estop']}")
            for name, mod in data["modules"].items():
                print(f"  {name}: status={mod.get('status')}")
                if name == "servo_bus" and "servos" in mod:
                    for sname, sdata in mod["servos"].items():
                        print(
                            f"    {sname}: deg={sdata['deg']}, "
                            f"target={sdata['target_deg']}, torque={sdata['torque']}"
                        )
            print()


async def test_control():
    async with websockets.connect("ws://localhost:8000/ws/control") as ws:
        # Send set_pose
        await ws.send(json.dumps({
            "type": "set_pose",
            "pan_deg": 45.0,
            "tilt_deg": -20.0,
            "speed": 800,
        }))
        resp = await asyncio.wait_for(ws.recv(), timeout=5)
        print(f"set_pose response: {resp}")

        # Send heartbeat
        await ws.send(json.dumps({"type": "heartbeat"}))

        # Send set_torque
        await ws.send(json.dumps({
            "type": "set_torque",
            "servo": "pan",
            "enabled": False,
        }))
        resp = await asyncio.wait_for(ws.recv(), timeout=5)
        print(f"set_torque response: {resp}")


async def main():
    print("=== Testing /ws/telemetry ===")
    await test_telemetry()
    print("=== Testing /ws/control ===")
    await test_control()
    print("ALL WS TESTS PASSED")


asyncio.run(main())
