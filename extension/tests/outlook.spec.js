// Outlook sync against the fake Microsoft Graph in microsoft-fake.js, so
// re-runs, skipped dates and paging are checked end to end.
import { expect } from "chai";

import { buildEvents } from "../src/schedule.js";
import { createMicrosoftFake, weeklyDays } from "./microsoft-fake.js";
import raw from "./fixtures/schedule.json" with { type: "json" };

const REDIRECT = "https://lfjpfnbkeonllkipjpkffbaolchkbjbk.chromiumapp.org/";
const DAY_NAMES = {
  SU: "sunday",
  MO: "monday",
  TU: "tuesday",
  WE: "wednesday",
  TH: "thursday",
  FR: "friday",
  SA: "saturday",
};

const fall = buildEvents(raw, ["F25"]);
const winter = buildEvents(raw, ["W26"]);

function calendarFileStarts(events) {
  return events
    .flatMap((e) => {
      if (!e.byDay) {
        return [`${e.summary} ${e.start}`];
      }
      const time = e.start.slice(10);
      const days = weeklyDays(
        e.start.slice(0, 10),
        e.until,
        e.byDay.map((d) => DAY_NAMES[d]),
      );
      const skipped = new Set(e.exdates);
      return [...days.map((d) => d + time).filter((s) => !skipped.has(s)), ...e.rdates].map((s) => `${e.summary} ${s}`);
    })
    .sort();
}

