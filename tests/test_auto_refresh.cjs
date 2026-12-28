const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const code = fs.readFileSync(path.join(__dirname, "../assets/auto-refresh.js"), "utf8");

function harness({edition = "2026-12-28T20:10:23Z", response, failure} = {}) {
  let reloads = 0, now = 1000, interval, intervalMs;
  const requests = [], listeners = {};
  const doc = {
    hidden: false,
    querySelector: () => ({getAttribute: () => edition}),
    addEventListener: (name, fn) => { listeners[name] = fn; }
  };
  class Clock extends Date { static now() { return now; } }
  vm.runInNewContext(code, {
    document: doc,
    window: {location: {href: "https://extremebrain.com/", reload: () => { reloads++; }}},
    URL, Date: Clock, AbortController, Number, NaN,
    setTimeout: () => 1, clearTimeout: () => {},
    setInterval: (fn, ms) => { interval = fn; intervalMs = ms; },
    fetch: async (url, options) => {
      requests.push({url: url.href, cache: options.cache, credentials: options.credentials});
      if (failure) throw Error("Network failed");
      return response || {ok: true, json: async () => ({edition: "2026-12-28T20:10:23Z"})};
    }
  });
  return {run: () => interval(), intervalMs, requests, reloads: () => reloads,
          advance: (ms) => { now += ms; }, visible: () => listeners.visibilitychange(),
          doc};
}

test("polls after 15 minutes and does not reload the same edition", async () => {
  const h = harness();
  assert.equal(h.intervalMs, 900000);
  assert.equal(h.requests.length, 0);
  await h.run();
  assert.equal(h.reloads(), 0);
  assert.match(h.requests[0].url, /^https:\/\/extremebrain\.com\/edition\.json\?_check=/);
  assert.equal(h.requests[0].cache, "no-store");
});

test("reloads once only for a newer deployed edition", async () => {
  const h = harness({response: {ok: true, json: async () => ({edition: "2026-12-28T21:10:00Z"})}});
  await h.run();
  await h.run();
  assert.equal(h.reloads(), 1);
  assert.equal(h.requests.length, 1);
});

test("does not reload for older, invalid or unavailable markers", async () => {
  for (const response of [
    {ok: true, json: async () => ({edition: "2026-12-28T19:00:00Z"})},
    {ok: true, json: async () => ({edition: "bad-date"})},
    {ok: false},
    {ok: true, json: async () => {throw Error("malformed");}}
  ]) {
    const h = harness({response});
    await h.run();
    assert.equal(h.reloads(), 0);
  }
  const h = harness({failure: true});
  await h.run();
  assert.equal(h.reloads(), 0);
});

test("checks for overdue updates when a background tab becomes visible", async () => {
  const h = harness();
  h.advance(899999);
  await h.visible();
  assert.equal(h.requests.length, 0);
  h.doc.hidden = true;
  h.advance(2);
  await h.visible();
  assert.equal(h.requests.length, 0);
  h.doc.hidden = false;
  await h.visible();
  assert.equal(h.requests.length, 1);
});

test("missing or invalid edition timestamp never schedules polling", () => {
  assert.equal(harness({edition: "invalid"}).intervalMs, undefined);
});
