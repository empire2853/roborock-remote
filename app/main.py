"""Web app: a simple page for the laptop, plus endpoints that handle texts."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import gvoice
from .commands import handle_text
from .config import Settings
from .robot import Robot, RobotError

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
_LOGGER = logging.getLogger("roborock_remote")

settings = Settings.from_env()
robot = Robot(settings)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

COOKIE = "robot_session"
SESSION_DAYS = 365
STALE_TEXT_SECONDS = 15 * 60  # ignore texts older than this (don't start cleaning hours later)


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await robot.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


# ---- login (one shared password) ------------------------------------------------


def _sign(value: str) -> str:
    key = (settings.session_secret or settings.web_password).encode()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def _make_session() -> str:
    expires = str(int(time.time()) + SESSION_DAYS * 86400)
    return f"{expires}.{_sign(expires)}"


def _logged_in(request: Request) -> bool:
    if not settings.web_password:
        return False
    value = request.cookies.get(COOKIE, "")
    expires, _, sig = value.partition(".")
    return bool(expires.isdigit() and int(expires) > time.time() and hmac.compare_digest(sig, _sign(expires)))


_failed_logins: list[float] = []


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"error": None})


@app.post("/login")
async def login(request: Request, password: str = Form(...)):
    now = time.time()
    _failed_logins[:] = [t for t in _failed_logins if now - t < 600]
    if len(_failed_logins) >= 10:
        return templates.TemplateResponse(
            request, "login.html", {"error": "Too many tries. Wait 10 minutes."}, status_code=429
        )
    if settings.web_password and secrets.compare_digest(password.strip(), settings.web_password):
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            COOKIE, _make_session(), max_age=SESSION_DAYS * 86400, httponly=True, secure=True, samesite="strict"
        )
        return response
    _failed_logins.append(now)
    await asyncio.sleep(1)
    return templates.TemplateResponse(request, "login.html", {"error": "Wrong password."}, status_code=401)


@app.post("/logout")
async def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE)
    return response


# ---- laptop page -----------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    if not _logged_in(request):
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(request, "index.html", {})


def _require_login(request: Request) -> None:
    if not _logged_in(request):
        raise HTTPException(status_code=401, detail="Please log in again.")


@app.get("/api/state")
async def api_state(request: Request):
    _require_login(request)
    try:
        status, rooms = await robot.status(), await robot.rooms()
        try:
            routines = await robot.routines()
        except RobotError:
            routines = []
    except RobotError as err:
        return JSONResponse({"error": str(err)}, status_code=503)
    return {
        "status": {"text": status.summary(), "battery": status.battery, "cleaning": status.cleaning},
        "rooms": [{"id": r.segment_id, "name": r.name} for r in rooms],
        "routines": [{"id": r.id, "name": r.name} for r in routines],
    }


class Action(BaseModel):
    action: str
    rooms: list[int] = []
    routine_id: int | None = None


@app.post("/api/action")
async def api_action(request: Request, body: Action):
    _require_login(request)
    try:
        if body.action == "clean_all":
            await robot.clean_all()
            message = "Cleaning the whole house."
        elif body.action == "clean_rooms":
            if not body.rooms:
                return JSONResponse({"error": "Tick at least one room first."}, status_code=400)
            names = {r.segment_id: r.name for r in await robot.rooms()}
            await robot.clean_rooms(body.rooms)
            message = "Cleaning " + " + ".join(names.get(i, f"room {i}") for i in body.rooms) + "."
        elif body.action == "pause":
            await robot.pause()
            message = "Paused."
        elif body.action == "resume":
            message = "Carrying on where it stopped." if await robot.resume() else "There's nothing paused to carry on."
        elif body.action == "home":
            await robot.go_home()
            message = "Going back to the dock."
        elif body.action == "find":
            await robot.find()
            message = "Beeping now."
        elif body.action == "routine" and body.routine_id is not None:
            await robot.run_routine(body.routine_id)
            message = "Routine started."
        else:
            return JSONResponse({"error": "Unknown button."}, status_code=400)
    except RobotError as err:
        return JSONResponse({"error": str(err)}, status_code=503)
    return {"message": message}


# ---- texting (Google Voice -> Gmail -> here) ------------------------------------

_text_lock = asyncio.Lock()
_gmail: gvoice.GmailClient | None = None


def _gmail_client() -> gvoice.GmailClient:
    global _gmail
    if _gmail is None:
        _gmail = gvoice.GmailClient(settings)
    return _gmail


def _check_task_token(token: str) -> None:
    if not settings.task_token or not secrets.compare_digest(token, settings.task_token):
        raise HTTPException(status_code=403)


async def process_texts() -> int:
    """Handle every unread Google Voice text. Returns how many were handled."""
    if not settings.texting_enabled:
        return 0
    async with _text_lock:
        gmail = _gmail_client()
        handled = 0
        for msg in await asyncio.to_thread(gmail.new_texts):
            text = gvoice.parse_gmail_message(msg)
            # Mark first, so a crash halfway never makes the robot run the same command twice.
            await asyncio.to_thread(gmail.mark_handled, msg["id"])
            if text is None:
                continue
            if not gvoice.is_allowed(text, settings):
                _LOGGER.warning("Ignoring text from a number that isn't on the allow list")
                continue
            age = time.time() - int(msg.get("internalDate", "0")) / 1000
            if age > STALE_TEXT_SECONDS:
                reply = "Sorry, that text reached me late, so I didn't act on it. Send it again if you still want it."
            else:
                _LOGGER.info("Text command: %r", text.body)
                reply = await handle_text(text.body, robot)
            await asyncio.to_thread(gmail.reply, text, reply)
            handled += 1
        return handled


@app.post("/tasks/gmail-push")
async def gmail_push(token: str = ""):
    """Called by Google Pub/Sub when the Gmail inbox changes."""
    _check_task_token(token)
    try:
        await process_texts()
    except Exception:  # always 2xx so Pub/Sub doesn't hammer us with retries
        _LOGGER.exception("Error while handling texts")
    return Response(status_code=204)


@app.post("/tasks/renew")
async def renew(token: str = ""):
    """Called once a day by Cloud Scheduler: keeps the Gmail notification active and sweeps for missed texts."""
    _check_task_token(token)
    result = await asyncio.to_thread(_gmail_client().watch) if settings.texting_enabled else {}
    handled = await process_texts()
    return {"watch_expires": result.get("expiration"), "handled": handled}


@app.api_route("/tasks/poll", methods=["GET", "POST"])
async def poll(token: str = ""):
    """Called every minute by a free pinger (e.g. cron-job.org) when not using Google Pub/Sub.

    Checks for new texts, and keeps a free host that sleeps when idle awake.
    """
    _check_task_token(token)
    try:
        handled = await process_texts()
    except Exception:
        _LOGGER.exception("Error while handling texts")
        return JSONResponse({"error": "see logs"}, status_code=500)
    return {"handled": handled}


PRIVACY_HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Privacy - Robot vacuum</title>
<style>body{font-family:system-ui,sans-serif;max-width:680px;margin:2rem auto;padding:0 1rem;line-height:1.5}</style>
</head><body><h1>Privacy</h1>
<p>This is a private tool for one household to control its own robot vacuum.</p>
<ul>
<li>It reads text messages that Google Voice forwards to the household's own robot Gmail account,
and replies to them. It ignores and stores nothing from senders who aren't on its allow list.</li>
<li>It does not read any other email, sell or share data, or use it for anything else.</li>
<li>Logins are kept in Google Cloud Secret Manager. Nothing is stored about the people who text it.</li>
<li>Access can be removed at any time at myaccount.google.com, Security, Third-party connections.</li>
</ul></body></html>"""


@app.get("/privacy", response_class=HTMLResponse)
async def privacy():
    return PRIVACY_HTML


@app.get("/healthz")
async def healthz():
    return {"ok": True}
