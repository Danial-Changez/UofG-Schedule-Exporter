// The .ics writer: RFC 5545 escaping, folding, CRLF lines and the time zone block.
import { expect } from "chai";

import { toICS } from "../src/ics.js";
import { buildEvents } from "../src/schedule.js";
import raw from "./fixtures/schedule.json" with { type: "json" };

const now = new Date("2026-01-02T03:04:05Z");

const unfold = (ics) => ics.replace(/\r\n /g, "").split("\r\n");

const lecture = {
  uid: "F25-1-LEC",
  summary: "LEC ENGG*1010*0101",
  description: "Sample; Systems\nInstructor(s): Smith, Jo\\Lee",
  location: "THRN 1307, RICH 1532",
  start: "2025-09-04T17:30:00",
  end: "2025-09-04T18:50:00",
  byDay: ["TU", "TH"],
  until: "2025-11-28",
  exdates: ["2025-10-14T17:30:00"],
  rdates: [],
};

describe("toICS", () => {
  it("ends every line with CRLF", () => {
    const ics = toICS(buildEvents(raw), now);
    expect(ics.endsWith("END:VCALENDAR\r\n")).to.equal(true);
    expect(ics.replace(/\r\n/g, "")).not.to.match(/[\r\n]/);
  });

  it("folds lines longer than 75 octets and unfolds back to the original", () => {
    const long = { ...lecture, description: "é".repeat(60) };
    const ics = toICS([long], now);

    for (const line of ics.split("\r\n")) {
      expect(new TextEncoder().encode(line).length).to.be.at.most(75);
    }
    expect(unfold(ics)).to.include(`DESCRIPTION:${"é".repeat(60)}`);
  });

  it("escapes commas, semicolons, backslashes and line breaks in text", () => {
    const lines = unfold(toICS([lecture], now));
    expect(lines).to.include("LOCATION:THRN 1307\\, RICH 1532");
    expect(lines).to.include("DESCRIPTION:Sample\\; Systems\\nInstructor(s): Smith\\, Jo\\\\Lee");
    const bareReturn = unfold(toICS([{ ...lecture, location: "A\rB" }], now));
    expect(bareReturn).to.include("LOCATION:A\\nB");
  });

  it("writes times in America/Toronto with a matching VTIMEZONE", () => {
    const lines = unfold(toICS([lecture], now));
    expect(lines).to.include("TZID:America/Toronto");
    expect(lines).to.include("DTSTART;TZID=America/Toronto:20250904T173000");
    expect(lines).to.include("DTEND;TZID=America/Toronto:20250904T185000");
    expect(lines).to.include("RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20251129T045959Z");
    expect(lines).to.include("EXDATE;TZID=America/Toronto:20251014T173000");
    expect(lines).to.include("DTSTAMP:20260102T030405Z");
  });

  it("gives each event a UID that stays the same across exports", () => {
    const uids = (ics) => unfold(ics).filter((l) => l.startsWith("UID:"));
    const first = uids(toICS(buildEvents(raw), now));
    expect(first).to.have.lengthOf(15);
    expect(uids(toICS(buildEvents(raw), new Date()))).to.deep.equal(first);
  });
});
