"""Run this once on your own computer.

1. Logs in to your Roborock account with an emailed code.
2. Checks that your robot is supported, and lists its rooms and routines (read-only: it doesn't move the robot).
3. Saves the login to roborock_user_data.json, which you'll store as a secret in the cloud.

    python scripts/roborock_setup.py you@example.com
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import sys

from roborock.data import UserData
from roborock.devices.device_manager import UserParams, create_device_manager
from roborock.web_api import RoborockApiClient

OUT = pathlib.Path("roborock_user_data.json")


async def login(email: str) -> UserData:
    if OUT.exists():
        print(f"Using the saved login in {OUT} (delete it to log in again).")
        return UserData.from_dict(json.loads(OUT.read_text()))
    client = RoborockApiClient(email)
    await client.request_code()
    code = input(f"Roborock emailed a code to {email}. Type it here: ").strip()
    user_data = await client.code_login(code)
    OUT.write_text(json.dumps(user_data.as_dict()))
    OUT.chmod(0o600)
    print(f"Logged in. Saved to {OUT} - keep this file private, it works like a password.\n")
    return user_data


async def check(email: str, user_data: UserData) -> None:
    manager = await create_device_manager(UserParams(username=email, user_data=user_data))
    try:
        devices = await manager.get_devices()
        if not devices:
            print("❌ No supported devices found on this account.")
            print("   Unsupported devices (if any) are skipped by the library - see the debug log with -v.")
            return
        for device in devices:
            print(f"Robot: {device.name}  (model {device.product.model}, protocol {device.device_info.pv})")
            props = device.v1_properties
            if props is None:
                print("   ❌ This robot uses a protocol this project doesn't support yet.")
                continue
            for _ in range(100):
                if device.is_connected:
                    break
                await asyncio.sleep(0.25)
            if not device.is_connected:
                print("   ❌ Couldn't connect. Is the robot on and online in the Roborock app?")
                continue
            await props.status.refresh()
            print(f"   ✅ Connected. State: {props.status.state_name}, battery {props.status.battery}%")
            await props.rooms.refresh()
            rooms = props.rooms.rooms or []
            if rooms:
                print("   Rooms (number = name):")
                for r in rooms:
                    print(f"      {r.segment_id} = {r.raw_name or '(no name - add it to ROOM_NAMES)'}")
            else:
                print("   ⚠️  No rooms found. Make sure the map is saved and divided into rooms in the Roborock app.")
            routines = await props.routines.get_routines()
            if routines:
                print("   Routines: " + ", ".join(r.name for r in routines))
    finally:
        await manager.close()


async def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/roborock_setup.py you@example.com")
    email = sys.argv[1]
    user_data = await login(email)
    await check(email, user_data)


if __name__ == "__main__":
    asyncio.run(main())
