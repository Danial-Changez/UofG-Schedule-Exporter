# Work the window runs on worker threads: reading the schedule in Chrome and
# exporting the ticked terms. Each job reports through `post`, and `describe`
# turns a job into the status and text the window shows.
import logging
import threading
from collections.abc import Callable
from datetime import date

import msal
import requests
from google_auth_oauthlib.flow import WSGITimeoutError

from . import APP_DIR, RES_DIR, google_calendar, outlook_calendar
from .ics import to_ics
from .schedule import Term, build_events, list_terms
from .webadvisor import fetch_schedule

ICS_PATH = RES_DIR / "Schedule.ics"
PROVIDERS = {"google": google_calendar, "outlook": outlook_calendar}
TARGETS = {"google": "Google Calendar", "outlook": "Outlook", "ics": ".ics file"}
BUSY = ("signing-in", "running")

log = logging.getLogger(__name__)


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def term_choices(raw: dict, today: date) -> tuple[list[Term], list[Term]]:
    with_classes = {event.term_code for event in build_events(raw)}
    terms = [term for term in reversed(list_terms(raw)) if term.code in with_classes]
    current = [term for term in terms if term.last_day >= today.isoformat()]
    earlier = [term for term in terms if term.last_day < today.isoformat()]
    return current, earlier


def summarize(target: str, result: dict) -> str:
    if target == "ics":
        folder = ICS_PATH.parent
        shown = folder.relative_to(APP_DIR.parent).as_posix() if folder.is_relative_to(APP_DIR.parent) else folder
        return f"{plural(result['events'], 'event')} saved to {ICS_PATH.name}.\nFind it in {shown}."
    parts = [
        f"{result[key]} {label}"
        for key, label in (
            ("created", "added"),
            ("updated", "updated"),
            ("removed", "removed"),
        )
        if result.get(key)
    ]
    text = f"{', '.join(parts) or 'Nothing changed'}."

    if result.get("errors"):
        failed = ", ".join(error["summary"] for error in result["errors"])
        text += f" Not added: {failed}."
    return text


def describe(target: str, job: dict) -> tuple[str, str, str]:
    status = job["status"]

    if status == "signing-in":
        return "running", "Signing in", "Finish signing in in your browser."
    if status == "running":
        return "running", "Adding", f"{job['done']} of {job['total']} events"
    if status == "failed":
        return "failed", "Failed", job["error"]
    if job["result"].get("errors"):
        return "partial", "Partly done", summarize(target, job["result"])
    return "done", "Done", summarize(target, job["result"])


def friendly(error: Exception) -> str:
    if isinstance(error, (msal.BrowserInteractionTimeoutError, WSGITimeoutError)):
        return "Sign-in timed out. Try again."
    if isinstance(error, requests.RequestException):
        return "Could not reach the calendar. Check your connection and try again."
    known = (
        RuntimeError,
        FileNotFoundError,
        google_calendar.GoogleApiError,
        outlook_calendar.GraphError,
    )

    if isinstance(error, known):
        return str(error)
    return "Something went wrong. The details are in the terminal."


def export(target: str, raw: dict, codes: list[str], report: Callable[[dict], None]) -> None:
    events = build_events(raw, codes)

    if target == "ics":
        ICS_PATH.parent.mkdir(parents=True, exist_ok=True)
        ICS_PATH.write_text(to_ics(events), encoding="utf-8", newline="")
        report({"status": "done", "result": {"events": len(events)}})
        return
    provider = PROVIDERS[target]
    report({"status": "signing-in"})
    session = provider.sign_in()
    job = {"status": "running", "done": 0, "total": len(events)}
    report(job)
    result = provider.import_events(session, events, codes, lambda done: report({**job, "done": done}))
    report({"status": "done", "result": result})


def run_export(target: str, raw: dict, codes: list[str], post: Callable[[str, dict], None]) -> None:
    try:
        export(target, raw, codes, lambda job: post(target, job))
    except Exception as e:
        log.exception("%s export failed", TARGETS[target])
        post(target, {"status": "failed", "error": friendly(e)})


def read_schedule(
    window: tuple[int, int, int, int],
    closing: threading.Event,
    post: Callable[[str, dict], None],
) -> None:
    try:
        raw = fetch_schedule(window, closing)

        if raw is None:
            return
        current, earlier = term_choices(raw, date.today())
    except Exception as e:
        log.exception("Reading the schedule failed")
        post("schedule", {"error": friendly(e)})
        return
    post("schedule", {"raw": raw, "current": current, "earlier": earlier})
