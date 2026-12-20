// The event model: term dates, make-up days, odd page data and stable UIDs.
import { expect } from "chai";

import { buildEvents, isEstimated, listTerms, recurrenceLines } from "../src/schedule.js";
import raw from "./fixtures/schedule.json" with { type: "json" };
import odd from "./fixtures/odd-schedule.json" with { type: "json" };

const events = buildEvents(raw);
const find = (summary, startsWith = "") => events.find((e) => e.summary === summary && e.start.startsWith(startsWith));
const days = (dates) => dates.map((d) => d.slice(0, 10));

describe("buildEvents", () => {
  it("makes one event per timed meeting of each registered section", () => {
    expect(events.map((e) => `${e.termCode} ${e.summary}`)).to.deep.equal([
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
    ]);
  });

  it("keeps only the selected terms", () => {
    const winter = buildEvents(raw, ["W26"]);
    expect(new Set(winter.map((e) => e.termCode))).to.deep.equal(new Set(["W26"]));
  });

  it("starts a weekly meeting on its first meeting day in local time", () => {
    const lecture = find("LEC ENGG*1010*0101");
    expect(lecture.start).to.equal("2025-09-04T17:30:00");
    expect(lecture.end).to.equal("2025-09-04T18:50:00");
    expect(lecture.byDay).to.deep.equal(["TU", "TH"]);
    expect(find("LAB ENGG*1010*0101").start).to.equal("2025-09-05T14:30:00");
  });

  it("ends weekly meetings on the last day of classes, not the last exam", () => {
    expect(find("LEC ENGG*1010*0101").until).to.equal("2025-11-28");
    expect(find("LEC CIS*1000*0204").until).to.equal("2026-04-06");
  });

  it("writes UNTIL as the end of the last day in UTC, in and out of daylight time", () => {
    expect(recurrenceLines(find("LEC ENGG*1010*0101"))[0]).to.equal(
      "RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20251129T045959Z",
    );
    expect(recurrenceLines(find("LEC CIS*1000*0204"))[0]).to.equal(
      "RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20260407T035959Z",
    );
  });

  it("skips the fall study break days", () => {
    expect(days(find("LEC ENGG*1020*01").exdates)).to.deep.equal(["2025-10-13"]);
    expect(days(find("SEM ENGG*1020*01").exdates)).to.deep.equal(["2025-10-14"]);
  });

  it("follows the F25 make-up days: Tuesday classes on Nov 27, Monday classes on Nov 28", () => {
    const tuesday = find("SEM ENGG*1020*01");
    expect(days(tuesday.rdates)).to.deep.equal(["2025-11-27"]);

    const thursdayLab = find("LAB ENGG*1020*01", "2025-09-04");
    expect(days(thursdayLab.exdates)).to.deep.equal(["2025-11-27"]);

    const mondayLab = find("LAB ENGG*1020*01", "2025-09-08");
    expect(days(mondayLab.exdates)).to.deep.equal(["2025-10-13"]);
    expect(days(mondayLab.rdates)).to.deep.equal(["2025-11-28"]);
    expect(mondayLab.rdates[0]).to.equal("2025-11-28T15:30:00");

    const fridayLab = find("LAB ENGG*1010*0101");
    expect(days(fridayLab.exdates)).to.deep.equal(["2025-11-28"]);
  });

  it("leaves a class alone on a make-up day it would meet on anyway", () => {
    const tuesdayThursday = find("LEC ENGG*1010*0101");
    expect(days(tuesdayThursday.exdates)).to.deep.equal(["2025-10-14"]);
    expect(tuesdayThursday.rdates).to.deep.equal([]);
  });

  it("skips W26 winter break and Good Friday, and runs Friday classes on Apr 6", () => {
    const mwf = find("LEC CIS*1010*0105");
    expect(days(mwf.exdates)).to.deep.equal(["2026-02-16", "2026-02-18", "2026-02-20", "2026-04-03"]);
    expect(mwf.rdates).to.deep.equal([]);

    const mondayLab = find("LAB CIS*1010*0105");
    expect(days(mondayLab.exdates)).to.deep.equal(["2026-02-16", "2026-04-06"]);

    const fridayLab = find("LAB CIS*1000*0204");
    expect(days(fridayLab.exdates)).to.deep.equal(["2026-02-20", "2026-04-03"]);
    expect(days(fridayLab.rdates)).to.deep.equal(["2026-04-06"]);
  });

  it("merges a meeting listed once per room into one event", () => {
    expect(find("LAB CIS*1000*0204").location).to.equal("SSC 1303, SSC 1305");
  });

  it("keeps exams as single events, Saturdays included", () => {
    const exam = find("EXAM ENGG*1020*01");
    expect(exam.start).to.equal("2025-12-06T19:00:00");
    expect(exam.end).to.equal("2025-12-06T21:00:00");
    expect(recurrenceLines(exam)).to.deep.equal([]);
  });

  it("describes the course with its title, instructors and credits", () => {
    expect(find("LEC ENGG*1020*01").description).to.equal(
      "Sample Circuits\nInstructor(s): B. Instructor, C. Instructor\nCredits: 0.75",
    );
  });

  it("estimates the dates of a term the calendar table does not list", () => {
    expect(isEstimated("F27")).to.equal(true);
    expect(isEstimated("F25")).to.equal(false);
    const lecture = find("LEC ENGG*1040*0101");
    expect(lecture.start).to.equal("2027-09-13T10:30:00");
    expect(days(lecture.exdates)).to.deep.equal(["2027-10-11"]);
    expect(lecture.until).to.equal("2027-12-04");
  });

  it("gives every event a stable, unique UID", () => {
    const uids = events.map((e) => e.uid);
    expect(new Set(uids).size).to.equal(uids.length);
    expect(buildEvents(raw).map((e) => e.uid)).to.deep.equal(uids);
    expect(uids.every((u) => /^[A-Za-z0-9-]+$/.test(u))).to.equal(true);
  });

  it("writes the rule, skipped dates and make-up dates as RFC 5545 lines", () => {
    expect(recurrenceLines(find("LAB ENGG*1020*01", "2025-09-08"))).to.deep.equal([
      "RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20251129T045959Z",
      "EXDATE;TZID=America/Toronto:20251013T153000",
      "RDATE;TZID=America/Toronto:20251128T153000",
    ]);
  });

  it("lists each term with its name, last day and registered course count", () => {
    expect(listTerms(raw)).to.deep.equal([
      {
        code: "F25",
        name: "Fall 2025",
        lastDay: "2025-12-12",
        courses: 3,
        estimated: false,
      },
      {
        code: "W26",
        name: "Winter 2026",
        lastDay: "2026-04-21",
        courses: 2,
        estimated: false,
      },
      {
        code: "F27",
        name: "Fall 2027",
        lastDay: "2027-12-18",
        courses: 1,
        estimated: true,
      },
      {
        code: "W28",
        name: "Winter 2028",
        lastDay: "2028-04-25",
        courses: 0,
        estimated: true,
      },
    ]);
  });

  it("skips planned courses that have no section yet", () => {
    expect(buildEvents(raw, ["W28"])).to.deep.equal([]);
  });
});

