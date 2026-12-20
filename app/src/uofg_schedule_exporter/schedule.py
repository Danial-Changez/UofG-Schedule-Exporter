# Schedule model: turns the WebAdvisor `result` object into calendar events.
# Each weekly meeting gets a rule, the dates it skips and the make-up dates it
# gains, from the extension's academic-dates.json or estimated rules for terms
# not listed there.
import json
import logging
import math
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import EXTENSION_DIR

TIME_ZONE = "America/Toronto"
DATES_PATH = EXTENSION_DIR / "src" / "academic-dates.json"
ACADEMIC_TERMS = json.loads(DATES_PATH.read_text(encoding="utf-8"))["terms"]
BYDAY = ["SU", "MO", "TU", "WE", "TH", "FR", "SA"]
TERM_CODE = re.compile(r"[A-Z][0-9]{2}")
DAY_PREFIX = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Event:
    uid: str
    term_code: str
    summary: str
    description: str
    location: str
    start: str
    end: str
    by_day: tuple[str, ...] | None = None
    until: str | None = None
    exdates: tuple[str, ...] = ()
    rdates: tuple[str, ...] = ()


@dataclass(frozen=True)
class Term:
    code: str
    name: str
    last_day: str
    courses: int
    estimated: bool


def _day(iso: str) -> date:
    return date.fromisoformat(iso[:10])


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _js_number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _js_string(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return _js_number(value)
    if isinstance(value, list):
        return ",".join("" if item is None else _js_string(item) for item in value)
    if isinstance(value, dict):
        return "[object Object]"
    return str(value)


def _text(value) -> str:
    return "" if value is None else _js_string(value)


def _is_int(value, low: int, high: int) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and float(value).is_integer()
        and low <= value <= high
    )


def _is_day(value) -> bool:
    if not isinstance(value, str) or not DAY_PREFIX.match(value):
        return False
    try:
        date.fromisoformat(value[:10])
    except ValueError:
        log.debug("Skipping %r, which is not a calendar day", value)
        return False
    return True


def _is_timed_meeting(m) -> bool:
    return (
        isinstance(m, dict)
        and _is_int(m.get("StartTimeHour"), 0, 23)
        and _is_int(m.get("EndTimeHour"), 0, 23)
        and (m.get("StartTimeMinute") is None or _is_int(m["StartTimeMinute"], 0, 59))
        and (m.get("EndTimeMinute") is None or _is_int(m["EndTimeMinute"], 0, 59))
        and _is_day(m.get("StartDate"))
        and _is_day(m.get("EndDate"))
    )


def _weekday(day: date) -> int:
    return day.isoweekday() % 7


def compact(local: str) -> str:
    return local.replace("-", "").replace(":", "")


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - _weekday(first)) % 7 + (n - 1) * 7)


def _estimated_calendar(term: dict) -> dict:
    classes_start = _day(term["StartDate"])
    classes_end = _day(term["EndDate"]) - timedelta(days=14)
    no_classes = []

    for year in sorted({classes_start.year, classes_end.year}):
        thanksgiving = _nth_weekday(year, 10, 1, 2)
        family_day = _nth_weekday(year, 2, 1, 3)
        no_classes += [thanksgiving, thanksgiving + timedelta(days=1)]
        no_classes += [family_day + timedelta(days=i) for i in range(5)]
    return {
        "classesStart": classes_start.isoformat(),
        "classesEnd": classes_end.isoformat(),
        "noClasses": [d.isoformat() for d in no_classes],
        "makeUpDays": {},
    }


def is_estimated(term_code: str) -> bool:
    return term_code not in ACADEMIC_TERMS


def _end_of_day_utc(day: str) -> str:
    local = datetime.combine(date.fromisoformat(day), time(23, 59, 59))
    utc = local.replace(tzinfo=ZoneInfo(TIME_ZONE)).astimezone(timezone.utc)
    return utc.strftime("%Y%m%dT%H%M%SZ")


def _valid_terms(raw) -> list[dict]:
    terms = _list(raw.get("Terms")) if isinstance(raw, dict) else []
    return [
        {**term, "Code": _js_string(term.get("Code"))}
        for term in terms
        if isinstance(term, dict)
        and TERM_CODE.fullmatch(_js_string(term.get("Code")))
        and _is_day(term.get("StartDate"))
        and _is_day(term.get("EndDate"))
    ]


def _registered_sections(term: dict) -> list[dict]:
    planned = [
        p for p in _list(term.get("PlannedCourses")) if isinstance(p, dict) and isinstance(p.get("Section"), dict)
    ]
    active = {_js_string(i) for i in _list(term.get("ActiveSectionIds"))}

    if active:
        return [p for p in planned if _js_string(p["Section"].get("Id")) in active]
    registered = [p for p in planned if p.get("HasRegisteredSection")]
    return registered or planned


def _minutes(meeting: dict, edge: str) -> int:
    hour = int(meeting.get(f"{edge}TimeHour") or 0)
    return hour * 60 + int(meeting.get(f"{edge}TimeMinute") or 0)


def _clock(meeting: dict, edge: str) -> str:
    minutes = _minutes(meeting, edge)
    return f"{minutes // 60:02}:{minutes % 60:02}:00"


