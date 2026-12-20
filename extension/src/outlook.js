// Outlook provider: signs in to Microsoft with PKCE and writes schedule events
// to a "UofG Schedule" calendar through Microsoft Graph. Graph cannot take
// event ids from the client, so a re-run deletes the exported terms' events
// and writes them again. Graph has no EXDATE or RDATE: skipped dates are
// deleted occurrences and make-up dates are single events.

import { DAY_MS } from "./schedule.js";

const TIMEOUT_MS = 15 * 1000;
const CLIENT_ID = "3751d727-01d8-4cf3-8b3b-895f9e107b66";
const LOGIN = "https://login.microsoftonline.com/common/oauth2/v2.0";
const GRAPH = "https://graph.microsoft.com/v1.0";
const SCOPE = "Calendars.ReadWrite";
const TIME_ZONE = "Eastern Standard Time";
const CALENDAR_NAME = "UofG Schedule";
const CALENDAR_KEY = "outlookCalendarId";
const TERM_PROPERTY = "String {cca0eb65-ae62-4445-85db-40dc6dd35f2d} Name uofgTerm";
const WEEKDAYS = {
  SU: "sunday",
  MO: "monday",
  TU: "tuesday",
  WE: "wednesday",
  TH: "thursday",
  FR: "friday",
  SA: "saturday",
};

class GraphError extends Error {
  constructor(status, body) {
    const message = /"message":\s*"([^"]*)"/.exec(body)?.[1];
    super(message ?? `Microsoft Graph returned ${status}`);
    this.status = status;
  }
}

const base64Url = (bytes) =>
  btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");

