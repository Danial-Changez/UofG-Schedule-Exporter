# Google provider: writes schedule events to a "UofG Schedule" calendar the
# app creates. Event ids come from each event's UID, so a re-run updates
# events in place and removes the ones a term no longer has.
import hashlib
import logging
import re
from collections.abc import Callable
from urllib.parse import quote

import requests
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from . import RES_DIR
from .schedule import TIME_ZONE, Event, recurrence_lines

API = "https://www.googleapis.com/calendar/v3"
SCOPES = ["https://www.googleapis.com/auth/calendar.app.created"]
CALENDAR_NAME = "UofG Schedule"
TERM_PROPERTY = "uofgTerm"
CREDENTIALS_PATH = RES_DIR / "credentials.json"
TOKEN_PATH = RES_DIR / "token.json"
CALENDAR_ID_PATH = RES_DIR / "google_calendar_id.txt"
TIMEOUT = 15

log = logging.getLogger(__name__)


class GoogleApiError(Exception):
    def __init__(self, response: requests.Response):
        match = re.search(r'"message":\s*"([^"]*)"', response.text)
        super().__init__(match[1] if match else f"Google Calendar returned {response.status_code}")
        self.status = response.status_code


def _stored_credentials() -> Credentials | None:
    if not TOKEN_PATH.exists():
        return None
    creds = Credentials.from_authorized_user_file(str(TOKEN_PATH))

    if not creds.has_scopes(SCOPES):
        return None
    if creds.valid:
        return creds
    try:
        creds.refresh(Request())
    except RefreshError as e:
        log.warning("The saved Google sign-in has expired, signing in again: %s", e)
        return None
    return creds


def sign_in() -> AuthorizedSession:
    if not CREDENTIALS_PATH.exists():
        raise FileNotFoundError(f"Save your Google OAuth client file as {CREDENTIALS_PATH} first.")
    creds = _stored_credentials()

    if creds is None:
        flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), SCOPES)
        creds = flow.run_local_server(port=0, timeout_seconds=300)
    TOKEN_PATH.touch(mode=0o600)
    TOKEN_PATH.chmod(0o600)
    TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
    return AuthorizedSession(creds)


def _request(session, method: str, path: str, body=None, params=None):
    response = session.request(method, f"{API}/{path}", json=body, params=params, timeout=TIMEOUT)

    if not response.ok:
        raise GoogleApiError(response)
    return response.json() if response.content else None


def _schedule_calendar(session) -> str:
    saved = CALENDAR_ID_PATH.read_text().strip() if CALENDAR_ID_PATH.exists() else ""

    if saved:
        try:
            _request(session, "GET", f"calendars/{quote(saved, safe='')}")
            return saved
        except GoogleApiError as e:
            if e.status not in (403, 404):
                raise
            log.warning("The saved Google calendar is gone, creating a new one.")
    created = _request(session, "POST", "calendars", {"summary": CALENDAR_NAME, "timeZone": TIME_ZONE})
    CALENDAR_ID_PATH.parent.mkdir(parents=True, exist_ok=True)
    CALENDAR_ID_PATH.write_text(created["id"])
    return created["id"]


def _to_resource(event: Event) -> dict:
    resource = {
        "summary": event.summary,
        "description": event.description,
        "location": event.location,
        "start": {"dateTime": event.start, "timeZone": TIME_ZONE},
        "end": {"dateTime": event.end, "timeZone": TIME_ZONE},
        "status": "confirmed",
        "extendedProperties": {"private": {TERM_PROPERTY: event.term_code}},
    }
    recurrence = recurrence_lines(event)

    if recurrence:
        resource["recurrence"] = recurrence
    return resource


def _upsert(session, path: str, event_id: str, resource: dict) -> str:
    try:
        _request(session, "POST", path, {"id": event_id, **resource})
        return "created"
    except GoogleApiError as e:
        if e.status != 409:
            raise
        log.debug("Event %s exists, updating it.", event_id)
    _request(session, "PUT", f"{path}/{event_id}", resource)
    return "updated"


def _term_event_ids(session, path: str, term: str) -> list[str]:
    ids, page_token = [], ""

    while True:
        params = {
            "privateExtendedProperty": f"{TERM_PROPERTY}={term}",
            "maxResults": 250,
        }

        if page_token:
            params["pageToken"] = page_token
        page = _request(session, "GET", path, params=params)
        ids += [i["id"] for i in page.get("items", []) if not i.get("recurringEventId")]
        page_token = page.get("nextPageToken")

        if not page_token:
            return ids


def import_events(
    session,
    events: list[Event],
    terms: list[str],
    on_progress: Callable[[int], None] = lambda done: None,
) -> dict:
    calendar = _schedule_calendar(session)
    path = f"calendars/{quote(calendar, safe='')}/events"
    result = {"created": 0, "updated": 0, "removed": 0, "errors": []}
    kept = set()

    for index, event in enumerate(events):
        event_id = hashlib.sha256(event.uid.encode()).hexdigest()
        kept.add(event_id)

        try:
            result[_upsert(session, path, event_id, _to_resource(event))] += 1
        except (GoogleApiError, requests.RequestException) as e:
            log.warning("Google rejected %s: %s", event.summary, e)
            result["errors"].append({"summary": event.summary, "error": str(e)})
        on_progress(index + 1)

    for term in terms:
        for event_id in _term_event_ids(session, path, term):
            if event_id in kept:
                continue
            try:
                _request(session, "DELETE", f"{path}/{event_id}")
                result["removed"] += 1
            except GoogleApiError as e:
                if e.status != 410:
                    raise
                log.debug("Event %s was already deleted.", event_id)
    return result