describe("page data the model rejects", () => {
  const meeting = {
    InstructionalMethod: "LEC",
    Days: [1],
    StartTimeHour: 8,
    StartTimeMinute: 30,
    EndTimeHour: 9,
    EndTimeMinute: 20,
    StartDate: "2025-09-04T00:00:00",
    EndDate: "2025-12-03T00:00:00",
    MeetingLocation: "",
  };
  const page = (code, meetings) => ({
    Terms: [
      {
        Code: code,
        Description: "Fall 2025",
        StartDate: "2025-09-04T00:00:00",
        EndDate: "2025-12-12T00:00:00",
        ActiveSectionIds: ["1"],
        PlannedCourses: [
          {
            HasRegisteredSection: true,
            Section: {
              Id: "1",
              CourseName: "ENGG",
              Number: "1010",
              Faculty: [],
              PlannedMeetings: meetings,
            },
          },
        ],
      },
    ],
  });

  it("ignores terms whose code is not a letter and two digits", () => {
    const hostile = page("x') or (subject ne '", [meeting]);
    expect(listTerms(hostile)).to.deep.equal([]);
    expect(buildEvents(hostile)).to.deep.equal([]);
  });

  it("skips meetings without dates or times", () => {
    const partial = page("F25", [
      { ...meeting, StartDate: null },
      { ...meeting, EndDate: null },
      { ...meeting, StartTimeHour: null },
      { ...meeting, EndTimeHour: null },
    ]);
    expect(buildEvents(partial)).to.deep.equal([]);
  });

  it("keeps what it can from a page full of odd values", () => {
    expect(listTerms(odd).map((t) => [t.code, t.name, t.courses])).to.deep.equal([
      ["F25", "F25", 4],
      ["F26", "Fall 2025", 1],
    ]);
    expect(buildEvents(odd).map((e) => `${e.summary} ${e.start} ${e.location}`)).to.deep.equal([
      "LEC * 2025-09-08T08:30:00 MACN 105",
      "LEC * 2025-09-10T10:30:00 1234",
      "Class * 2025-09-04T13:30:00 MACN 105",
      "LEC ENGG*1500 2025-09-08T14:30:00 MACN 105",
      "LEC ENGG*1500 2025-09-09T16:30:00 MACN 105",
      "LEC ENGG*1500 2025-09-08T08:00:00 MACN 105",
    ]);
    expect(buildEvents(odd)[0].description).to.equal("5\nInstructor(s): B. Okafor");
  });

  it("gives meetings that differ only in end time their own UIDs", () => {
    const uids = buildEvents(page("F25", [meeting, { ...meeting, EndTimeHour: 10 }])).map((e) => e.uid);
    expect(new Set(uids).size).to.equal(2);
  });
});
