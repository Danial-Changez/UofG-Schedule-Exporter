// Google provider: writes schedule events to a "UofG Schedule" calendar the
// extension creates. Event ids come from each event's UID, so a re-run updates
// events in place and removes the ones a term no longer has.
import { TIME_ZONE, recurrenceLines } from "./schedule.js";

const TIMEOUT_MS = 15 * 1000;

const API = "https://www.googleapis.com/calendar/v3";
const SCOPE = "https://www.googleapis.com/auth/calendar.app.created";
const CALENDAR_NAME = "UofG Schedule";
const CALENDAR_KEY = "googleCalendarId";
const TERM_PROPERTY = "uofgTerm";

class GoogleApiError extends Error {
  constructor(status, body) {
    const message = /"message":\s*"([^"]*)"/.exec(body)?.[1];
    super(message ?? `Google Calendar returned ${status}`);
    this.status = status;
  }
}

async function getToken() {
  const { token, grantedScopes } = await chrome.identity.getAuthToken({
    interactive: true,
  });

  if (grantedScopes && !grantedScopes.includes(SCOPE)) {
    await chrome.identity.removeCachedAuthToken({ token });
    throw new Error("Google sign-in did not allow calendar access.");
  }
  return token;
}

async function request(session, method, path, body) {
  const send = () =>
    fetch(`${API}/${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${session.token}`,
        "Content-Type": "application/json",
      },
      body: body ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  let response = await send();

  if (response.status === 401) {
    await chrome.identity.removeCachedAuthToken({ token: session.token });
    session.token = await getToken();
    response = await send();
  }
  const text = await response.text();

  if (!response.ok) {
    throw new GoogleApiError(response.status, text);
  }
  return text ? JSON.parse(text) : null;
}

async function scheduleCalendar(session) {
  const { [CALENDAR_KEY]: saved } = await chrome.storage.local.get(CALENDAR_KEY);

  if (saved) {
    try {
      await request(session, "GET", `calendars/${encodeURIComponent(saved)}`);
      return saved;
    } catch (e) {
      if (e.status !== 404 && e.status !== 403) {
        throw e;
      }
      console.warn("The saved Google calendar is gone, creating a new one.");
    }
  }
  const created = await request(session, "POST", "calendars", {
    summary: CALENDAR_NAME,
    timeZone: TIME_ZONE,
  });
  await chrome.storage.local.set({ [CALENDAR_KEY]: created.id });
  return created.id;
}

async function eventId(uid) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(uid));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function toResource(event) {
  const resource = {
    summary: event.summary,
    description: event.description,
    location: event.location,
    start: { dateTime: event.start, timeZone: TIME_ZONE },
    end: { dateTime: event.end, timeZone: TIME_ZONE },
    status: "confirmed",
    extendedProperties: { private: { [TERM_PROPERTY]: event.termCode } },
  };
  const recurrence = recurrenceLines(event);

  if (recurrence.length > 0) {
    resource.recurrence = recurrence;
  }
  return resource;
}

async function upsert(session, events, id, resource) {
  try {
    await request(session, "POST", events, { id, ...resource });
    return "created";
  } catch (e) {
    if (e.status !== 409) {
      throw e;
    }
    console.debug(`Event ${id} exists, updating it.`);
  }
  await request(session, "PUT", `${events}/${id}`, resource);
  return "updated";
}

async function termEventIds(session, events, term) {
  const ids = [];
  let pageToken = "";

  do {
    const query = new URLSearchParams({
      privateExtendedProperty: `${TERM_PROPERTY}=${term}`,
      maxResults: "250",
    });

    if (pageToken) {
      query.set("pageToken", pageToken);
    }
    const page = await request(session, "GET", `${events}?${query}`);

    for (const item of page.items ?? []) {
      if (!item.recurringEventId) {
        ids.push(item.id);
      }
    }
    pageToken = page.nextPageToken ?? "";
  } while (pageToken);
  return ids;
}

export async function importEvents(events, terms, onProgress = () => {}) {
  const session = { token: await getToken() };
  const calendar = await scheduleCalendar(session);
  const path = `calendars/${encodeURIComponent(calendar)}/events`;
  const result = { created: 0, updated: 0, removed: 0, errors: [] };
  const kept = new Set();

  for (const [index, event] of events.entries()) {
    const id = await eventId(event.uid);
    kept.add(id);

    try {
      result[await upsert(session, path, id, toResource(event))]++;
    } catch (e) {
      console.warn(`Google rejected ${event.summary}:`, e.message);
      result.errors.push({ summary: event.summary, error: e.message });
    }
    onProgress(index + 1);
  }

  for (const term of terms) {
    for (const id of await termEventIds(session, path, term)) {
      if (kept.has(id)) {
        continue;
      }
      try {
        await request(session, "DELETE", `${path}/${id}`);
        result.removed++;
      } catch (e) {
        if (e.status !== 410) {
          throw e;
        }
        console.debug(`Event ${id} was already deleted.`);
      }
    }
  }
  return result;
}
