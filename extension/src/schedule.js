// Schedule model: turns the WebAdvisor `result` object into calendar events.
// Each weekly meeting gets a rule, the dates it skips and the make-up dates it
// gains, from academic-dates.json or estimated rules for terms not listed there.
import academicDates from "./academic-dates.json" with { type: "json" };

export const TIME_ZONE = "America/Toronto";

const BYDAY = ["SU", "MO", "TU", "WE", "TH", "FR", "SA"];
export const DAY_MS = 24 * 60 * 60 * 1000;
const TERM_CODE = /^[A-Z][0-9]{2}$/;

const pad = (n) => String(n).padStart(2, "0");
const toDay = (iso) => iso.slice(0, 10);
const addDays = (day, n) => new Date(Date.parse(day) + n * DAY_MS).toISOString().slice(0, 10);
const weekdayOf = (day) => new Date(Date.parse(day)).getUTCDay();
export const compact = (local) => local.replace(/[-:]/g, "");
const list = (value) => (Array.isArray(value) ? value : []);
const text = (value) => (value == null ? "" : String(value));
const isHour = (h) => Number.isInteger(h) && h >= 0 && h < 24;
const isMinute = (m) => m == null || (Number.isInteger(m) && m >= 0 && m < 60);
const isWeekday = (d) => Number.isInteger(d) && d >= 0 && d <= 6;

function isDay(value) {
  if (typeof value !== "string" || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}/.test(value)) {
    return false;
  }
  const day = toDay(value);
  const time = Date.parse(`${day}T00:00:00Z`);
  return !Number.isNaN(time) && new Date(time).toISOString().startsWith(day);
}

const isTimedMeeting = (m) =>
  m !== null &&
  typeof m === "object" &&
  isHour(m.StartTimeHour) &&
  isHour(m.EndTimeHour) &&
  isMinute(m.StartTimeMinute) &&
  isMinute(m.EndTimeMinute) &&
  isDay(m.StartDate) &&
  isDay(m.EndDate);

function nthWeekday(year, month, weekday, n) {
  const first = `${year}-${pad(month)}-01`;
  const offset = (weekday - weekdayOf(first) + 7) % 7;
  return addDays(first, offset + (n - 1) * 7);
}

function estimatedCalendar(term) {
  const classesStart = toDay(term.StartDate);
  const classesEnd = addDays(toDay(term.EndDate), -14);
  const noClasses = [];

  for (const year of new Set([classesStart, classesEnd].map((d) => +d.slice(0, 4)))) {
    const thanksgiving = nthWeekday(year, 10, 1, 2);
    const familyDay = nthWeekday(year, 2, 1, 3);
    noClasses.push(thanksgiving, addDays(thanksgiving, 1));

    for (let i = 0; i < 5; i++) {
      noClasses.push(addDays(familyDay, i));
    }
  }
  return { classesStart, classesEnd, noClasses, makeUpDays: {} };
}

export function isEstimated(termCode) {
  return !(termCode in academicDates.terms);
}

function termCalendar(term) {
  return academicDates.terms[term.Code] ?? estimatedCalendar(term);
}

function zoneOffsetMs(utcMs) {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: TIME_ZONE,
    hourCycle: "h23",
    year: "numeric",
    month: "numeric",
    day: "numeric",
    hour: "numeric",
    minute: "numeric",
    second: "numeric",
  }).formatToParts(new Date(utcMs));
  const part = (type) => Number(parts.find((p) => p.type === type).value);
  const wall = Date.UTC(part("year"), part("month") - 1, part("day"), part("hour"), part("minute"), part("second"));
  return wall - utcMs;
}

function endOfDayUtc(day) {
  const wall = Date.parse(`${day}T23:59:59Z`);
  const utc = wall - zoneOffsetMs(wall - zoneOffsetMs(wall));
  return new Date(utc).toISOString().replace(/[-:]|\.\d{3}/g, "");
}

const validTerms = (raw) =>
  list(raw?.Terms)
    .filter(
      (t) =>
        t !== null && typeof t === "object" && TERM_CODE.test(String(t.Code)) && isDay(t.StartDate) && isDay(t.EndDate),
    )
    .map((t) => ({ ...t, Code: String(t.Code) }));

function registeredSections(term) {
  const planned = list(term.PlannedCourses).filter((p) => p?.Section !== null && typeof p?.Section === "object");
  const active = new Set(list(term.ActiveSectionIds).map(String));

  if (active.size > 0) {
    return planned.filter((p) => active.has(String(p.Section.Id)));
  }
  const registered = planned.filter((p) => p.HasRegisteredSection);
  return registered.length > 0 ? registered : planned;
}

