import importlib

import pytest
from fastapi.testclient import TestClient

from tests.test_commands import FakeRobot


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("WEB_PASSWORD", "sunflower")
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    monkeypatch.setenv("TASK_TOKEN", "tok")
    import app.main as main

    main = importlib.reload(main)
    robot = FakeRobot()
    monkeypatch.setattr(main, "robot", robot)
    # TestClient talks plain http; the cookie is marked Secure, so use an https base URL.
    with TestClient(main.app, base_url="https://testserver") as c:
        c.robot = robot
        yield c


def login(client, password="sunflower"):
    return client.post("/login", data={"password": password}, follow_redirects=False)


def test_requires_login(client):
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"
    assert client.get("/api/state").status_code == 401
    assert client.post("/api/action", json={"action": "clean_all"}).status_code == 401
    assert client.robot.calls == []


def test_wrong_password(client):
    assert login(client, "nope").status_code == 401


def test_login_and_use(client):
    assert login(client).status_code == 303
    assert client.get("/").status_code == 200
    state = client.get("/api/state").json()
    assert state["status"]["text"] == "Charging, battery 87%"
    assert {"id": 16, "name": "Kitchen"} in state["rooms"]

    r = client.post("/api/action", json={"action": "clean_rooms", "rooms": [16, 21]})
    assert r.json() == {"message": "Cleaning Kitchen + Hallway."}
    assert client.robot.calls == [("clean_rooms", [16, 21])]

    assert client.post("/api/action", json={"action": "clean_rooms", "rooms": []}).status_code == 400
    assert client.post("/api/action", json={"action": "home"}).json()["message"] == "Going back to the dock."


def test_task_endpoints_need_token(client):
    assert client.post("/tasks/gmail-push").status_code == 403
    assert client.post("/tasks/gmail-push?token=wrong").status_code == 403
    assert client.post("/tasks/gmail-push?token=tok").status_code == 204  # texting not configured: no-op


def test_poll_endpoint(client):
    assert client.get("/tasks/poll").status_code == 403
    assert client.get("/tasks/poll?token=tok").json() == {"handled": 0}


def test_privacy_page_is_public(client):
    r = client.get("/privacy")
    assert r.status_code == 200 and "Privacy" in r.text