describe("Outlook provider", () => {
  const originals = {};
  let outlook;
  let fake;
  let stored;
  let authorizeUrls;
  let authReply;

  const outlookStarts = () =>
    fake
      .occurrences(stored.outlookCalendarId)
      .map((o) => `${o.event.subject} ${o.start}`)
      .sort();

  before(async () => {
    originals.chrome = global.chrome;
    originals.fetch = global.fetch;
    originals.warn = console.warn;
    console.warn = () => {};
    global.fetch = async (url, init = {}) => {
      const response = fake.handle({
        method: init.method,
        url,
        headers: { ...init.headers },
        body: init.body?.toString(),
      });
      return {
        ok: response.status < 300,
        status: response.status,
        text: async () => response.body,
        json: async () => JSON.parse(response.body),
      };
    };
    global.chrome = {
      identity: {
        getRedirectURL: () => REDIRECT,
        launchWebAuthFlow: async ({ url, interactive }) => {
          expect(interactive).to.equal(true);
          authorizeUrls.push(new URL(url));

          if (authReply) {
            return authReply(new URL(url));
          }
          return fake.handle({ url }).headers.location;
        },
      },
      storage: {
        local: {
          get: async (key) => ({ [key]: stored[key] }),
          set: async (items) => Object.assign(stored, items),
        },
      },
    };
    outlook = await import("../src/outlook.js");
  });

  after(() => {
    global.chrome = originals.chrome;
    global.fetch = originals.fetch;
    console.warn = originals.warn;
  });

  beforeEach(() => {
    fake = createMicrosoftFake();
    stored = {};
    authorizeUrls = [];
    authReply = null;
  });

  it("signs in to the common authority with PKCE and no secret", async () => {
    await outlook.importEvents(winter, ["W26"]);

    const [authorize] = authorizeUrls;
    expect(authorize.origin + authorize.pathname).to.equal(
      "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
    );
    expect(authorize.searchParams.get("redirect_uri")).to.equal(REDIRECT);
    expect(authorize.searchParams.get("prompt")).to.equal("select_account");
    const [{ params }] = fake.tokenRequests;
    expect(params.get("grant_type")).to.equal("authorization_code");
    expect(params.has("client_secret")).to.equal(false);
  });

  it("puts every class on the same dates as the calendar file", async () => {
    const result = await outlook.importEvents([...fall, ...winter], ["F25", "W26"]);

    expect(result).to.deep.equal({
      created: fall.length + winter.length,
      removed: 0,
      errors: [],
    });
    expect(outlookStarts()).to.deep.equal(calendarFileStarts([...fall, ...winter]));
  });

  it("deletes skipped dates and adds make-up days as single events", async () => {
    await outlook.importEvents(fall, ["F25"]);

    const lab = outlookStarts().filter((s) => s.startsWith("LAB ENGG*1020*01"));
    expect(lab).to.not.include("LAB ENGG*1020*01 2025-10-13T15:30:00");
    expect(lab).to.include("LAB ENGG*1020*01 2025-11-28T15:30:00");
    const makeUp = [...fake.events.values()].find((e) => e.start.dateTime === "2025-11-28T15:30:00");
    expect(makeUp).to.deep.include({
      end: {
        dateTime: "2025-11-28T17:20:00",
        timeZone: "Eastern Standard Time",
      },
      location: { displayName: "THRN 2307" },
    });
    expect(makeUp.singleValueExtendedProperties[0].value).to.equal("F25");
    expect(makeUp).to.not.have.property("recurrence");
  });

  it("replaces a term's events on a re-run and leaves other terms alone", async () => {
    await outlook.importEvents([...fall, ...winter], ["F25", "W26"]);
    const fallItems = [...fake.events.values()].filter((e) => e.subject.includes("ENGG")).length;
    const dropped = fall.filter((e) => !e.summary.includes("ENGG*1010"));

    const result = await outlook.importEvents(dropped, ["F25"]);

    expect(result.removed).to.equal(fallItems);
    expect(outlookStarts()).to.deep.equal(calendarFileStarts([...dropped, ...winter]));
    expect(fake.calendars.size).to.equal(1);
  });

  for (const saved of ["calendar-99", "AAMkAGI2-other-account"]) {
    it(`makes a new calendar when the saved one (${saved}) is unreadable`, async () => {
      stored.outlookCalendarId = saved;

      await outlook.importEvents(winter, ["W26"]);

      expect(stored.outlookCalendarId).to.not.equal(saved);
      expect(fake.calendars.get(stored.outlookCalendarId)).to.deep.equal({
        name: "UofG Schedule",
      });
    });
  }

  it("finds its calendar by name when the saved id is lost", async () => {
    await outlook.importEvents(winter, ["W26"]);
    const calendar = stored.outlookCalendarId;
    stored = {};

    const result = await outlook.importEvents(winter, ["W26"]);

    expect(stored.outlookCalendarId).to.equal(calendar);
    expect(fake.calendars.size).to.equal(1);
    expect(result.removed).to.be.greaterThan(0);
    expect(outlookStarts()).to.deep.equal(calendarFileStarts(winter));
  });

  it("clears only events in its own calendar", async () => {
    await outlook.importEvents(winter, ["W26"]);
    fake.calendars.set("personal", { name: "Personal" });
    fake.events.set("mine", {
      id: "mine",
      calendarId: "personal",
      subject: "Dentist",
      start: { dateTime: "2026-01-12T09:00:00" },
      singleValueExtendedProperties: [
        {
          id: "String {cca0eb65-ae62-4445-85db-40dc6dd35f2d} Name uofgTerm",
          value: "W26",
        },
      ],
      cancelled: new Set(),
    });

    await outlook.importEvents(winter, ["W26"]);

    expect(fake.events.has("mine")).to.equal(true);
  });

  it("never sends the token to a paging link on another host", async () => {
    await outlook.importEvents([...fall, ...winter], ["F25", "W26"]);
    fake.pageHost = "https://attacker.example";

    let message;

    try {
      await outlook.importEvents(fall, ["F25"]);
    } catch (e) {
      message = e.message;
    }

    expect(message).to.equal("Microsoft Graph returned a link to another host.");
    expect(fake.foreignRequests).to.deep.equal([]);
  });

  it("reports an event Outlook rejects and keeps going", async () => {
    fake.rejectSubject = "LAB CIS*1000*0204";

    const result = await outlook.importEvents(winter, ["W26"]);

    expect(result.errors).to.deep.equal([{ summary: "LAB CIS*1000*0204", error: "The event is not valid." }]);
    expect(result.created).to.equal(winter.length - 1);
  });

  it("stops when sign-in is cancelled or the reply is not ours", async () => {
    const thrown = async () => {
      try {
        await outlook.importEvents(winter, ["W26"]);
      } catch (e) {
        return e.message;
      }
    };

    authReply = (url) =>
      `${REDIRECT}?error=access_denied&error_description=The+user+cancelled&state=${url.searchParams.get("state")}`;
    expect(await thrown()).to.equal("The user cancelled");

    authReply = () => `${REDIRECT}?code=stolen&state=other`;
    expect(await thrown()).to.equal("Microsoft sign-in returned an unexpected reply.");
    expect(fake.tokenRequests).to.deep.equal([]);
  });
});
