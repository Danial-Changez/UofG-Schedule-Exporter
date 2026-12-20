# Outlook sync against a fake Microsoft Graph that keeps calendars, series and
# instances, and pages its lists, so re-runs and skipped dates are checked end to end.
import re
from datetime import date, timedelta
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

import pytest
import requests
from conftest import fake_session

from uofg_schedule_exporter import EXTENSION_DIR, outlook_calendar

GRAPH = "https://graph.microsoft.com/v1.0/"
PAGE_SIZE = 5
WEEKDAYS = [
    "sunday",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
]
DAY_NAMES = dict(zip(["SU", "MO", "TU", "WE", "TH", "FR", "SA"], WEEKDAYS, strict=True))


def weekly_days(start, end, days_of_week):
    day, last, days = date.fromisoformat(start), date.fromisoformat(end), []

    while day <= last:
        if WEEKDAYS[day.isoweekday() % 7] in days_of_week:
            days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def fail(status, message):
    return status, {"error": {"code": "Fake", "message": message}}


class FakeGraph:
    def __init__(self):
        self.calendars = {}
        self.events = {}
        self.reject_subject = None
        self.timeout_subject = None
        self.page_host = None
        self.foreign_requests = []
        self.next_id = 1

    def new_id(self, prefix):
        self.next_id += 1
        return f"{prefix}-{self.next_id}"

    def page(self, url, items):
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        skip = int(query.get("$skip", ["0"])[0])
        body = {"value": items[skip : skip + PAGE_SIZE]}

        if skip + PAGE_SIZE < len(items):
            query["$skip"] = [str(skip + PAGE_SIZE)]
            body["@odata.nextLink"] = parts._replace(
                netloc=self.page_host or parts.netloc,
                query=urlencode(query, doseq=True, quote_via=quote),
            ).geturl()
        return 200, body

    def create_event(self, calendar_id, resource):
        if resource["subject"] == self.reject_subject:
            return fail(400, "The event is not valid.")
        if resource["subject"] == self.timeout_subject:
            raise requests.Timeout("Read timed out.")
        recurrence = resource.get("recurrence")

        if recurrence and (
            recurrence["range"]["startDate"] != resource["start"]["dateTime"][:10]
            or not recurrence["pattern"].get("firstDayOfWeek")
        ):
            return fail(400, "Recurrence does not match the event start.")
        event_id = self.new_id("event")
        self.events[event_id] = {
            **resource,
            "id": event_id,
            "calendar_id": calendar_id,
            "cancelled": set(),
        }
        return 201, {"id": event_id}

    def instances(self, url, headers, master):
        query = parse_qs(urlsplit(url).query)

        if (
            "startDateTime" not in query
            or "endDateTime" not in query
            or headers.get("Prefer") != 'outlook.timezone="Eastern Standard Time"'
        ):
            return fail(400, "Instances need a window and a time zone.")
        pattern, span = master["recurrence"]["pattern"], master["recurrence"]["range"]
        time = master["start"]["dateTime"][10:]
        items = [
            {
                "id": f"{master['id']}.{day}",
                "start": {"dateTime": f"{day}{time}.0000000"},
            }
            for day in weekly_days(span["startDate"], span["endDate"], pattern["daysOfWeek"])
            if day not in master["cancelled"]
        ]
        return self.page(url, items)

    def handle(self, method, url, headers, body):
        if not url.startswith(GRAPH):
            self.foreign_requests.append(url)
            return fail(404, "Unknown host")
        if headers.get("Authorization") != "Bearer graph-token":
            return fail(401, "Access token is missing or invalid.")
        path = urlsplit(url).path.removeprefix("/v1.0/me/")
        kind, *rest = [unquote(segment) for segment in path.split("/")]
        item_id = rest[0] if rest else None
        child = rest[1] if len(rest) > 1 else None

        if kind == "calendars" and item_id is None and method == "POST":
            if any(c["name"] == body["name"] for c in self.calendars.values()):
                return fail(409, "A folder with the specified name already exists.")
            calendar_id = self.new_id("calendar")
            self.calendars[calendar_id] = body
            return 201, {"id": calendar_id}
        if kind == "calendars" and item_id is None and method == "GET":
            items = [{"id": i, "name": c["name"]} for i, c in self.calendars.items()]
            return self.page(url, items)
        if kind == "calendars":
            if not re.fullmatch(r"calendar-[0-9]+", item_id):
                return fail(400, "Id is malformed.")
            if item_id not in self.calendars:
                return fail(404, "Calendar not found.")
            if method == "GET" and child is None:
                return 200, {"id": item_id}
            if method == "POST" and child == "events":
                return self.create_event(item_id, body)
            if method == "GET" and child == "events":
                return self.page(url, self.term_events(item_id, url))
        if kind == "events" and child == "instances":
            master = self.events.get(item_id)
            return self.instances(url, headers, master) if master else fail(404, "No event.")
        if kind == "events" and method == "DELETE":
            master_id, _, day = item_id.partition(".")

            if master_id not in self.events:
                return fail(404, "No event.")
            if day:
                self.events[master_id]["cancelled"].add(day)
            else:
                del self.events[master_id]
            return 204, None
        return fail(400, f"Unexpected {method} {path}")

    def term_events(self, calendar_id, url):
        filter_text = parse_qs(urlsplit(url).query)["$filter"][0]
        match = re.fullmatch(
            r"singleValueExtendedProperties/Any\(ep: ep/id eq '([^']+)' "
            r"and ep/value eq '((?:[^']|'')+)'\)",
            filter_text,
        )
        wanted = {"id": match[1], "value": match[2].replace("''", "'")}
        return [
            {"id": e["id"]}
            for e in self.events.values()
            if e["calendar_id"] == calendar_id and wanted in e.get("singleValueExtendedProperties", [])
        ]

    def occurrences(self, calendar_id):
        starts = []

        for e in self.events.values():
            if e["calendar_id"] != calendar_id:
                continue
            if "recurrence" not in e:
                starts.append(f"{e['subject']} {e['start']['dateTime']}")
                continue
            pattern, span = e["recurrence"]["pattern"], e["recurrence"]["range"]
            time = e["start"]["dateTime"][10:]
            starts += [
                f"{e['subject']} {day}{time}"
                for day in weekly_days(span["startDate"], span["endDate"], pattern["daysOfWeek"])
                if day not in e["cancelled"]
            ]
        return sorted(starts)


