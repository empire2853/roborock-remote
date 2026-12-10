"""Thin wrapper around python-roborock: connect through Roborock's cloud and send commands."""

from __future__ import annotations

import asyncio
import logging
import pathlib
from dataclasses import dataclass

from roborock.data import UserData
from roborock.devices.device import RoborockDevice
from roborock.devices.device_manager import DeviceManager, UserParams, create_device_manager
from roborock.devices.file_cache import FileCache
from roborock.roborock_typing import RoborockCommand

from .config import Settings

_LOGGER = logging.getLogger(__name__)

CACHE_PATH = pathlib.Path("/tmp/roborock-cache.pickle")
CONNECT_TIMEOUT = 25  # seconds


class RobotError(Exception):
    """Something went wrong talking to the robot; the message is safe to show to the user."""


@dataclass
class Room:
    segment_id: int
    name: str


@dataclass
class Status:
    state: str
    battery: int | None
    error: str | None
    cleaning: bool

    def summary(self) -> str:
        parts = [self.state.replace("_", " ").capitalize()]
        if self.battery is not None:
            parts.append(f"battery {self.battery}%")
        if self.error and self.error.lower() not in ("none", "no error", "none_error"):
            parts.append(f"problem: {self.error.replace('_', ' ')}")
        return ", ".join(parts)


@dataclass
class Routine:
    id: int
    name: str


class Robot:
    """Keeps one connection to the robot and reconnects when it goes stale."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = asyncio.Lock()
        self._manager: DeviceManager | None = None
        self._device: RoborockDevice | None = None

    # ---- connection -------------------------------------------------------

    async def _connect(self) -> RoborockDevice:
        if not self._settings.roborock_user_data:
            raise RobotError("Robot login is not set up (ROBOROCK_USER_DATA is missing).")
        user_params = UserParams(
            username=self._settings.roborock_email,
            user_data=UserData.from_dict(self._settings.roborock_user_data),
        )
        manager = await create_device_manager(user_params, cache=FileCache(CACHE_PATH))
        devices = [d for d in await manager.get_devices() if d.v1_properties is not None]
        if self._settings.roborock_device_name:
            wanted = self._settings.roborock_device_name.lower()
            devices = [d for d in devices if d.name.lower() == wanted]
        if not devices:
            await manager.close()
            raise RobotError("Couldn't find the robot on the Roborock account.")
        device = devices[0]

        # Wait for the cloud connection to come up.
        for _ in range(CONNECT_TIMEOUT * 4):
            if device.is_connected:
                break
            await asyncio.sleep(0.25)
        else:
            await manager.close()
            raise RobotError("The robot isn't answering. Is it switched on and on Wi-Fi?")

        self._manager, self._device = manager, device
        return device

    async def _reset(self) -> None:
        manager, self._manager, self._device = self._manager, None, None
        if manager is not None:
            try:
                await manager.close()
            except Exception:  # pragma: no cover - best effort cleanup
                _LOGGER.debug("Error closing device manager", exc_info=True)

    async def _run(self, action):
        """Run `action(properties)` with one automatic reconnect on failure."""
        async with self._lock:
            for attempt in (1, 2):
                try:
                    device = self._device if (self._device and self._device.is_connected) else None
                    if device is None:
                        await self._reset()
                        device = await self._connect()
                    return await action(device.v1_properties)
                except RobotError:
                    raise
                except Exception as err:
                    _LOGGER.warning("Robot command failed (attempt %s): %s", attempt, err, exc_info=True)
                    await self._reset()
                    if attempt == 2:
                        raise RobotError("Couldn't reach the robot right now. Try again in a minute.") from err

    async def close(self) -> None:
        async with self._lock:
            await self._reset()

    # ---- queries ------------------------------------------------------------

    async def status(self) -> Status:
        async def action(props):
            await props.status.refresh()
            s = props.status
            return Status(
                state=s.state_name or "unknown",
                battery=s.battery,
                error=s.error_code_name,
                cleaning=bool(s.in_cleaning),
            )

        return await self._run(action)

    async def rooms(self) -> list[Room]:
        overrides = self._settings.room_names

        async def action(props):
            await props.rooms.refresh()
            result = []
            for r in props.rooms.rooms or []:
                name = overrides.get(r.segment_id) or r.raw_name or f"Room {r.segment_id}"
                result.append(Room(segment_id=r.segment_id, name=name))
            return sorted(result, key=lambda room: room.name.lower())

        return await self._run(action)

    async def routines(self) -> list[Routine]:
        async def action(props):
            return [Routine(id=r.id, name=r.name) for r in await props.routines.get_routines()]

        return await self._run(action)

    # ---- commands -----------------------------------------------------------

    async def _send(self, command: RoborockCommand, params=None) -> None:
        async def action(props):
            await props.command.send(command, params=params)

        await self._run(action)

    async def clean_all(self) -> None:
        await self._send(RoborockCommand.APP_START)

    async def clean_rooms(self, segment_ids: list[int]) -> None:
        async def action(props):
            await props.rooms.clean_segments(segment_ids)

        await self._run(action)

    async def pause(self) -> None:
        await self._send(RoborockCommand.APP_PAUSE)

    async def go_home(self) -> None:
        await self._send(RoborockCommand.APP_CHARGE)

    async def find(self) -> None:
        await self._send(RoborockCommand.FIND_ME)

    async def resume(self) -> bool:
        """Continue a paused job (whole house, rooms or zone). Returns False if there was nothing to resume."""

        async def action(props):
            await props.status.refresh()
            unfinished = getattr(props.status.in_cleaning, "value", props.status.in_cleaning)
            if unfinished in (3, 11):  # rooms (or rooms + zones)
                command = RoborockCommand.RESUME_SEGMENT_CLEAN
            elif unfinished == 2:  # zone
                command = RoborockCommand.RESUME_ZONED_CLEAN
            elif unfinished == 1:  # whole house
                command = RoborockCommand.APP_START
            else:
                return False
            await props.command.send(command)
            return True

        return await self._run(action)

    async def run_routine(self, routine_id: int) -> None:
        async def action(props):
            await props.routines.execute_routine(routine_id)

        await self._run(action)