function groupMeetings(section) {
  const groups = new Map();

  for (const m of list(section.PlannedMeetings)) {
    if (!isTimedMeeting(m)) {
      continue;
    }
    const start = m.StartTimeHour * 60 + (m.StartTimeMinute ?? 0);
    const end = m.EndTimeHour * 60 + (m.EndTimeMinute ?? 0);

    if (end <= start) {
      continue;
    }

    const days = list(m.Days).filter(isWeekday);
    const key = JSON.stringify([
      text(m.InstructionalMethod),
      days,
      m.StartTimeHour,
      m.StartTimeMinute,
      m.EndTimeHour,
      m.EndTimeMinute,
      m.StartDate,
      m.EndDate,
    ]);
    const group = groups.get(key) ?? {
      meeting: { ...m, Days: days },
      rooms: [],
    };
    const room = text(m.MeetingLocation).trim();

    if (room && !group.rooms.includes(room)) {
      group.rooms.push(room);
    }
    groups.set(key, group);
  }
  return [...groups.values()];
}

function meetingDates(meeting, calendar) {
  const days = new Set(meeting.Days);
  const from = [toDay(meeting.StartDate), calendar.classesStart].sort()[1];
  const to = [toDay(meeting.EndDate), calendar.classesEnd].sort()[0];
  const skipped = new Set(calendar.noClasses);
  const natural = [];
  const actual = [];

  for (let day = from; day <= to; day = addDays(day, 1)) {
    if (days.has(weekdayOf(day))) {
      natural.push(day);
    }
    const runsAs = calendar.makeUpDays[day] ?? BYDAY[weekdayOf(day)];

    if (!skipped.has(day) && days.has(BYDAY.indexOf(runsAs))) {
      actual.push(day);
    }
  }
  return { natural, actual, to };
}

function toEvent(term, calendar, section, { meeting, rooms }) {
  const method = text(meeting.InstructionalMethod) || "Class";
  const startTime = `${pad(meeting.StartTimeHour)}:${pad(meeting.StartTimeMinute ?? 0)}:00`;
  const endTime = `${pad(meeting.EndTimeHour)}:${pad(meeting.EndTimeMinute ?? 0)}:00`;
  const firstDay = toDay(meeting.StartDate);
  const faculty = list(section.Faculty).filter((name) => typeof name === "string" && name.trim());
  const credits = section.MinimumCredits;
  const event = {
    uid: [term.Code, text(section.Id), method, firstDay, meeting.Days.join(""), startTime, endTime]
      .join("-")
      .replace(/[^A-Za-z0-9-]/g, ""),
    termCode: term.Code,
    summary: `${method} ${text(section.CourseName)}*${text(section.Number)}`,
    description: [
      text(section.Title),
      faculty.length > 0 && `Instructor(s): ${faculty.join(", ")}`,
      Number.isFinite(credits) && `Credits: ${credits}`,
    ]
      .filter(Boolean)
      .join("\n"),
    location: rooms.join(", "),
    start: `${firstDay}T${startTime}`,
    end: `${firstDay}T${endTime}`,
    byDay: null,
    until: null,
    exdates: [],
    rdates: [],
  };
  const weekly = meeting.Days.length > 0 && firstDay !== toDay(meeting.EndDate);

  if (!weekly) {
    return event;
  }

  const { natural, actual, to } = meetingDates(meeting, calendar);
  const first = natural.find((day) => actual.includes(day));

  if (!first) {
    return null;
  }

  const local = (day) => `${day}T${startTime}`;
  return {
    ...event,
    start: local(first),
    end: `${first}T${endTime}`,
    byDay: [...meeting.Days].sort().map((d) => BYDAY[d]),
    until: to,
    exdates: natural.filter((day) => day > first && !actual.includes(day)).map(local),
    rdates: actual.filter((day) => !natural.includes(day)).map(local),
  };
}

export function listTerms(raw) {
  return validTerms(raw).map((term) => ({
    code: String(term.Code),
    name: text(term.Description) || String(term.Code),
    lastDay: toDay(term.EndDate),
    courses: registeredSections(term).length,
    estimated: isEstimated(term.Code),
  }));
}

export function buildEvents(raw, termCodes = []) {
  const wanted = new Set(termCodes.map(String));
  const terms = validTerms(raw).filter((t) => wanted.size === 0 || wanted.has(String(t.Code)));
  return terms.flatMap((term) => {
    const calendar = termCalendar(term);
    return registeredSections(term).flatMap(({ Section: section }) =>
      groupMeetings(section)
        .map((group) => toEvent(term, calendar, section, group))
        .filter(Boolean),
    );
  });
}

export function recurrenceLines(event) {
  if (!event.byDay) {
    return [];
  }
  return [
    `RRULE:FREQ=WEEKLY;BYDAY=${event.byDay.join(",")};UNTIL=${endOfDayUtc(event.until)}`,
    ...event.exdates.map((d) => `EXDATE;TZID=${TIME_ZONE}:${compact(d)}`),
    ...event.rdates.map((d) => `RDATE;TZID=${TIME_ZONE}:${compact(d)}`),
  ];
}