def calendar_file_starts(events):
    starts = []

    for e in events:
        if not e.by_day:
            starts.append(f"{e.summary} {e.start}")
            continue
        time = e.start[10:]
        days = weekly_days(e.start[:10], e.until, [DAY_NAMES[d] for d in e.by_day])
        starts += [
            f"{e.summary} {start}" for start in [d + time for d in days if d + time not in e.exdates] + list(e.rdates)
        ]
    return sorted(starts)


@pytest.fixture
def graph(res):
    return FakeGraph()


@pytest.fixture
def run(graph):
    def run(events, terms):
        session = fake_session(graph.handle)
        session.headers["Authorization"] = "Bearer graph-token"
        return outlook_calendar.import_events(session, events, terms)

    return run


def saved_calendar():
    return outlook_calendar.CALENDAR_ID_PATH.read_text()


def test_puts_every_class_on_the_same_dates_as_the_calendar_file(graph, run, fall, winter):
    result = run(fall + winter, ["F25", "W26"])

    assert result == {"created": len(fall) + len(winter), "removed": 0, "errors": []}
    assert graph.occurrences(saved_calendar()) == calendar_file_starts(fall + winter)


def test_deletes_skipped_dates_and_adds_make_up_days_as_single_events(graph, run, fall):
    run(fall, ["F25"])

    lab = [s for s in graph.occurrences(saved_calendar()) if s.startswith("LAB ENGG*1020*01")]
    assert "LAB ENGG*1020*01 2025-10-13T15:30:00" not in lab
    assert "LAB ENGG*1020*01 2025-11-28T15:30:00" in lab
    make_up = next(e for e in graph.events.values() if e["start"]["dateTime"] == "2025-11-28T15:30:00")
    assert make_up["end"] == {
        "dateTime": "2025-11-28T17:20:00",
        "timeZone": "Eastern Standard Time",
    }
    assert make_up["location"] == {"displayName": "THRN 2307"}
    assert make_up["singleValueExtendedProperties"][0]["value"] == "F25"
    assert "recurrence" not in make_up


