# The .ics writer: RFC 5545 escaping, folding, CRLF lines and the time zone block.
from dataclasses import replace
from datetime import datetime, timezone

from uofg_schedule_exporter.ics import to_ics
from uofg_schedule_exporter.schedule import Event, build_events

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
LECTURE = Event(
    uid="F25-1-LEC",
    term_code="F25",
    summary="LEC ENGG*1010*0101",
    description="Sample; Systems\nInstructor(s): Smith, Jo\\Lee",
    location="THRN 1307, RICH 1532",
    start="2025-09-04T17:30:00",
    end="2025-09-04T18:50:00",
    by_day=("TU", "TH"),
    until="2025-11-28",
    exdates=("2025-10-14T17:30:00",),
)


def unfold(ics):
    return ics.replace("\r\n ", "").split("\r\n")


def test_ends_every_line_with_crlf(raw):
    ics = to_ics(build_events(raw), NOW)
    assert ics.endswith("END:VCALENDAR\r\n")
    assert "\r" not in ics.replace("\r\n", "")
    assert "\n" not in ics.replace("\r\n", "")


def test_folds_long_lines_at_75_octets_and_unfolds_back():
    ics = to_ics([replace(LECTURE, description="é" * 60)], NOW)
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    assert f"DESCRIPTION:{'é' * 60}" in unfold(ics)


def test_escapes_commas_semicolons_backslashes_and_line_breaks():
    lines = unfold(to_ics([LECTURE], NOW))
    assert "LOCATION:THRN 1307\\, RICH 1532" in lines
    assert "DESCRIPTION:Sample\\; Systems\\nInstructor(s): Smith\\, Jo\\\\Lee" in lines
    bare_return = unfold(to_ics([replace(LECTURE, location="A\rB")], NOW))
    assert "LOCATION:A\\nB" in bare_return


def test_writes_times_in_toronto_with_a_matching_vtimezone():
    lines = unfold(to_ics([LECTURE], NOW))
    assert "TZID:America/Toronto" in lines
    assert "DTSTART;TZID=America/Toronto:20250904T173000" in lines
    assert "DTEND;TZID=America/Toronto:20250904T185000" in lines
    assert "RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20251129T045959Z" in lines
    assert "EXDATE;TZID=America/Toronto:20251014T173000" in lines
    assert "DTSTAMP:20260102T030405Z" in lines


def test_keeps_each_uid_across_exports(raw):
    def uids(ics):
        return [line for line in unfold(ics) if line.startswith("UID:")]

    first = uids(to_ics(build_events(raw), NOW))
    assert len(first) == 15
    assert uids(to_ics(build_events(raw))) == first
