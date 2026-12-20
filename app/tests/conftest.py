# Shared fixtures: the extension's invented schedule page, its fall and winter
# events, a requests adapter that sends every call to a fake API, and a
# temporary res folder so tests never touch the real one.
import json

import pytest
import requests

from uofg_schedule_exporter import EXTENSION_DIR, google_calendar, outlook_calendar
from uofg_schedule_exporter.schedule import build_events

FIXTURE = EXTENSION_DIR / "tests" / "fixtures" / "schedule.json"


@pytest.fixture(scope="session")
def raw():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def fall(raw):
    return build_events(raw, ["F25"])


@pytest.fixture
def winter(raw):
    return build_events(raw, ["W26"])


class FakeAdapter(requests.adapters.BaseAdapter):
    def __init__(self, handle):
        super().__init__()
        self.handle = handle

    def send(self, request, **kwargs):
        body = json.loads(request.body) if request.body else None
        status, reply = self.handle(request.method, request.url, request.headers, body)
        response = requests.Response()
        response.status_code = status
        response._content = b"" if reply is None else json.dumps(reply).encode()
        response.url = request.url
        response.request = request
        return response

    def close(self):
        pass


def fake_session(handle) -> requests.Session:
    session = requests.Session()
    session.mount("https://", FakeAdapter(handle))
    return session


@pytest.fixture
def res(tmp_path, monkeypatch):
    folder = tmp_path / "res"
    folder.mkdir()

    for module, name in [
        (google_calendar, "CREDENTIALS_PATH"),
        (google_calendar, "TOKEN_PATH"),
        (google_calendar, "CALENDAR_ID_PATH"),
        (outlook_calendar, "CALENDAR_ID_PATH"),
    ]:
        monkeypatch.setattr(module, name, folder / getattr(module, name).name)
    return folder
