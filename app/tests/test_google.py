# Google Calendar sync against a fake Calendar API that answers with the documented
# status codes: create once, update in place, remove dropped events.
import json
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import requests
from conftest import fake_session

from uofg_schedule_exporter import google_calendar

API = "https://www.googleapis.com/calendar/v3/"


class FakeCalendarApi:
    def __init__(self):
        self.calendars = {}
        self.reject_summary = None
        self.timeout_summary = None

    def handle(self, method, url, headers, body):
        assert url.startswith(API)
        parts = urlsplit(url)
        path = unquote(parts.path.removeprefix("/calendar/v3/"))

        if method == "POST" and path == "calendars":
            calendar_id = f"cal-{len(self.calendars) + 1}"
            self.calendars[calendar_id] = {**body, "events": {}}
            return 200, {"id": calendar_id}
        _, calendar_id, *rest = path.split("/")

        if calendar_id not in self.calendars:
            return 404, {"error": {"message": "Not Found"}}
        if not rest:
            return 200, {"id": calendar_id}
        events = self.calendars[calendar_id]["events"]
        event_id = rest[1] if len(rest) > 1 else None

        if method == "POST":
            if body["summary"] == self.timeout_summary:
                raise requests.Timeout("Read timed out.")
            if body["summary"] == self.reject_summary:
                return 400, {"error": {"message": "Bad Request"}}
            if body["id"] in events:
                return 409, {"error": {"message": "The identifier already exists."}}
            events[body["id"]] = body
            return 200, body
        if method == "PUT":
            events[event_id] = {"id": event_id, **body}
            return 200, body
        if method == "DELETE":
            if events.pop(event_id, None) is None:
                return 410, {"error": {"message": "Resource has been deleted"}}
            return 204, None
        name, value = parse_qs(parts.query)["privateExtendedProperty"][0].split("=")
        items = [e for e in events.values() if e["extendedProperties"]["private"].get(name) == value]
        return 200, {"items": items}

    def events_in(self, calendar_id):
        return list(self.calendars[calendar_id]["events"].values())


@pytest.fixture
def api(res):
    return FakeCalendarApi()


@pytest.fixture
def run(api):
    def run(events, terms):
        return google_calendar.import_events(fake_session(api.handle), events, terms)

    return run


def test_creates_the_calendar_once_and_remembers_it(api, run, fall, winter):
    run(fall, ["F25"])
    run(winter, ["W26"])

    assert list(api.calendars) == ["cal-1"]
    assert api.calendars["cal-1"]["summary"] == "UofG Schedule"
    assert api.calendars["cal-1"]["timeZone"] == "America/Toronto"
    assert google_calendar.CALENDAR_ID_PATH.read_text() == "cal-1"


def test_sends_each_event_with_its_rule_skipped_and_make_up_dates(api, run, fall):
    result = run(fall, ["F25"])

    assert result == {"created": len(fall), "updated": 0, "removed": 0, "errors": []}
    lab = next(e for e in api.events_in("cal-1") if e["start"]["dateTime"] == "2025-09-08T15:30:00")
    assert len(lab["id"]) == 64
    assert int(lab["id"], 16) >= 0
    assert lab["summary"] == "LAB ENGG*1020*01"
    assert lab["location"] == "THRN 2307"
    assert lab["end"] == {
        "dateTime": "2025-09-08T17:20:00",
        "timeZone": "America/Toronto",
    }
    assert lab["status"] == "confirmed"
    assert lab["extendedProperties"] == {"private": {"uofgTerm": "F25"}}
    assert lab["recurrence"] == [
        "RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20251129T045959Z",
        "EXDATE;TZID=America/Toronto:20251013T153000",
        "RDATE;TZID=America/Toronto:20251128T153000",
    ]


def test_updates_events_on_a_re_run_instead_of_duplicating(api, run, fall):
    run(fall, ["F25"])
    result = run(fall, ["F25"])

    assert (result["created"], result["updated"], result["removed"]) == (
        0,
        len(fall),
        0,
    )
    assert len(api.events_in("cal-1")) == len(fall)


def test_removes_dropped_events_and_leaves_other_terms(api, run, fall, winter):
    run(fall + winter, ["F25", "W26"])
    dropped = [e for e in fall if "ENGG*1010" not in e.summary]

    result = run(dropped, ["F25"])

    assert result["removed"] == len(fall) - len(dropped)
    summaries = [e["summary"] for e in api.events_in("cal-1")]
    assert not any("ENGG*1010" in s for s in summaries)
    assert len([s for s in summaries if "CIS*" in s]) == len(winter)


def test_makes_a_new_calendar_when_the_saved_one_was_deleted(api, run, winter):
    google_calendar.CALENDAR_ID_PATH.write_text("deleted-calendar")

    run(winter, ["W26"])

    assert google_calendar.CALENDAR_ID_PATH.read_text() == "cal-1"
    assert len(api.events_in("cal-1")) == len(winter)


def test_reports_an_event_google_rejects_and_keeps_going(api, run, winter):
    api.reject_summary = "LAB CIS*1000*0204"

    result = run(winter, ["W26"])

    assert result["errors"] == [{"summary": "LAB CIS*1000*0204", "error": "Bad Request"}]
    assert result["created"] == len(winter) - 1


def test_ignores_a_saved_sign_in_without_the_calendar_scope(res):
    google_calendar.TOKEN_PATH.write_text(
        json.dumps(
            {
                "token": "old",
                "refresh_token": "refresh",
                "client_id": "client",
                "client_secret": "secret",
                "scopes": ["https://www.googleapis.com/auth/calendar"],
            }
        )
    )

    assert google_calendar._stored_credentials() is None


def test_records_a_network_timeout_and_keeps_going(api, run, winter):
    api.timeout_summary = "LAB CIS*1000*0204"

    result = run(winter, ["W26"])

    assert [e["summary"] for e in result["errors"]] == ["LAB CIS*1000*0204"]
    assert result["created"] == len(winter) - 1
