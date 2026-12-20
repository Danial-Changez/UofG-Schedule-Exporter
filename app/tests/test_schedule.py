# The event model: term dates, make-up days, odd page data, and an event-for-event
# comparison with the extension's JavaScript model through Node.
import json
import subprocess

import pytest

from uofg_schedule_exporter import EXTENSION_DIR
from uofg_schedule_exporter.schedule import (
    Term,
    build_events,
    is_estimated,
    list_terms,
    recurrence_lines,
)


@pytest.fixture(scope="module")
def events(raw):
    return build_events(raw)


@pytest.fixture(scope="module")
def find(events):
    def find(summary, starts_with=""):
        return next(e for e in events if e.summary == summary and e.start.startswith(starts_with))

    return find


def days(dates):
    return [d[:10] for d in dates]


def test_one_event_per_timed_meeting_of_each_registered_section(events):
    assert [f"{e.term_code} {e.summary}" for e in events] == [
        "F25 LEC ENGG*1010*0101",
        "F25 LAB ENGG*1010*0101",
        "F25 EXAM ENGG*1010*0101",
        "F25 LEC ENGG*1020*01",
        "F25 LAB ENGG*1020*01",
        "F25 LAB ENGG*1020*01",
        "F25 SEM ENGG*1020*01",
        "F25 EXAM ENGG*1020*01",
        "F25 EXAM ENGG*1030*DE01",
        "W26 LEC CIS*1000*0204",
        "W26 LAB CIS*1000*0204",
        "W26 EXAM CIS*1000*0204",
        "W26 LEC CIS*1010*0105",
        "W26 LAB CIS*1010*0105",
        "F27 LEC ENGG*1040*0101",
    ]


def test_keeps_only_the_selected_terms(raw):
    assert {e.term_code for e in build_events(raw, ["W26"])} == {"W26"}


def test_starts_a_weekly_meeting_on_its_first_meeting_day(find):
    lecture = find("LEC ENGG*1010*0101")
    assert lecture.start == "2025-09-04T17:30:00"
    assert lecture.end == "2025-09-04T18:50:00"
    assert lecture.by_day == ("TU", "TH")
    assert find("LAB ENGG*1010*0101").start == "2025-09-05T14:30:00"


def test_ends_weekly_meetings_on_the_last_day_of_classes(find):
    assert find("LEC ENGG*1010*0101").until == "2025-11-28"
    assert find("LEC CIS*1000*0204").until == "2026-04-06"


def test_writes_until_as_the_end_of_the_last_day_in_utc(find):
    assert recurrence_lines(find("LEC ENGG*1010*0101"))[0] == ("RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20251129T045959Z")
    assert recurrence_lines(find("LEC CIS*1000*0204"))[0] == ("RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20260407T035959Z")


def test_skips_the_fall_study_break_days(find):
    assert days(find("LEC ENGG*1020*01").exdates) == ["2025-10-13"]
    assert days(find("SEM ENGG*1020*01").exdates) == ["2025-10-14"]


def test_follows_the_f25_make_up_days(find):
    assert days(find("SEM ENGG*1020*01").rdates) == ["2025-11-27"]
    assert days(find("LAB ENGG*1020*01", "2025-09-04").exdates) == ["2025-11-27"]

    monday_lab = find("LAB ENGG*1020*01", "2025-09-08")
    assert days(monday_lab.exdates) == ["2025-10-13"]
    assert monday_lab.rdates == ("2025-11-28T15:30:00",)

    assert days(find("LAB ENGG*1010*0101").exdates) == ["2025-11-28"]


def test_leaves_a_class_alone_on_a_make_up_day_it_meets_on_anyway(find):
    tuesday_thursday = find("LEC ENGG*1010*0101")
    assert days(tuesday_thursday.exdates) == ["2025-10-14"]
    assert tuesday_thursday.rdates == ()


def test_skips_w26_break_and_good_friday_and_runs_fridays_on_apr_6(find):
    mwf = find("LEC CIS*1010*0105")
    assert days(mwf.exdates) == ["2026-02-16", "2026-02-18", "2026-02-20", "2026-04-03"]
    assert mwf.rdates == ()

    assert days(find("LAB CIS*1010*0105").exdates) == ["2026-02-16", "2026-04-06"]

    friday_lab = find("LAB CIS*1000*0204")
    assert days(friday_lab.exdates) == ["2026-02-20", "2026-04-03"]
    assert days(friday_lab.rdates) == ["2026-04-06"]


def test_merges_a_meeting_listed_once_per_room(find):
    assert find("LAB CIS*1000*0204").location == "SSC 1303, SSC 1305"


def test_keeps_exams_as_single_events_saturdays_included(find):
    exam = find("EXAM ENGG*1020*01")
    assert exam.start == "2025-12-06T19:00:00"
    assert exam.end == "2025-12-06T21:00:00"
    assert recurrence_lines(exam) == []


