# Outlook provider: signs in to Microsoft in the browser and writes schedule
# events to a "UofG Schedule" calendar through Microsoft Graph. Graph cannot
# take event ids from the client, so a re-run deletes the exported terms'
# events and writes them again. Graph has no EXDATE or RDATE: skipped dates
# are deleted occurrences and make-up dates are single events.
import logging
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from urllib.parse import quote, urlencode

import msal
import requests

from . import RES_DIR
from .schedule import Event

CLIENT_ID = "3751d727-01d8-4cf3-8b3b-895f9e107b66"
AUTHORITY = "https://login.microsoftonline.com/common"
GRAPH = "https://graph.microsoft.com/v1.0"
SCOPES = ["Calendars.ReadWrite"]
TIME_ZONE = "Eastern Standard Time"
CALENDAR_NAME = "UofG Schedule"
CALENDAR_ID_PATH = RES_DIR / "outlook_calendar_id.txt"
TERM_PROPERTY = "String {cca0eb65-ae62-4445-85db-40dc6dd35f2d} Name uofgTerm"
WEEKDAYS = {
    "SU": "sunday",
    "MO": "monday",
    "TU": "tuesday",
    "WE": "wednesday",
    "TH": "thursday",
    "FR": "friday",
    "SA": "saturday",
}
TIMEOUT = 15

log = logging.getLogger(__name__)


class GraphError(Exception):
    def __init__(self, response: requests.Response):
        match = re.search(r'"message":\s*"([^"]*)"', response.text)
        super().__init__(match[1] if match else f"Microsoft Graph returned {response.status_code}")
        self.status = response.status_code


def sign_in() -> requests.Session:
    app = msal.PublicClientApplication(CLIENT_ID, authority=AUTHORITY)
    result = app.acquire_token_interactive(SCOPES, prompt="select_account", timeout=300)

    if "access_token" not in result:
        raise RuntimeError(result.get("error_description") or "Microsoft sign-in was cancelled.")
    session = requests.Session()
    session.headers["Authorization"] = f"Bearer {result['access_token']}"
    return session


def _request(session, method: str, path: str, body=None, headers=None):
    url = path if path.startswith(f"{GRAPH}/") else f"{GRAPH}/{path}"
    response = session.request(method, url, json=body, headers=headers, timeout=TIMEOUT)

    if not response.ok:
        raise GraphError(response)
    return response.json() if response.content else None


def _query(params: dict) -> str:
    return urlencode(params, quote_via=quote)


def _list_all(session, path: str, headers=None) -> list[dict]:
    items, next_link = [], path

    while next_link:
        page = _request(session, "GET", next_link, headers=headers)
        items += page["value"]
        next_link = page.get("@odata.nextLink")

        if next_link and not next_link.startswith(f"{GRAPH}/"):
            raise RuntimeError("Microsoft Graph returned a link to another host.")
    return items


def _schedule_calendar(session) -> str:
    saved = CALENDAR_ID_PATH.read_text().strip() if CALENDAR_ID_PATH.exists() else ""

    if saved:
        try:
            _request(session, "GET", f"me/calendars/{quote(saved, safe='')}")
            return saved
        except GraphError as e:
            if e.status not in (400, 403, 404):
                raise
            log.warning(
                "Saved Outlook calendar unreadable (%s), looking it up by name.",
                e.status,
            )
    calendars = _list_all(session, f"me/calendars?{_query({'$select': 'id,name'})}")
    calendar_id = (
        next((c["id"] for c in calendars if c["name"] == CALENDAR_NAME), None)
        or _request(session, "POST", "me/calendars", {"name": CALENDAR_NAME})["id"]
    )
    CALENDAR_ID_PATH.parent.mkdir(parents=True, exist_ok=True)
    CALENDAR_ID_PATH.write_text(calendar_id)
    return calendar_id


def _clear_terms(session, calendar_path: str, terms: list[str]) -> int:
    removed = 0

    for term in terms:
        value = str(term).replace("'", "''")
        query = _query(
            {
                "$filter": f"singleValueExtendedProperties/Any(ep: ep/id eq "
                f"'{TERM_PROPERTY}' and ep/value eq '{value}')",
                "$select": "id",
            }
        )

        for item in _list_all(session, f"{calendar_path}?{query}"):
            _request(session, "DELETE", f"me/events/{quote(item['id'], safe='')}")
            removed += 1
    return removed


def _to_resource(event: Event) -> dict:
    resource = {
        "subject": event.summary,
        "body": {"contentType": "text", "content": event.description},
        "location": {"displayName": event.location},
        "start": {"dateTime": event.start, "timeZone": TIME_ZONE},
        "end": {"dateTime": event.end, "timeZone": TIME_ZONE},
        "singleValueExtendedProperties": [{"id": TERM_PROPERTY, "value": event.term_code}],
    }

    if event.by_day:
        resource["recurrence"] = {
            "pattern": {
                "type": "weekly",
                "interval": 1,
                "daysOfWeek": [WEEKDAYS[code] for code in event.by_day],
                "firstDayOfWeek": "sunday",
            },
            "range": {
                "type": "endDate",
                "startDate": event.start[:10],
                "endDate": event.until,
                "recurrenceTimeZone": TIME_ZONE,
            },
        }
    return resource


def _delete_skipped_dates(session, series_id: str, event: Event) -> None:
    skipped = {d[:10] for d in event.exdates}
    first = date.fromisoformat(event.start[:10]) - timedelta(days=1)
    last = date.fromisoformat(event.until) + timedelta(days=2)
    query = _query(
        {
            "startDateTime": f"{first}T00:00:00Z",
            "endDateTime": f"{last}T00:00:00Z",
            "$select": "start",
        }
    )
    instances = _list_all(
        session,
        f"me/events/{quote(series_id, safe='')}/instances?{query}",
        {"Prefer": f'outlook.timezone="{TIME_ZONE}"'},
    )

    for instance in instances:
        if instance["start"]["dateTime"][:10] in skipped:
            _request(session, "DELETE", f"me/events/{quote(instance['id'], safe='')}")


def _write_event(session, path: str, event: Event) -> None:
    series = _request(session, "POST", path, _to_resource(event))

    if event.exdates:
        _delete_skipped_dates(session, series["id"], event)
    end_time = event.end[10:]

    for start in event.rdates:
        single = replace(event, by_day=None, start=start, end=start[:10] + end_time)
        _request(session, "POST", path, _to_resource(single))


def import_events(
    session,
    events: list[Event],
    terms: list[str],
    on_progress: Callable[[int], None] = lambda done: None,
) -> dict:
    calendar = _schedule_calendar(session)
    path = f"me/calendars/{quote(calendar, safe='')}/events"
    result = {
        "created": 0,
        "removed": _clear_terms(session, path, terms),
        "errors": [],
    }

    for index, event in enumerate(events):
        try:
            _write_event(session, path, event)
            result["created"] += 1
        except (GraphError, requests.RequestException) as e:
            log.warning("Outlook rejected %s: %s", event.summary, e)
            result["errors"].append({"summary": event.summary, "error": str(e)})
        on_progress(index + 1)
    return result
