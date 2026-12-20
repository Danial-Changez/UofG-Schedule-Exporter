# iCalendar (RFC 5545) writer for schedule events: CRLF lines folded at 75
# octets, escaped text and local times in America/Toronto.
import re
from datetime import datetime, timezone

from .schedule import TIME_ZONE, Event, compact, recurrence_lines

VTIMEZONE = [
    "BEGIN:VTIMEZONE",
    f"TZID:{TIME_ZONE}",
    "BEGIN:DAYLIGHT",
    "TZOFFSETFROM:-0500",
    "TZOFFSETTO:-0400",
    "TZNAME:EDT",
    "DTSTART:19700308T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU",
    "END:DAYLIGHT",
    "BEGIN:STANDARD",
    "TZOFFSETFROM:-0400",
    "TZOFFSETTO:-0500",
    "TZNAME:EST",
    "DTSTART:19701101T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU",
    "END:STANDARD",
    "END:VTIMEZONE",
]


def _escape(text: str) -> str:
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return re.sub(r"\r\n|\r|\n", r"\\n", text)


def _fold(line: str) -> str:
    parts, current, size = [], "", 0

    for ch in line:
        width = len(ch.encode())

        if size + width > 75:
            parts.append(current)
            current, size = " ", 1
        current += ch
        size += width
    parts.append(current)
    return "\r\n".join(parts)


def to_ics(events: list[Event], now: datetime | None = None) -> str:
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Danial Changez//UofG Schedule Exporter 2.0.0//EN",
        "CALSCALE:GREGORIAN",
        *VTIMEZONE,
    ]

    for event in events:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{event.uid}@uofg-schedule-exporter",
            f"DTSTAMP:{stamp:%Y%m%dT%H%M%SZ}",
            f"DTSTART;TZID={TIME_ZONE}:{compact(event.start)}",
            f"DTEND;TZID={TIME_ZONE}:{compact(event.end)}",
            *recurrence_lines(event),
            f"SUMMARY:{_escape(event.summary)}",
        ]

        if event.location:
            lines.append(f"LOCATION:{_escape(event.location)}")
        if event.description:
            lines.append(f"DESCRIPTION:{_escape(event.description)}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(map(_fold, lines)) + "\r\n"