def test_describes_the_course(find):
    assert find("LEC ENGG*1020*01").description == (
        "Sample Circuits\nInstructor(s): B. Instructor, C. Instructor\nCredits: 0.75"
    )


def test_estimates_the_dates_of_an_unlisted_term(find):
    assert is_estimated("F27")
    assert not is_estimated("F25")
    lecture = find("LEC ENGG*1040*0101")
    assert lecture.start == "2027-09-13T10:30:00"
    assert days(lecture.exdates) == ["2027-10-11"]
    assert lecture.until == "2027-12-04"


def test_gives_every_event_a_stable_unique_uid(raw, events):
    uids = [e.uid for e in events]
    assert len(set(uids)) == len(uids)
    assert [e.uid for e in build_events(raw)] == uids
    assert all(uid.replace("-", "").isalnum() for uid in uids)


def test_writes_the_rule_skipped_and_make_up_dates_as_rfc_5545_lines(find):
    assert recurrence_lines(find("LAB ENGG*1020*01", "2025-09-08")) == [
        "RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20251129T045959Z",
        "EXDATE;TZID=America/Toronto:20251013T153000",
        "RDATE;TZID=America/Toronto:20251128T153000",
    ]


def test_lists_each_term(raw):
    assert list_terms(raw) == [
        Term("F25", "Fall 2025", "2025-12-12", 3, False),
        Term("W26", "Winter 2026", "2026-04-21", 2, False),
        Term("F27", "Fall 2027", "2027-12-18", 1, True),
        Term("W28", "Winter 2028", "2028-04-25", 0, True),
    ]


def test_skips_planned_courses_that_have_no_section_yet(raw):
    assert build_events(raw, ["W28"]) == []


@pytest.mark.parametrize("fixture", ["schedule.json", "odd-schedule.json"])
def test_matches_the_extension_event_for_event(fixture):
    extension = EXTENSION_DIR
    page = json.loads((extension / "tests" / "fixtures" / fixture).read_text("utf-8"))
    script = (
        "import fs from 'node:fs';"
        "import { buildEvents, listTerms } from './src/schedule.js';"
        f"const raw = JSON.parse(fs.readFileSync('tests/fixtures/{fixture}'));"
        "console.log(JSON.stringify([buildEvents(raw), listTerms(raw)]));"
    )

    try:
        output = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=extension,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except FileNotFoundError:
        pytest.skip("Node is not installed")
    events, terms = json.loads(output)
    assert [
        {
            "uid": e.uid,
            "termCode": e.term_code,
            "summary": e.summary,
            "description": e.description,
            "location": e.location,
            "start": e.start,
            "end": e.end,
            "byDay": list(e.by_day) if e.by_day else None,
            "until": e.until,
            "exdates": list(e.exdates),
            "rdates": list(e.rdates),
        }
        for e in build_events(page)
    ] == events
    assert [
        {
            "code": t.code,
            "name": t.name,
            "lastDay": t.last_day,
            "courses": t.courses,
            "estimated": t.estimated,
        }
        for t in list_terms(page)
    ] == terms


MEETING = {
    "InstructionalMethod": "LEC",
    "Days": [1],
    "StartTimeHour": 8,
    "StartTimeMinute": 30,
    "EndTimeHour": 9,
    "EndTimeMinute": 20,
    "StartDate": "2025-09-04T00:00:00",
    "EndDate": "2025-12-03T00:00:00",
    "MeetingLocation": "",
}


def page(code, meetings):
    section = {
        "Id": "1",
        "CourseName": "ENGG",
        "Number": "1010",
        "Faculty": [],
        "PlannedMeetings": meetings,
    }
    return {
        "Terms": [
            {
                "Code": code,
                "Description": "Fall 2025",
                "StartDate": "2025-09-04T00:00:00",
                "EndDate": "2025-12-12T00:00:00",
                "ActiveSectionIds": ["1"],
                "PlannedCourses": [{"HasRegisteredSection": True, "Section": section}],
            }
        ]
    }


def test_ignores_terms_whose_code_is_not_a_letter_and_two_digits():
    hostile = page("x') or (subject ne '", [MEETING])
    assert list_terms(hostile) == []
    assert build_events(hostile) == []


@pytest.mark.parametrize("field", ["StartDate", "EndDate", "StartTimeHour", "EndTimeHour"])
def test_skips_meetings_without_dates_or_times(field):
    assert build_events(page("F25", [{**MEETING, field: None}])) == []


def test_gives_meetings_that_differ_only_in_end_time_their_own_uids():
    events = build_events(page("F25", [MEETING, {**MEETING, "EndTimeHour": 10}]))
    assert len({e.uid for e in events}) == 2