def _group_meetings(section: dict) -> list[tuple[dict, list[str]]]:
    groups: dict[tuple, tuple[dict, list[str]]] = {}

    for m in _list(section.get("PlannedMeetings")):
        if not _is_timed_meeting(m) or _minutes(m, "End") <= _minutes(m, "Start"):
            continue
        days = [int(d) for d in _list(m.get("Days")) if _is_int(d, 0, 6)]
        key = (
            _text(m.get("InstructionalMethod")),
            tuple(days),
            m.get("StartTimeHour"),
            m.get("StartTimeMinute"),
            m.get("EndTimeHour"),
            m.get("EndTimeMinute"),
            m.get("StartDate"),
            m.get("EndDate"),
        )
        _, rooms = groups.setdefault(key, ({**m, "Days": days}, []))
        room = _text(m.get("MeetingLocation")).strip()

        if room and room not in rooms:
            rooms.append(room)
    return list(groups.values())


def _meeting_dates(meeting: dict, calendar: dict) -> tuple[list[str], list[str], str]:
    days = set(meeting["Days"])
    day = max(_day(meeting["StartDate"]), _day(calendar["classesStart"]))
    last = min(_day(meeting["EndDate"]), _day(calendar["classesEnd"]))
    skipped = set(calendar["noClasses"])
    natural, actual = [], []

    while day <= last:
        iso = day.isoformat()

        if _weekday(day) in days:
            natural.append(iso)
        runs_as = calendar["makeUpDays"].get(iso, BYDAY[_weekday(day)])

        if iso not in skipped and BYDAY.index(runs_as) in days:
            actual.append(iso)
        day += timedelta(days=1)
    return natural, actual, last.isoformat()


def _to_event(term: dict, calendar: dict, section: dict, meeting: dict, rooms: list[str]) -> Event | None:
    method = _text(meeting.get("InstructionalMethod")) or "Class"
    start_time, end_time = _clock(meeting, "Start"), _clock(meeting, "End")
    first_day = meeting["StartDate"][:10]
    faculty = [name for name in _list(section.get("Faculty")) if isinstance(name, str) and name.strip()]
    course = f"{_text(section.get('CourseName'))}*{_text(section.get('Number'))}"
    credits = section.get("MinimumCredits")
    numeric = isinstance(credits, (int, float)) and not isinstance(credits, bool)
    uid_parts = [
        term["Code"],
        _text(section.get("Id")),
        method,
        first_day,
        "".join(map(str, meeting["Days"])),
        start_time,
        end_time,
    ]
    description = [
        _text(section.get("Title")),
        faculty and f"Instructor(s): {', '.join(faculty)}",
        numeric and math.isfinite(credits) and f"Credits: {_js_number(credits)}",
    ]
    event = Event(
        uid=re.sub(r"[^A-Za-z0-9-]", "", "-".join(map(str, uid_parts))),
        term_code=str(term["Code"]),
        summary=f"{method} {course}",
        description="\n".join(line for line in description if line),
        location=", ".join(rooms),
        start=f"{first_day}T{start_time}",
        end=f"{first_day}T{end_time}",
    )

    if not meeting["Days"] or first_day == meeting["EndDate"][:10]:
        return event

    natural, actual, until = _meeting_dates(meeting, calendar)
    first = next((day for day in natural if day in actual), None)

    if first is None:
        return None
    return replace(
        event,
        start=f"{first}T{start_time}",
        end=f"{first}T{end_time}",
        by_day=tuple(BYDAY[d] for d in sorted(meeting["Days"])),
        until=until,
        exdates=tuple(f"{day}T{start_time}" for day in natural if day > first and day not in actual),
        rdates=tuple(f"{day}T{start_time}" for day in actual if day not in natural),
    )


def list_terms(raw: dict) -> list[Term]:
    return [
        Term(
            code=str(term["Code"]),
            name=_text(term.get("Description")) or str(term["Code"]),
            last_day=term["EndDate"][:10],
            courses=len(_registered_sections(term)),
            estimated=is_estimated(str(term["Code"])),
        )
        for term in _valid_terms(raw)
    ]


def build_events(raw: dict, term_codes: list[str] | tuple[str, ...] = ()) -> list[Event]:
    wanted = {str(code) for code in term_codes}
    events = []

    for term in _valid_terms(raw):
        if wanted and str(term["Code"]) not in wanted:
            continue
        calendar = ACADEMIC_TERMS.get(str(term["Code"])) or _estimated_calendar(term)

        for planned in _registered_sections(term):
            section = planned["Section"]

            for meeting, rooms in _group_meetings(section):
                event = _to_event(term, calendar, section, meeting, rooms)

                if event:
                    events.append(event)
    return events


def recurrence_lines(event: Event) -> list[str]:
    if not event.by_day:
        return []
    return [
        f"RRULE:FREQ=WEEKLY;BYDAY={','.join(event.by_day)};UNTIL={_end_of_day_utc(event.until)}",
        *(f"EXDATE;TZID={TIME_ZONE}:{compact(d)}" for d in event.exdates),
        *(f"RDATE;TZID={TIME_ZONE}:{compact(d)}" for d in event.rdates),
    ]