async function signIn() {
  const redirectUri = chrome.identity.getRedirectURL();
  const verifier = base64Url(crypto.getRandomValues(new Uint8Array(32)));
  const challenge = base64Url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
  const state = crypto.randomUUID();
  const authorize = new URL(`${LOGIN}/authorize`);
  authorize.search = new URLSearchParams({
    client_id: CLIENT_ID,
    response_type: "code",
    redirect_uri: redirectUri,
    response_mode: "query",
    scope: SCOPE,
    prompt: "select_account",
    state,
    code_challenge: challenge,
    code_challenge_method: "S256",
  });
  const reply = new URL(
    await chrome.identity.launchWebAuthFlow({
      url: authorize.href,
      interactive: true,
    }),
  ).searchParams;

  if (reply.get("state") !== state) {
    throw new Error("Microsoft sign-in returned an unexpected reply.");
  }
  if (!reply.get("code")) {
    throw new Error(reply.get("error_description") ?? "Microsoft sign-in was cancelled.");
  }

  const response = await fetch(`${LOGIN}/token`, {
    method: "POST",
    body: new URLSearchParams({
      client_id: CLIENT_ID,
      grant_type: "authorization_code",
      code: reply.get("code"),
      redirect_uri: redirectUri,
      code_verifier: verifier,
      scope: SCOPE,
    }),
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  const tokens = await response.json();

  if (!response.ok) {
    throw new Error(tokens.error_description ?? "Microsoft sign-in failed.");
  }
  return tokens.access_token;
}

async function request(token, method, path, body, headers = {}) {
  const url = path.startsWith(`${GRAPH}/`) ? path : `${GRAPH}/${path}`;
  const response = await fetch(url, {
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
      ...headers,
    },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  const text = await response.text();

  if (!response.ok) {
    throw new GraphError(response.status, text);
  }
  return text ? JSON.parse(text) : null;
}

async function listAll(token, path, headers) {
  const items = [];

  for (let next = path; next;) {
    const page = await request(token, "GET", next, null, headers);
    items.push(...page.value);
    next = page["@odata.nextLink"];

    if (next && !next.startsWith(`${GRAPH}/`)) {
      throw new Error("Microsoft Graph returned a link to another host.");
    }
  }
  return items;
}

async function scheduleCalendar(token) {
  const { [CALENDAR_KEY]: saved } = await chrome.storage.local.get(CALENDAR_KEY);

  if (saved) {
    try {
      await request(token, "GET", `me/calendars/${encodeURIComponent(saved)}`);
      return saved;
    } catch (e) {
      if (![400, 403, 404].includes(e.status)) {
        throw e;
      }
      console.warn(`Saved Outlook calendar unreadable (${e.status}), looking it up by name.`);
    }
  }
  const calendars = await listAll(token, "me/calendars?$select=id,name");
  const id =
    calendars.find((c) => c.name === CALENDAR_NAME)?.id ??
    (await request(token, "POST", "me/calendars", { name: CALENDAR_NAME })).id;
  await chrome.storage.local.set({ [CALENDAR_KEY]: id });
  return id;
}

async function clearTerms(token, calendarPath, terms) {
  let removed = 0;

  for (const term of terms) {
    const value = String(term).replaceAll("'", "''");
    const filter = `singleValueExtendedProperties/Any(ep: ep/id eq '${TERM_PROPERTY}' and ep/value eq '${value}')`;
    const query = new URLSearchParams({ $filter: filter, $select: "id" });

    for (const { id } of await listAll(token, `${calendarPath}?${query}`)) {
      await request(token, "DELETE", `me/events/${encodeURIComponent(id)}`);
      removed++;
    }
  }
  return removed;
}

function toResource(event) {
  const resource = {
    subject: event.summary,
    body: { contentType: "text", content: event.description },
    location: { displayName: event.location },
    start: { dateTime: event.start, timeZone: TIME_ZONE },
    end: { dateTime: event.end, timeZone: TIME_ZONE },
    singleValueExtendedProperties: [{ id: TERM_PROPERTY, value: event.termCode }],
  };

  if (event.byDay) {
    resource.recurrence = {
      pattern: {
        type: "weekly",
        interval: 1,
        daysOfWeek: event.byDay.map((code) => WEEKDAYS[code]),
        firstDayOfWeek: "sunday",
      },
      range: {
        type: "endDate",
        startDate: event.start.slice(0, 10),
        endDate: event.until,
        recurrenceTimeZone: TIME_ZONE,
      },
    };
  }
  return resource;
}

async function deleteSkippedDates(token, seriesId, event) {
  const skipped = new Set(event.exdates.map((d) => d.slice(0, 10)));
  const after = (day, days) => new Date(Date.parse(`${day}T00:00:00Z`) + days * DAY_MS).toISOString();
  const query = new URLSearchParams({
    startDateTime: after(event.start.slice(0, 10), -1),
    endDateTime: after(event.until, 2),
    $select: "start",
  });
  const instances = await listAll(token, `me/events/${encodeURIComponent(seriesId)}/instances?${query}`, {
    Prefer: `outlook.timezone="${TIME_ZONE}"`,
  });

  for (const instance of instances) {
    if (!skipped.has(instance.start.dateTime.slice(0, 10))) {
      continue;
    }
    await request(token, "DELETE", `me/events/${encodeURIComponent(instance.id)}`);
  }
}

async function writeEvent(token, path, event) {
  const series = await request(token, "POST", path, toResource(event));

  if (event.exdates.length > 0) {
    await deleteSkippedDates(token, series.id, event);
  }
  const endTime = event.end.slice(10);

  for (const start of event.rdates) {
    const single = {
      ...event,
      byDay: null,
      start,
      end: start.slice(0, 10) + endTime,
    };
    await request(token, "POST", path, toResource(single));
  }
}

export async function importEvents(events, terms, onProgress = () => {}) {
  const token = await signIn();
  const calendar = await scheduleCalendar(token);
  const path = `me/calendars/${encodeURIComponent(calendar)}/events`;
  const result = {
    created: 0,
    removed: await clearTerms(token, path, terms),
    errors: [],
  };

  for (const [index, event] of events.entries()) {
    try {
      await writeEvent(token, path, event);
      result.created++;
    } catch (e) {
      console.warn(`Outlook rejected ${event.summary}:`, e.message);
      result.errors.push({ summary: event.summary, error: e.message });
    }
    onProgress(index + 1);
  }
  return result;
}