def test_replaces_a_terms_events_on_a_re_run_and_leaves_others(graph, run, fall, winter):
    run(fall + winter, ["F25", "W26"])
    fall_items = len([e for e in graph.events.values() if "ENGG" in e["subject"]])
    dropped = [e for e in fall if "ENGG*1010" not in e.summary]

    result = run(dropped, ["F25"])

    assert result["removed"] == fall_items
    assert graph.occurrences(saved_calendar()) == calendar_file_starts(dropped + winter)
    assert len(graph.calendars) == 1


@pytest.mark.parametrize("saved", ["calendar-99", "AAMkAGI2-other-account"])
def test_makes_a_new_calendar_when_the_saved_one_is_unreadable(graph, run, winter, saved):
    outlook_calendar.CALENDAR_ID_PATH.write_text(saved)

    run(winter, ["W26"])

    assert saved_calendar() != saved
    assert graph.calendars[saved_calendar()] == {"name": "UofG Schedule"}


def test_finds_its_calendar_by_name_when_the_saved_id_is_lost(graph, run, winter):
    run(winter, ["W26"])
    calendar = saved_calendar()
    outlook_calendar.CALENDAR_ID_PATH.unlink()

    result = run(winter, ["W26"])

    assert saved_calendar() == calendar
    assert len(graph.calendars) == 1
    assert result["removed"] > 0
    assert graph.occurrences(calendar) == calendar_file_starts(winter)


def test_clears_only_events_in_its_own_calendar(graph, run, winter):
    run(winter, ["W26"])
    graph.calendars["personal"] = {"name": "Personal"}
    graph.events["mine"] = {
        "id": "mine",
        "calendar_id": "personal",
        "subject": "Dentist",
        "singleValueExtendedProperties": [{"id": outlook_calendar.TERM_PROPERTY, "value": "W26"}],
    }

    run(winter, ["W26"])

    assert "mine" in graph.events


def test_never_sends_the_token_to_a_paging_link_on_another_host(graph, run, fall, winter):
    run(fall + winter, ["F25", "W26"])
    graph.page_host = "attacker.example"

    with pytest.raises(RuntimeError, match="link to another host"):
        run(fall, ["F25"])
    assert graph.foreign_requests == []


def test_records_a_network_timeout_and_keeps_going(graph, run, winter):
    graph.timeout_subject = "LAB CIS*1000*0204"

    result = run(winter, ["W26"])

    assert [e["summary"] for e in result["errors"]] == ["LAB CIS*1000*0204"]
    assert result["created"] == len(winter) - 1


def test_reports_an_event_outlook_rejects_and_keeps_going(graph, run, winter):
    graph.reject_subject = "LAB CIS*1000*0204"

    result = run(winter, ["W26"])

    assert result["errors"] == [{"summary": "LAB CIS*1000*0204", "error": "The event is not valid."}]
    assert result["created"] == len(winter) - 1


def test_signs_in_to_the_common_authority_and_stops_when_cancelled(monkeypatch):
    calls = []

    class FakeApp:
        def __init__(self, client_id, authority):
            calls.append((client_id, authority))

        def acquire_token_interactive(self, scopes, **kwargs):
            calls.append((scopes, kwargs["prompt"]))
            return {"error": "access_denied", "error_description": "The user cancelled"}

    monkeypatch.setattr(outlook_calendar.msal, "PublicClientApplication", FakeApp)

    with pytest.raises(RuntimeError, match="The user cancelled"):
        outlook_calendar.sign_in()
    assert calls == [
        (outlook_calendar.CLIENT_ID, "https://login.microsoftonline.com/common"),
        (["Calendars.ReadWrite"], "select_account"),
    ]


def test_uses_the_same_app_calendar_and_property_as_the_extension():
    script = (EXTENSION_DIR / "src" / "outlook.js").read_text("utf-8")

    for value in (outlook_calendar.CLIENT_ID, outlook_calendar.CALENDAR_NAME, outlook_calendar.TERM_PROPERTY):
        assert f'"{value}"' in script, value
