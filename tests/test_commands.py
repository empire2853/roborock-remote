import asyncio

import pytest

from app.commands import handle_text, match_rooms, parse
from app.robot import RobotError, Room, Routine, Status

ROOMS = [
    Room(16, "Kitchen"),
    Room(17, "Living Room"),
    Room(18, "Bedroom"),
    Room(19, "Kid's Room"),
    Room(20, "Master Bedroom"),
    Room(21, "Hallway"),
]
ROUTINES = [Routine(1, "After dinner")]


def names(intent):
    return [r.name for r in intent.rooms]


@pytest.mark.parametrize("text", ["clean", "Clean!", "start", "vacuum", "clean everything", "clean the whole house", "Clean all please"])
def test_clean_all(text):
    assert parse(text, ROOMS).kind == "clean_all"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("clean kitchen", ["Kitchen"]),
        ("Clean the kitchen and living room", ["Kitchen", "Living Room"]),
        ("clean living room, kitchen", ["Living Room", "Kitchen"]),
        ("kitchen", ["Kitchen"]),
        ("clean kitchen & hallway", ["Kitchen", "Hallway"]),
        ("clean living", ["Living Room"]),
        ("clean kids room", ["Kid's Room"]),
        ("clean master", ["Master Bedroom"]),
        ("clean bedroom", ["Bedroom"]),
        ("clean bedroom and master bedroom", ["Bedroom", "Master Bedroom"]),
        ("vacuum kitchen please", ["Kitchen"]),
        ("CLEAN HALL", ["Hallway"]),
    ],
)
def test_clean_rooms(text, expected):
    intent = parse(text, ROOMS)
    assert intent.kind == "clean_rooms", intent
    assert names(intent) == expected


def test_unknown_room():
    intent = parse("clean garage", ROOMS)
    assert intent.kind == "unknown_room"
    assert intent.unknown == ["garage"]


def test_ambiguous_prefix_is_not_guessed():
    # "bed" could be Bedroom or Master Bedroom
    assert parse("clean bed", ROOMS).kind == "unknown_room"


@pytest.mark.parametrize(
    "text,kind",
    [
        ("stop", "pause"),
        ("Pause", "pause"),
        ("STOP!!", "pause"),
        ("home", "home"),
        ("go home", "home"),
        ("dock", "home"),
        ("status", "status"),
        ("where is it", "status"),
        ("rooms", "rooms"),
        ("help", "help"),
        ("?", "help"),
        ("", "help"),
        ("find", "find"),
        ("hello there", "help"),
        ("random words", "help"),
    ],
)
def test_other_commands(text, kind):
    assert parse(text, ROOMS).kind == kind


def test_routine_by_name():
    intent = parse("run after dinner", ROOMS, ROUTINES)
    assert intent.kind == "routine" and intent.routine.id == 1
    assert parse("After dinner", ROOMS, ROUTINES).kind == "routine"


def test_match_rooms_with_default_names():
    rooms = [Room(16, "Room 16"), Room(17, "Room 17")]
    matched, unknown = match_rooms("room 17", rooms)
    assert [r.segment_id for r in matched] == [17] and unknown == []


class FakeRobot:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    async def rooms(self):
        if self.fail:
            raise RobotError("The robot isn't answering.")
        return ROOMS

    async def routines(self):
        return ROUTINES

    async def status(self):
        return Status(state="charging", battery=87, error="none", cleaning=False)

    async def clean_all(self):
        self.calls.append(("clean_all",))

    async def clean_rooms(self, ids):
        self.calls.append(("clean_rooms", ids))

    async def pause(self):
        self.calls.append(("pause",))

    async def go_home(self):
        self.calls.append(("home",))

    async def find(self):
        self.calls.append(("find",))

    async def run_routine(self, rid):
        self.calls.append(("routine", rid))

    async def close(self):
        pass

    async def resume(self):
        self.calls.append(("resume",))
        return self.paused

    paused = True


def run(text, robot):
    return asyncio.run(handle_text(text, robot))


def test_handle_text_clean_rooms():
    robot = FakeRobot()
    reply = run("clean kitchen and living room", robot)
    assert robot.calls == [("clean_rooms", [16, 17])]
    assert reply == "Cleaning Kitchen + Living Room."


def test_handle_text_status():
    assert run("status", FakeRobot()) == "Charging, battery 87%"


def test_handle_text_unknown_room_does_nothing():
    robot = FakeRobot()
    reply = run("clean garage", robot)
    assert robot.calls == []
    assert "garage" in reply and "Kitchen" in reply


def test_handle_text_robot_offline():
    assert run("clean", FakeRobot(fail=True)) == "The robot isn't answering."


@pytest.mark.parametrize("text", ["resume", "Continue", "carry on", "keep going", "unpause"])
def test_resume_intent(text):
    assert parse(text, ROOMS).kind == "resume"


def test_handle_text_resume():
    robot = FakeRobot()
    assert run("resume", robot) == "Carrying on where it stopped."
    robot.paused = False
    assert "nothing paused" in run("resume", robot)


def test_stop_reply_mentions_resume():
    assert "RESUME" in run("stop", FakeRobot())
