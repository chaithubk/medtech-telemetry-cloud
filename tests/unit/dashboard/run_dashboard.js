// Runs frontend/static/dashboard.js against a stub page with a manual clock and canned
// responses. Reads {now, routes} and a list of steps from stdin, prints the page after each.
"use strict";
const fs = require("fs");
const vm = require("vm");

const { now, steps } = JSON.parse(fs.readFileSync(0, "utf8"));
let browserMs = now, elapsedMs = 0, routes = {}, socket = null, onLoad = null;
const timers = [];
const elements = {};
const bodyClasses = new Set();

function element() {
  let text = "";
  return {
    className: "", style: {}, children: [], listeners: {},
    get textContent() { return this.children.length ? this.children.map((c) => c.textContent).join("|") : text; },
    set textContent(value) { text = String(value); this.children = []; },
    appendChild(child) { this.children.push(child); },
    addEventListener(name, fn) { this.listeners[name] = fn; },
  };
}

class FakeDate extends Date {
  constructor(...args) { super(...(args.length ? args : [browserMs])); }
  static now() { return browserMs; }
}
class WebSocket {
  constructor() { socket = this; this.readyState = WebSocket.OPEN; }
  close() {}
}
WebSocket.OPEN = 1;

const charts = [];
const context = {
  Date: FakeDate, WebSocket, console,
  performance: { now: () => elapsedMs },
  Chart: class { constructor(_, config) { this.data = config.data; charts.push(this); } update() {} },
  document: {
    getElementById: (id) => (elements[id] = elements[id] || element()),
    createElement: element,
    body: { classList: { toggle: (c, on) => (on ? bodyClasses.add(c) : bodyClasses.delete(c)) } },
  },
  setInterval: (fn, ms) => timers.push({ fn, ms }),
  clearInterval() {}, setTimeout() {}, clearTimeout() {},
  fetch: async (url) => {
    const route = routes[url.split("?")[0]];
    if (route === undefined) throw new Error("network error");
    return {
      ok: route !== null, status: route === null ? 500 : 200,
      headers: { get: () => new Date(routes.serverTime ?? browserMs).toUTCString() },
      json: async () => route,
    };
  },
};
context.window = { location: { protocol: "http:", host: "test" }, addEventListener: (n, fn) => { if (n === "load") onLoad = fn; } };

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

(async () => {
  vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), context);
  const pages = [];
  for (const step of steps) {
    if (step.routes) routes = step.routes;
    if (step.load) onLoad();
    if (step.message) socket.onmessage({ data: JSON.stringify(step.message) });
    if (step.disconnect) { socket.readyState = 3; socket.onclose(); }
    for (let i = 0; i < (step.advance_s || 0); i++) {
      browserMs += 1000; elapsedMs += 1000;
      for (const t of timers) if (elapsedMs % t.ms === 0) t.fn();
      await settle();
    }
    await settle();
    const page = { stale: bodyClasses.has("stale"), hrPoints: charts.length ? charts[0].data.datasets[0].data.length : 0 };
    for (const [id, el] of Object.entries(elements)) page[id] = el.textContent;
    pages.push(page);
  }
  process.stdout.write(JSON.stringify(pages));
})().catch((e) => { console.error(e); process.exit(1); });
