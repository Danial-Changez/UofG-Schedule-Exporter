// The service worker's guards: one import per destination at a time, calendar
// targets only, and a final result that a late heartbeat cannot overwrite.
import { expect } from "chai";

describe("service worker", () => {
  const originals = {};
  let send;
  let session;
  let signIns;

  before(async () => {
    originals.chrome = global.chrome;
    originals.error = console.error;
    console.error = () => {};
    session = {};
    signIns = 0;
    global.chrome = {
      runtime: {
        onMessage: { addListener: (listener) => (send = listener) },
        onInstalled: { addListener: () => {} },
      },
      storage: {
        session: { set: async (items) => Object.assign(session, items) },
        local: { get: async () => ({}), set: async () => {} },
      },
      identity: {
        getRedirectURL: () => "https://example.chromiumapp.org/",
        launchWebAuthFlow: () => {
          signIns++;
          return new Promise(() => {});
        },
      },
    };
    await import("../src/background.js");
  });

  after(() => {
    global.chrome = originals.chrome;
    console.error = originals.error;
  });

  const start = (target) =>
    new Promise((resolve) => send({ action: "startImport", target, events: [], terms: [] }, {}, resolve));

  it("refuses a second import to a calendar that is still running", async () => {
    expect(await start("outlook")).to.deep.equal({ ok: true });
    expect(await start("outlook")).to.deep.equal({ ok: false });
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(signIns).to.equal(1);
    expect(session["job:outlook"]).to.include({ status: "running" });
  });

  it("keeps the final result when a heartbeat is due as the import ends", async () => {
    const timers = { set: global.setInterval, clear: global.clearInterval };
    const write = chrome.storage.session.set;
    const ticks = new Map();
    global.setInterval = (tick) => {
      const id = Symbol("heartbeat");
      ticks.set(id, tick);
      return id;
    };
    global.clearInterval = (id) => ticks.delete(id);
    chrome.storage.session.set = async (items) => {
      await write(items);

      if (items["job:google"]?.status !== "running") {
        for (const tick of ticks.values()) {
          tick();
        }
      }
    };
    try {
      expect(await start("google")).to.deep.equal({ ok: true });
      await new Promise((resolve) => setTimeout(resolve, 10));
    } finally {
      global.setInterval = timers.set;
      global.clearInterval = timers.clear;
      chrome.storage.session.set = write;
    }
    expect(session["job:google"]).to.include({ status: "failed" });
  });

  it("refuses targets that are not calendars", async () => {
    expect(await start("constructor")).to.deep.equal({ ok: false });
    expect(await start("ics")).to.deep.equal({ ok: false });
  });
});
