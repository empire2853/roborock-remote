"""Turn a text message like "clean kitchen and bedroom" into an action, and run it."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .robot import Robot, RobotError, Room, Routine

HELP_TEXT = (
    "Commands:\n"
    "CLEAN - whole house\n"
    "CLEAN KITCHEN BEDROOM - just those rooms\n"
    "STOP - pause\n"
    "RESUME - carry on after STOP\n"
    "HOME - back to dock\n"
    "STATUS - what it's doing\n"
    "ROOMS - list rooms\n"
    "FIND - make it beep"
)

_STOPWORDS = {"and", "the", "a", "please", "pls", "plz", "only", "just", "then", "&", "+", "room", "rooms", "in", "of"}
_WHOLE_HOUSE = {"all", "everything", "house", "home", "whole", "entire", "everywhere", "full", "apartment"}

_HELP = {"help", "?", "commands", "menu", "hi", "hello", "options"}
_STATUS = {"status", "battery", "state", "doing", "how"}
_ROOMS = {"rooms", "list"}
_RESUME = {"resume", "continue", "unpause", "carry", "keep"}
_PAUSE = {"stop", "pause", "wait", "hold", "halt", "quiet", "enough"}
_HOME = {"home", "dock", "charge", "return", "base", "back"}
_FIND = {"find", "locate", "beep", "where"}
_CLEAN = {"clean", "start", "go", "vacuum", "vac", "mop", "do", "run"}


@dataclass
class Intent:
    kind: str  # help | status | rooms | pause | home | find | clean_all | clean_rooms | routine | unknown_room
    rooms: list[Room] = field(default_factory=list)
    routine: Routine | None = None
    unknown: list[str] = field(default_factory=list)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9?&+']+", text.lower().replace("’", "'"))


def _norm(text: str) -> str:
    return " ".join(_words(text))


def match_rooms(text: str, rooms: list[Room]) -> tuple[list[Room], list[str]]:
    """Find the rooms named in `text`. Returns (matched rooms, words that matched nothing)."""
    # Replace matched text with spaces of the same length, so positions stay valid for ordering.
    remaining = f" {_norm(text)} "
    found: list[tuple[int, Room]] = []

    # 1. Full room names, longest first ("master bedroom" before "bedroom").
    for room in sorted(rooms, key=lambda r: len(r.name), reverse=True):
        name = _norm(room.name)
        pos = remaining.find(f" {name} ") if name else -1
        if pos >= 0:
            found.append((pos, room))
            remaining = remaining[:pos] + " " * (len(name) + 2) + remaining[pos + len(name) + 2 :]

    # 2. Leftover single words: "living" -> "Living Room", "kids" -> "Kid's Room", "master" -> "Master Bedroom".
    unknown: list[str] = []
    for match in re.finditer(r"\S+", remaining):
        word = match.group()
        if word in _STOPWORDS:
            continue
        matched = [room for _, room in found]
        candidates = [r for r in rooms if _word_matches(word, r)]
        new = [r for r in candidates if r not in matched]
        if len(new) == 1:
            found.append((match.start(), new[0]))
        elif candidates and not new:
            continue  # e.g. "kitchen kitchen" - already have it
        else:
            unknown.append(word)  # no match, or ambiguous ("bed" with two bedrooms)

    found.sort(key=lambda item: item[0])  # the order they were mentioned in
    return [room for _, room in found], unknown


def _clean_word(word: str) -> str:
    return word.replace("'", "")


def _word_matches(word: str, room: Room) -> bool:
    stem = _clean_word(word)
    if not stem:
        return False
    for w in map(_clean_word, _words(room.name)):
        if w.startswith(stem):
            return True
        if len(stem) > 3 and stem.endswith("s") and w.startswith(stem[:-1]):  # "bedrooms" -> "bedroom"
            return True
    return False


def parse(text: str, rooms: list[Room], routines: list[Routine] | None = None) -> Intent:
    words = _words(text)
    if not words:
        return Intent("help")
    first, rest = words[0], words[1:]
    rest_text = " ".join(rest)

    # Routines made in the Roborock app: "run kitchen deep clean" / or the exact routine name.
    for routine in routines or []:
        name = _norm(routine.name)
        if name and (_norm(text) == name or (first in {"run", "routine"} and rest_text == name)):
            return Intent("routine", routine=routine)

    if first in _HELP:
        return Intent("help")
    if first in _ROOMS and len(words) <= 2:
        return Intent("rooms")
    if first in _STATUS or _norm(text) in {"what are you doing", "where is it", "is it done"}:
        return Intent("status")
    if first in _FIND and (len(words) == 1 or rest_text in {"it", "robot", "the robot", "are you", "is it", "me"}):
        return Intent("find") if first != "where" else Intent("status")
    if first in _RESUME:
        return Intent("resume")
    if first in _PAUSE:
        return Intent("pause")
    if first in _HOME or (first == "go" and rest[:1] in (["home"], ["back"])) or _norm(text) in {"go to dock", "go dock"}:
        return Intent("home")

    if first in _CLEAN:
        target = rest
    else:
        target = words  # e.g. just "kitchen"

    meaningful = [w for w in target if w not in _STOPWORDS]
    if first in _CLEAN and (not meaningful or set(meaningful) <= _WHOLE_HOUSE):
        return Intent("clean_all")

    matched, unknown = match_rooms(" ".join(target), rooms)
    if matched and not unknown:
        return Intent("clean_rooms", rooms=matched)
    if first in _CLEAN or matched:
        return Intent("unknown_room", rooms=matched, unknown=unknown)
    return Intent("help")


def _room_list(rooms: list[Room]) -> str:
    return ", ".join(r.name for r in rooms) if rooms else "(no rooms found - check the map in the Roborock app)"


async def handle_text(text: str, robot: Robot) -> str:
    """Run a text command and return the reply to send back."""
    try:
        rooms = await robot.rooms()
        try:
            routines = await robot.routines()
        except RobotError:
            routines = []
        intent = parse(text, rooms, routines)

        if intent.kind == "help":
            return HELP_TEXT
        if intent.kind == "rooms":
            return "Rooms: " + _room_list(rooms)
        if intent.kind == "status":
            return (await robot.status()).summary()
        if intent.kind == "pause":
            await robot.pause()
            return "Paused. Text RESUME to carry on, or HOME to send it back to the dock."
        if intent.kind == "resume":
            if await robot.resume():
                return "Carrying on where it stopped."
            return "There's nothing paused to carry on. Text CLEAN to start."
        if intent.kind == "home":
            await robot.go_home()
            return "Going back to the dock."
        if intent.kind == "find":
            await robot.find()
            return "Beeping now so you can find it."
        if intent.kind == "clean_all":
            await robot.clean_all()
            return "Cleaning the whole house."
        if intent.kind == "clean_rooms":
            await robot.clean_rooms([r.segment_id for r in intent.rooms])
            return "Cleaning " + " + ".join(r.name for r in intent.rooms) + "."
        if intent.kind == "routine" and intent.routine:
            await robot.run_routine(intent.routine.id)
            return f"Started: {intent.routine.name}."
        if intent.kind == "unknown_room":
            return f"I don't know the room \"{' '.join(intent.unknown)}\". Rooms: {_room_list(rooms)}"
        return HELP_TEXT
    except RobotError as err:
        return str(err)
