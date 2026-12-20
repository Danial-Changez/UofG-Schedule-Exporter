// Popup: reads the schedule from the open WebAdvisor tab, lists its terms and
// sends the ticked ones to a file or a calendar. Results come from
// chrome.storage.session, written by the service worker, so they outlive the
// popup.
import { toICS } from "./ics.js";
import { buildEvents, listTerms } from "./schedule.js";

const SCHEDULE_URL = "https://colleague-ss.uoguelph.ca/Student/Planning/DegreePlans/PrintSchedule";
const ICS_NAME = "uofg-schedule.ics";
const STALE_MS = 90 * 1000;
const RECHECK_MS = 10 * 1000;
const TARGETS = {
  google: "Google Calendar",
  outlook: "Outlook",
  ics: ".ics file",
};

const $ = (id) => document.getElementById(id);
const buttons = [...document.querySelectorAll("[data-target]")];
const jobs = {};
const pending = new Set();
let schedule = null;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((child) => child != null && child !== false));
  return node;
}

const plural = (count, noun) => `${count} ${noun}${count === 1 ? "" : "s"}`;
const localDay = (date) => date.toLocaleDateString("en-CA");

function currentTermCode(date) {
  const month = date.getMonth();
  const season = month < 4 ? "W" : month < 8 ? "S" : "F";
  return `${season}${String(date.getFullYear()).slice(2)}`;
}

async function readSchedule() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });

  if (!tab?.url?.startsWith(SCHEDULE_URL)) {
    return null;
  }
  try {
    const [injection] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      world: "MAIN",
      func: () => window.result ?? null,
    });
    return injection?.result?.Terms ? injection.result : null;
  } catch (e) {
    console.warn("Cannot read the active tab:", e.message);
    return null;
  }
}

function termRow(term, checked) {
  const detail = [plural(term.courses, "course"), term.estimated && "break dates estimated"]
    .filter(Boolean)
    .join(" · ");
  return el(
    "label",
    { className: "choice" },
    el("input", { type: "checkbox", value: term.code, checked }),
    el(
      "span",
      { className: "choice-text" },
      el("span", { textContent: term.name }),
      el("span", { className: "detail", textContent: detail }),
    ),
  );
}

function showTerms() {
  const terms = listTerms(schedule)
    .filter((term) => buildEvents(schedule, [term.code]).length > 0)
    .reverse();

  if (terms.length === 0) {
    $("message").textContent = "Your schedule has no classes with set times yet.";
    return;
  }
  const today = localDay(new Date());
  const current = terms.filter((term) => term.lastDay >= today);
  const earlier = terms.filter((term) => term.lastDay < today);
  $("current-terms").replaceChildren(...current.map((term) => termRow(term, true)));

  if (current.length === 0) {
    $("current-terms").append(
      el("p", {
        className: "empty",
        textContent: "No current or upcoming terms.",
      }),
    );
  }
  $("earlier-terms").replaceChildren(...earlier.map((term) => termRow(term, false)));
  $("earlier").hidden = earlier.length === 0;
  $("earlier").open = current.length === 0;
  $("message").hidden = true;
  $("export").hidden = false;
  updateButtons();
}

function showNotOnSchedule() {
  $("message").textContent = "Open your class schedule in WebAdvisor, then click this extension again.";
  const link = $("open-schedule");
  link.href = `${SCHEDULE_URL}?termId=${currentTermCode(new Date())}`;
  link.hidden = false;
}

const selectedTerms = () => [...document.querySelectorAll("#terms input:checked")].map((box) => box.value);

function isRunning(job) {
  return job?.status === "running" && Date.now() - job.updatedAt < STALE_MS;
}

function updateButtons() {
  const none = selectedTerms().length === 0;
  $("no-terms").hidden = !none;

  for (const button of buttons) {
    const target = button.dataset.target;
    const busy = pending.has(target) || isRunning(jobs[target]);
    button.ariaDisabled = String(none || busy);
  }
}

function summarize(target, result) {
  if (target === "ics") {
    return `${plural(result.events, "event")} saved.`;
  }
  const parts = [
    result.created > 0 && `${result.created} added`,
    result.updated > 0 && `${result.updated} updated`,
    result.removed > 0 && `${result.removed} removed`,
  ].filter(Boolean);
  return `${parts.join(", ") || "Nothing changed"}.`;
}

function describe(target, job) {
  if (isRunning(job)) {
    return {
      state: "running",
      status: "Adding",
      text: `${job.done} of ${job.total} events`,
    };
  }
  if (job.status === "running") {
    return {
      state: "failed",
      status: "Failed",
      text: "It stopped before it finished. Try again.",
    };
  }
  if (job.status === "failed") {
    return { state: "failed", status: "Failed", text: job.error };
  }
  const errors = job.result.errors ?? [];
  return {
    state: errors.length > 0 ? "partial" : "done",
    status: errors.length > 0 ? "Partly done" : "Done",
    text: summarize(target, job.result),
    errors,
  };
}

