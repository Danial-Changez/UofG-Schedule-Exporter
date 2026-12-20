// Google Calendar sync against a fake Calendar API that answers with the
// documented status codes: create once, update in place, remove dropped events.
import { expect } from "chai";

import { buildEvents } from "../src/schedule.js";
import raw from "./fixtures/schedule.json" with { type: "json" };

const API = "https://www.googleapis.com/calendar/v3";
const SCOPE = "https://www.googleapis.com/auth/calendar.app.created";

const fall = buildEvents(raw, ["F25"]);
const winter = buildEvents(raw, ["W26"]);

describe("Google provider", () => {
  const originals = {};
  let google;
  let calendars;
  let stored;
  let tokens;
  let removedTokens;
  let expireNext;
  let rejectSummary;
  let requests;

  const json = (status, body) => ({
    ok: status < 300,
    status,
    text: async () => (body === undefined ? "" : JSON.stringify(body)),
  });
  const error = (status, message) => json(status, { error: { message } });

  async function fakeFetch(url, { method = "GET", headers, body } = {}) {
    expect(url.startsWith(`${API}/`)).to.equal(true);
    const data = body ? JSON.parse(body) : null;
    const { pathname, searchParams } = new URL(url);
    const path = decodeURIComponent(pathname.replace("/calendar/v3/", ""));
    requests.push(`${method} ${path}`);

    if (expireNext) {
      expireNext = false;
      return error(401, "Invalid Credentials");
    }
    expect(headers.Authorization).to.equal(`Bearer ${tokens.at(-1)}`);

    if (method === "POST" && path === "calendars") {
      const id = `cal-${calendars.size + 1}`;
      calendars.set(id, { ...data, events: new Map() });
      return json(200, { id });
    }
    const [, calendarId, , eventId] = path.split("/");
    const calendar = calendars.get(calendarId);

    if (!calendar) {
      return error(404, "Not Found");
    }
    if (!path.includes("/events")) {
      return json(200, { id: calendarId });
    }

    const events = calendar.events;

    if (method === "POST") {
      if (data.summary === rejectSummary) {
        return error(400, "Bad Request");
      }
      if (events.has(data.id)) {
        return error(409, "The requested identifier already exists.");
      }
      events.set(data.id, data);
      return json(200, data);
    }
    if (method === "PUT") {
      if (!events.has(eventId)) {
        return error(404, "Not Found");
      }
      events.set(eventId, { id: eventId, ...data });
      return json(200, data);
    }
    if (method === "DELETE") {
      if (!events.delete(eventId)) {
        return error(410, "Resource has been deleted");
      }
      return json(204);
    }
    const [name, value] = searchParams.get("privateExtendedProperty").split("=");
    const items = [...events.values()].filter((e) => e.extendedProperties?.private?.[name] === value);
    return json(200, { items });
  }

  const eventsIn = (id) => [...calendars.get(id).events.values()];

  before(async () => {
    for (const name of ["chrome", "fetch"]) {
      originals[name] = global[name];
    }
    originals.warn = console.warn;
    console.warn = () => {};
    global.fetch = fakeFetch;
    global.chrome = {
      identity: {
        getAuthToken: async () => {
          tokens.push(`token-${tokens.length + 1}`);
          return { token: tokens.at(-1), grantedScopes: [SCOPE] };
        },
        removeCachedAuthToken: async ({ token }) => removedTokens.push(token),
      },
      storage: {
        local: {
          get: async (key) => ({ [key]: stored[key] }),
          set: async (items) => Object.assign(stored, items),
        },
      },
    };
    google = await import("../src/google.js");
  });

  after(() => {
    for (const name of ["chrome", "fetch"]) {
      global[name] = originals[name];
    }
    console.warn = originals.warn;
  });

  beforeEach(() => {
    calendars = new Map();
    stored = {};
    tokens = [];
    removedTokens = [];
    expireNext = false;
    rejectSummary = null;
    requests = [];
  });

  it("creates the schedule calendar once and remembers it", async () => {
    await google.importEvents(fall, ["F25"]);
    await google.importEvents(winter, ["W26"]);

    expect([...calendars.keys()]).to.deep.equal(["cal-1"]);
    expect(calendars.get("cal-1")).to.include({
      summary: "UofG Schedule",
      timeZone: "America/Toronto",
    });
    expect(stored.googleCalendarId).to.equal("cal-1");
  });

  it("sends each event with its rule, skipped dates and make-up dates", async () => {
    const result = await google.importEvents(fall, ["F25"]);

    expect(result).to.deep.equal({
      created: fall.length,
      updated: 0,
      removed: 0,
      errors: [],
    });
    const lab = eventsIn("cal-1").find((e) => e.start.dateTime === "2025-09-08T15:30:00");
    expect(lab.id).to.match(/^[0-9a-f]{64}$/);
    expect(lab).to.deep.include({
      summary: "LAB ENGG*1020*01",
      location: "THRN 2307",
      end: { dateTime: "2025-09-08T17:20:00", timeZone: "America/Toronto" },
      status: "confirmed",
      extendedProperties: { private: { uofgTerm: "F25" } },
      recurrence: [
        "RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20251129T045959Z",
        "EXDATE;TZID=America/Toronto:20251013T153000",
        "RDATE;TZID=America/Toronto:20251128T153000",
      ],
    });
  });

  it("updates events on a re-run instead of duplicating them", async () => {
    await google.importEvents(fall, ["F25"]);
    const result = await google.importEvents(fall, ["F25"]);

    expect(result).to.include({ created: 0, updated: fall.length, removed: 0 });
    expect(eventsIn("cal-1")).to.have.lengthOf(fall.length);
  });

  it("removes events a term no longer has and leaves other terms alone", async () => {
    await google.importEvents([...fall, ...winter], ["F25", "W26"]);
    const dropped = fall.filter((e) => !e.summary.includes("ENGG*1010"));

    const result = await google.importEvents(dropped, ["F25"]);

    expect(result.removed).to.equal(fall.length - dropped.length);
    const summaries = eventsIn("cal-1").map((e) => e.summary);
    expect(summaries.some((s) => s.includes("ENGG*1010"))).to.equal(false);
    expect(summaries.filter((s) => s.includes("CIS*"))).to.have.lengthOf(winter.length);
  });

  it("makes a new calendar when the saved one was deleted", async () => {
    stored.googleCalendarId = "deleted-calendar";

    await google.importEvents(winter, ["W26"]);

    expect(stored.googleCalendarId).to.equal("cal-1");
    expect(eventsIn("cal-1")).to.have.lengthOf(winter.length);
  });

  it("gets a fresh token once when Google rejects the cached one", async () => {
    expireNext = true;

    await google.importEvents(winter, ["W26"]);

    expect(removedTokens).to.deep.equal(["token-1"]);
    expect(tokens).to.deep.equal(["token-1", "token-2"]);
    expect(eventsIn("cal-1")).to.have.lengthOf(winter.length);
  });

  it("reports an event Google rejects and keeps going", async () => {
    rejectSummary = "LAB CIS*1000*0204";

    const result = await google.importEvents(winter, ["W26"]);

    expect(result.errors).to.deep.equal([{ summary: "LAB CIS*1000*0204", error: "Bad Request" }]);
    expect(result.created).to.equal(winter.length - 1);
  });

  it("stops when sign-in does not grant calendar access", async () => {
    const getAuthToken = chrome.identity.getAuthToken;
    chrome.identity.getAuthToken = async () => ({
      token: "limited",
      grantedScopes: ["email"],
    });

    try {
      let thrown;
      await google.importEvents(winter, ["W26"]).catch((e) => (thrown = e));
      expect(thrown.message).to.equal("Google sign-in did not allow calendar access.");
      expect(removedTokens).to.deep.equal(["limited"]);
      expect(requests).to.deep.equal([]);
    } finally {
      chrome.identity.getAuthToken = getAuthToken;
    }
  });
});
