# Reading the schedule, export jobs and the text the window shows for them, run against fakes.
from datetime import date

import pytest
import requests

from uofg_schedule_exporter import jobs


def codes(terms):
    return [term.code for term in terms]


def test_lists_terms_with_classes_newest_first_split_at_today(raw):
    current, earlier = jobs.term_choices(raw, date(2025, 12, 12))
    assert (codes(current), codes(earlier)) == (["F27", "W26", "F25"], [])
    current, earlier = jobs.term_choices(raw, date(2025, 12, 13))
    assert (codes(current), codes(earlier)) == (["F27", "W26"], ["F25"])


class Day(date):
    @classmethod
    def today(cls):
        return cls(2025, 12, 13)


@pytest.mark.parametrize(
    ("page", "posted"),
    [
        ("raw", [("schedule", ["raw", "current", "earlier"], ["F27", "W26"], ["F25"])]),
        (None, []),
        (RuntimeError("Chrome closed before your schedule loaded."), [("schedule", ["error"])]),
    ],
)
def test_posts_the_terms_read_from_the_page(raw, monkeypatch, page, posted):
    def fetch_schedule(window, closing):
        if isinstance(page, Exception):
            raise page
        return raw if page else None

    monkeypatch.setattr(jobs, "fetch_schedule", fetch_schedule)
    monkeypatch.setattr(jobs, "date", Day)
    messages = []
    jobs.read_schedule((0, 0, 0, 0), None, lambda kind, payload: messages.append((kind, payload)))

    if page == "raw":
        assert messages[0][1]["raw"] is raw
        messages = [(kind, list(body), codes(body["current"]), codes(body["earlier"])) for kind, body in messages]
    elif messages:
        assert messages[0][1]["error"] == "Chrome closed before your schedule loaded."
        messages = [(kind, list(body)) for kind, body in messages]
    assert messages == posted


@pytest.mark.parametrize(
    ("job", "shown"),
    [
        ({"status": "signing-in"}, ("running", "Signing in", "Finish signing in in your browser.")),
        ({"status": "running", "done": 2, "total": 9}, ("running", "Adding", "2 of 9 events")),
        ({"status": "failed", "error": "Sign-in timed out."}, ("failed", "Failed", "Sign-in timed out.")),
        ({"status": "done", "result": {"created": 3}}, ("done", "Done", "3 added.")),
    ],
)
def test_describes_each_job_state(job, shown):
    assert jobs.describe("google", job) == shown


def test_summarizes_a_calendar_result():
    assert jobs.summarize("google", {"created": 3, "removed": 2}) == ("3 added, 2 removed.")
    assert jobs.summarize("google", {"created": 1, "updated": 4, "removed": 0}) == "1 added, 4 updated."
    assert jobs.summarize("outlook", {"created": 0, "errors": []}) == ("Nothing changed.")
    failed = {"created": 1, "errors": [{"summary": "LAB X*1", "error": "Bad"}]}
    assert jobs.summarize("google", failed) == "1 added. Not added: LAB X*1."
    assert jobs.describe("google", {"status": "done", "result": failed})[:2] == (
        "partial",
        "Partly done",
    )


def test_saves_the_ics_file_with_crlf_lines(raw, tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "ICS_PATH", tmp_path / "res" / "Schedule.ics")
    reports = []

    jobs.export("ics", raw, ["W26"], reports.append)

    assert reports == [{"status": "done", "result": {"events": 5}}]
    content = jobs.ICS_PATH.read_bytes()
    assert content.count(b"\r\n") == content.count(b"\n")
    folder = tmp_path / "res"
    assert jobs.summarize("ics", reports[0]["result"]) == f"5 events saved to Schedule.ics.\nFind it in {folder}."


def test_names_the_ics_folder_from_the_repository_root():
    assert jobs.summarize("ics", {"events": 1}) == "1 event saved to Schedule.ics.\nFind it in app/res."


class FakeProvider:
    def __init__(self, error=None):
        self.error = error

    def sign_in(self):
        return "session"

    def import_events(self, session, events, terms, on_progress):
        on_progress(1)

        if self.error:
            raise self.error
        return {"created": len(events), "removed": 0, "errors": []}


def run(raw, monkeypatch, provider):
    monkeypatch.setitem(jobs.PROVIDERS, "outlook", provider)
    posted = []
    jobs.run_export("outlook", raw, ["W26"], lambda *message: posted.append(message))
    return [job for _, job in posted]


def test_reports_sign_in_progress_and_the_result(raw, monkeypatch):
    assert run(raw, monkeypatch, FakeProvider()) == [
        {"status": "signing-in"},
        {"status": "running", "done": 0, "total": 5},
        {"status": "running", "done": 1, "total": 5},
        {"status": "done", "result": {"created": 5, "removed": 0, "errors": []}},
    ]


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (requests.Timeout("Read timed out"), "Could not reach the calendar."),
        (RuntimeError("Microsoft sign-in was cancelled."), "sign-in was cancelled"),
        (KeyError("start"), "Something went wrong."),
    ],
)
def test_shows_failures_in_plain_words(raw, monkeypatch, error, text):
    *_, last = run(raw, monkeypatch, FakeProvider(error))
    assert last["status"] == "failed"
    assert text in last["error"]
