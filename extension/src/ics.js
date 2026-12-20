// iCalendar (RFC 5545) writer for schedule events: CRLF lines folded at 75
// octets, escaped text and local times in America/Toronto.
import { TIME_ZONE, compact, recurrenceLines } from "./schedule.js";

const VTIMEZONE = [
  "BEGIN:VTIMEZONE",
  `TZID:${TIME_ZONE}`,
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
];

const encoder = new TextEncoder();

const escapeText = (text) =>
  text
    .replace(/\\/g, "\\\\")
    .replace(/;/g, "\\;")
    .replace(/,/g, "\\,")
    .replace(/\r\n|\r|\n/g, "\\n");

function fold(line) {
  const parts = [];
  let current = "";
  let size = 0;

  for (const ch of line) {
    const width = encoder.encode(ch).length;

    if (size + width > 75) {
      parts.push(current);
      current = " ";
      size = 1;
    }
    current += ch;
    size += width;
  }
  parts.push(current);
  return parts.join("\r\n");
}

export function toICS(events, now = new Date()) {
  const stamp = now.toISOString().replace(/[-:]|\.\d{3}/g, "");
  const lines = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//Danial Changez//UofG Schedule Exporter 2.0.0//EN",
    "CALSCALE:GREGORIAN",
    ...VTIMEZONE,
  ];

  for (const event of events) {
    lines.push(
      "BEGIN:VEVENT",
      `UID:${event.uid}@uofg-schedule-exporter`,
      `DTSTAMP:${stamp}`,
      `DTSTART;TZID=${TIME_ZONE}:${compact(event.start)}`,
      `DTEND;TZID=${TIME_ZONE}:${compact(event.end)}`,
      ...recurrenceLines(event),
      `SUMMARY:${escapeText(event.summary)}`,
    );

    if (event.location) {
      lines.push(`LOCATION:${escapeText(event.location)}`);
    }
    if (event.description) {
      lines.push(`DESCRIPTION:${escapeText(event.description)}`);
    }
    lines.push("END:VEVENT");
  }
  lines.push("END:VCALENDAR");
  return lines.map(fold).join("\r\n") + "\r\n";
}