function resultRow(target, job) {
  const view = describe(target, job);
  const time =
    view.state !== "running" &&
    new Date(job.updatedAt).toLocaleTimeString("en-US", {
      hour: "numeric",
      minute: "2-digit",
    });
  const errors =
    view.errors?.length > 0 &&
    el(
      "details",
      {},
      el("summary", {
        textContent: `${plural(view.errors.length, "event")} failed`,
      }),
      el("ul", {}, ...view.errors.map((e) => el("li", { textContent: `${e.summary}: ${e.error}` }))),
    );
  return el(
    "li",
    { id: `result-${target}`, className: `result ${view.state}` },
    el(
      "div",
      { className: "result-head" },
      el("span", { className: "status", textContent: view.status }),
      el("span", { textContent: TARGETS[target] }),
      time && el("span", { className: "time", textContent: time }),
    ),
    view.state === "running" &&
      el("progress", {
        max: job.total,
        value: job.done,
        ariaLabel: `${TARGETS[target]} progress`,
      }),
    el("span", { textContent: view.text }),
    errors,
  );
}

function renderResult(target) {
  const old = $(`result-${target}`);

  if (!jobs[target]) {
    return old?.remove();
  }
  const row = resultRow(target, jobs[target]);

  if (old) {
    return old.replaceWith(row);
  }
  const order = Object.keys(TARGETS);
  const next = order
    .slice(order.indexOf(target) + 1)
    .map((t) => $(`result-${t}`))
    .find(Boolean);
  $("results").insertBefore(row, next ?? null);
}

function announce(target, before, job) {
  if (job.status === before?.status) {
    return;
  }
  const view = describe(target, job);
  $("announcer").textContent =
    view.state === "running" ? `Adding to ${TARGETS[target]}.` : `${TARGETS[target]}: ${view.status}. ${view.text}`;
}

async function saveJob(target, job) {
  await chrome.storage.session.set({
    [`job:${target}`]: { ...job, updatedAt: Date.now() },
  });
}

function download(text) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/calendar" }));
  el("a", { href: url, download: ICS_NAME }).click();
  URL.revokeObjectURL(url);
}

async function startExport(target) {
  const terms = selectedTerms();
  const events = buildEvents(schedule, terms);

  if (target === "ics") {
    download(toICS(events));
    await saveJob(target, {
      status: "done",
      result: { events: events.length },
    });
    return;
  }
  pending.add(target);
  updateButtons();
  const reply = await chrome.runtime.sendMessage({
    action: "startImport",
    target,
    events,
    terms,
  });

  if (!reply?.ok) {
    pending.delete(target);
    updateButtons();
  }
}

async function exportOrReport(target) {
  try {
    await startExport(target);
  } catch (e) {
    console.error(`Could not start the ${target} export:`, e);
    pending.delete(target);
    await saveJob(target, { status: "failed", error: e.message });
  }
}

chrome.storage.session.onChanged.addListener((changes) => {
  for (const [key, { oldValue, newValue }] of Object.entries(changes)) {
    if (!key.startsWith("job:")) {
      continue;
    }
    const target = key.slice(4);
    jobs[target] = newValue;
    pending.delete(target);

    if (newValue) {
      announce(target, oldValue, newValue);
    }
    renderResult(target);
  }
  updateButtons();
});

setInterval(() => {
  for (const [target, job] of Object.entries(jobs)) {
    if (job?.status === "running") {
      renderResult(target);
    }
  }
  updateButtons();
}, RECHECK_MS);

$("export").addEventListener("change", () => {
  updateButtons();

  if (selectedTerms().length === 0) {
    $("announcer").textContent = "Tick at least one term.";
  }
});

for (const button of buttons) {
  button.addEventListener("click", () => {
    if (button.ariaDisabled !== "true") {
      exportOrReport(button.dataset.target);
    }
  });
}

const stored = await chrome.storage.session.get(null);

for (const [key, job] of Object.entries(stored)) {
  if (key.startsWith("job:")) {
    jobs[key.slice(4)] = job;
  }
}
Object.keys(TARGETS).forEach(renderResult);

schedule = await readSchedule();

try {
  if (schedule) {
    showTerms();
  } else {
    showNotOnSchedule();
  }
} catch (e) {
  console.error("Could not list the schedule's terms:", e);
  $("message").textContent = `Could not read your schedule: ${e.message}`;
}
