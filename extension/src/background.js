// Runs calendar imports for the popup, one at a time per destination. Each
// job lives in chrome.storage.session under job:<target>, so the popup can
// close and reopen without losing progress or the result. A running job
// refreshes its timestamp so the popup can tell it from one that died.
import * as google from "./google.js";
import * as outlook from "./outlook.js";

const PROVIDERS = { google, outlook };
const HEARTBEAT_MS = 20 * 1000;
const LEGACY_KEYS = ["exportOptions", "selectedTerms", "popupLastView", "outlook_client_id"];

const running = new Set();

async function saveJob(target, job) {
  await chrome.storage.session.set({
    [`job:${target}`]: { ...job, updatedAt: Date.now() },
  });
}

async function runImport(target, events, terms) {
  running.add(target);
  let job = { status: "running", done: 0, total: events.length };
  const heartbeat = setInterval(() => saveJob(target, job), HEARTBEAT_MS);

  try {
    await saveJob(target, job);
    const result = await PROVIDERS[target].importEvents(events, terms, (done) => {
      job = { ...job, done };
      return saveJob(target, job);
    });
    job = { status: "done", result };
  } catch (e) {
    console.error(`${target} import failed:`, e);
    job = { status: "failed", error: e.message };
  }
  clearInterval(heartbeat);

  try {
    await saveJob(target, job);
  } finally {
    running.delete(target);
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg?.action !== "startImport" || !Object.hasOwn(PROVIDERS, msg.target) || running.has(msg.target)) {
    sendResponse({ ok: false });
    return false;
  }
  runImport(msg.target, msg.events ?? [], msg.terms ?? []);
  sendResponse({ ok: true });
  return false;
});

chrome.runtime.onInstalled.addListener(async ({ reason }) => {
  if (reason !== "update") {
    return;
  }
  const stored = await chrome.storage.local.get(null);
  const stale = Object.keys(stored).filter(
    (key) => key.startsWith("job:") || key.startsWith("auth:") || LEGACY_KEYS.includes(key),
  );
  await chrome.storage.local.remove(stale);
});
