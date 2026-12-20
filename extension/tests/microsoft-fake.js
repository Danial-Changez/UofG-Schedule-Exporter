// In-memory stand-in for the Microsoft sign-in and Graph calendar endpoints
// the Outlook provider calls. It enforces the documented request rules, keeps
// calendar names unique, lists events per calendar only and pages its lists so
// callers must follow @odata.nextLink.
import { createHash } from "node:crypto";

const GRAPH = "https://graph.microsoft.com/v1.0";
const TOKEN = "graph-token";
const PAGE_SIZE = 5;
const WEEKDAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];

const reply = (status, body, headers = {}) => ({
  status,
  headers,
  body: body === undefined ? "" : JSON.stringify(body),
});
const fail = (status, message) => reply(status, { error: { code: "Fake", message } });

export function weeklyDays(startDate, endDate, daysOfWeek) {
  const days = [];

  for (let time = Date.parse(`${startDate}T00:00:00Z`); time <= Date.parse(`${endDate}T00:00:00Z`); time += 864e5) {
    const day = new Date(time);

    if (daysOfWeek.includes(WEEKDAYS[day.getUTCDay()])) {
      days.push(day.toISOString().slice(0, 10));
    }
  }
  return days;
}

export function createMicrosoftFake() {
  const fake = {
    calendars: new Map(),
    events: new Map(),
    codes: new Map(),
    tokenRequests: [],
    rejectSubject: null,
    pageHost: null,
    foreignRequests: [],
    nextId: 1,
  };

  function page(url, items) {
    const skip = Number(url.searchParams.get("$skip") ?? 0);
    const body = { value: items.slice(skip, skip + PAGE_SIZE) };

    if (skip + PAGE_SIZE < items.length) {
      const next = new URL(url.pathname + url.search, fake.pageHost ?? url);
      next.searchParams.set("$skip", String(skip + PAGE_SIZE));
      body["@odata.nextLink"] = next.href;
    }
    return reply(200, body);
  }

  function authorize(url) {
    const p = url.searchParams;

    if (
      p.get("response_type") !== "code" ||
      p.get("code_challenge_method") !== "S256" ||
      !p.get("code_challenge") ||
      !p.get("client_id") ||
      p.get("scope") !== "Calendars.ReadWrite"
    ) {
      return fail(400, "Bad authorize request");
    }
    const code = `code-${fake.nextId++}`;
    fake.codes.set(code, {
      challenge: p.get("code_challenge"),
      clientId: p.get("client_id"),
      redirectUri: p.get("redirect_uri"),
    });
    const location = new URL(p.get("redirect_uri"));
    location.search = new URLSearchParams({ code, state: p.get("state") });
    return reply(302, undefined, { location: location.href });
  }

  function token(headers, body) {
    const p = new URLSearchParams(body);
    fake.tokenRequests.push({ origin: headers.origin ?? null, params: p });
    const issued = fake.codes.get(p.get("code"));
    fake.codes.delete(p.get("code"));
    const challenge = createHash("sha256")
      .update(p.get("code_verifier") ?? "")
      .digest("base64url");

    if (
      !issued ||
      p.get("grant_type") !== "authorization_code" ||
      p.has("client_secret") ||
      challenge !== issued.challenge ||
      p.get("client_id") !== issued.clientId ||
      p.get("redirect_uri") !== issued.redirectUri
    ) {
      return reply(400, { error_description: "AADSTS: bad token request" });
    }
    return reply(200, { access_token: TOKEN, token_type: "Bearer" });
  }

  function createEvent(calendarId, resource) {
    if (resource.subject === fake.rejectSubject) {
      return fail(400, "The event is not valid.");
    }
    const range = resource.recurrence?.range;

    if (
      resource.recurrence &&
      (range.startDate !== resource.start.dateTime.slice(0, 10) || !resource.recurrence.pattern.firstDayOfWeek)
    ) {
      return fail(400, "Recurrence does not match the event start.");
    }
    const id = `event-${fake.nextId++}`;
    fake.events.set(id, { id, calendarId, ...resource, cancelled: new Set() });
    return reply(201, { id });
  }

  function instances(url, headers, master) {
    if (
      !url.searchParams.get("startDateTime") ||
      !url.searchParams.get("endDateTime") ||
      headers.prefer !== 'outlook.timezone="Eastern Standard Time"'
    ) {
      return fail(400, "Instances need a window and a time zone.");
    }
    const { pattern, range } = master.recurrence;
    const time = master.start.dateTime.slice(10);
    const items = weeklyDays(range.startDate, range.endDate, pattern.daysOfWeek)
      .filter((day) => !master.cancelled.has(day))
      .map((day) => ({
        id: `${master.id}.${day}`,
        start: { dateTime: `${day}${time}.0000000`, timeZone: "Eastern" },
      }));
    return page(url, items);
  }

  function graph(method, url, headers, body) {
    if (headers.authorization !== `Bearer ${TOKEN}`) {
      return fail(401, "Access token is missing or invalid.");
    }
    const [, , kind, id, child] = url.pathname.replace("/v1.0/", "/").split("/").map(decodeURIComponent);

    if (kind === "calendars" && !id && method === "POST") {
      const { name } = JSON.parse(body);

      if ([...fake.calendars.values()].some((c) => c.name === name)) {
        return fail(409, "A folder with the specified name already exists.");
      }
      const calendarId = `calendar-${fake.nextId++}`;
      fake.calendars.set(calendarId, { name });
      return reply(201, { id: calendarId });
    }
    if (kind === "calendars" && !id && method === "GET") {
      const items = [...fake.calendars].map(([calendarId, { name }]) => ({
        id: calendarId,
        name,
      }));
      return page(url, items);
    }
    if (kind === "calendars") {
      if (!/^calendar-[0-9]+$/.test(id)) {
        return fail(400, "Id is malformed.");
      }
      if (!fake.calendars.has(id)) {
        return fail(404, "Calendar not found.");
      }
      if (method === "GET" && !child) {
        return reply(200, { id });
      }
      if (method === "POST" && child === "events") {
        return createEvent(id, JSON.parse(body));
      }
      if (method === "GET" && child === "events") {
        const filter = url.searchParams.get("$filter") ?? "";
        const [, property, value] =
          /^singleValueExtendedProperties\/Any\(ep: ep\/id eq '([^']+)' and ep\/value eq '((?:[^']|'')+)'\)$/.exec(
            filter,
          ) ?? [];

        if (!property) {
          return fail(400, "Invalid filter clause.");
        }
        const items = [...fake.events.values()]
          .filter(
            (e) =>
              e.calendarId === id &&
              e.singleValueExtendedProperties?.some(
                (p) => p.id === property && p.value === value.replaceAll("''", "'"),
              ),
          )
          .map((e) => ({ id: e.id }));
        return page(url, items);
      }
    }
    if (kind === "events" && child === "instances") {
      const master = fake.events.get(id);
      return master ? instances(url, headers, master) : fail(404, "No event.");
    }
    if (kind === "events" && method === "DELETE") {
      const [masterId, day] = id.split(".");
      const master = fake.events.get(masterId);

      if (!master) {
        return fail(404, "No event.");
      }
      if (day) {
        master.cancelled.add(day);
      } else {
        fake.events.delete(masterId);
      }
      return reply(204);
    }
    return fail(400, `Unexpected ${method} ${url.pathname}`);
  }

  fake.handle = ({ method = "GET", url, headers = {}, body = "" }) => {
    const parsed = new URL(url);
    const lower = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));

    if (parsed.pathname.endsWith("/oauth2/v2.0/authorize")) {
      return authorize(parsed);
    }
    if (parsed.pathname.endsWith("/oauth2/v2.0/token")) {
      return token(lower, body);
    }
    if (parsed.href.startsWith(GRAPH)) {
      return graph(method, parsed, lower, body);
    }
    fake.foreignRequests.push({ url, authorization: lower.authorization });
    return fail(404, "Unknown host");
  };

  fake.occurrences = (calendarId) =>
    [...fake.events.values()]
      .filter((e) => e.calendarId === calendarId)
      .flatMap((e) => {
        if (!e.recurrence) {
          return [{ event: e, start: e.start.dateTime }];
        }
        const { pattern, range } = e.recurrence;
        const time = e.start.dateTime.slice(10);
        return weeklyDays(range.startDate, range.endDate, pattern.daysOfWeek)
          .filter((day) => !e.cancelled.has(day))
          .map((day) => ({ event: e, start: `${day}${time}` }));
      });

  return fake;
}
