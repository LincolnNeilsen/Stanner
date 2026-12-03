const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { pathToFileURL } = require("node:url");
const { JSDOM, VirtualConsole } = require("jsdom");

const html = fs.readFileSync(path.join(__dirname, "../../web/static/index.html"), "utf8");
const source = html.slice(html.indexOf("<script>") + "<script>".length, html.indexOf("</script>"));
const built = path.join(__dirname, "build", "dashboard.js");
fs.mkdirSync(path.dirname(built), { recursive: true });
fs.writeFileSync(built, source);
const script = new vm.Script(source, { filename: pathToFileURL(built).href });
const page = html.slice(0, html.indexOf("<script>")) + "</body></html>";

const GROUP = "11111111-1111-1111-1111-111111111111";
const MEMBER = "22222222-2222-2222-2222-222222222222";
const UNIT = "33333333-3333-3333-3333-333333333333";
const FORMER = "44444444-4444-4444-4444-444444444444";
const SOLO = "55555555-5555-5555-5555-555555555555";

function artist(id, name, extra = {}) {
  return { id, name, mb_name: name, kind: "person", youtube_channel_id: null, genres: [], default_genres: [],
    custom_genres: false, children: [], parents: [], counts: {}, total: 0, last: null, new_release: false, ...extra };
}

function graph() {
  const child = (id, relation, ended = false) => ({ id, relation, ended });
  return {
    seeds: [GROUP, SOLO],
    artists: {
      [GROUP]: artist(GROUP, "Band", { mb_name: "The Band", kind: "group", youtube_channel_id: "UCx",
        genres: ["rock", "pop"], default_genres: ["rock"], custom_genres: true, last: "2026-01-02T10:00:00+00:00",
        counts: { release: 2, video: 1 }, total: 3,
        children: [child(MEMBER, "member"), child(MEMBER, "alias"), child(UNIT, "subgroup"), child(FORMER, "member", true)] }),
      [MEMBER]: artist(MEMBER, "Ann", { parents: [child(GROUP, "member")], counts: { concert: 1 }, total: 1 }),
      [UNIT]: artist(UNIT, "Duo", { kind: "group", parents: [child(GROUP, "subgroup")], children: [child(MEMBER, "member")] }),
      [FORMER]: artist(FORMER, "Zed", { parents: [child(GROUP, "member", true)] }),
      [SOLO]: artist(SOLO, "Cara", { mb_name: null, genres: null, default_genres: null }),
    },
    groups: [
      { id: 1, name: "Favorites", favorite: true, members: [GROUP] },
      { id: 2, name: "Road", favorite: false, members: [SOLO, "gone"] },
      { id: 3, name: "Empty", favorite: false, members: [] },
    ],
  };
}

const settle = () => new Promise(resolve => setTimeout(resolve, 10));

async function start(t, options = {}) {
  const errors = [];
  const consoleSink = new VirtualConsole();
  consoleSink.on("jsdomError", e => errors.push(e.message));
  const dom = new JSDOM(page, { url: `http://stanner.test/app${options.hash || ""}`, runScripts: "outside-only",
    virtualConsole: consoleSink });
  const w = dom.window;
  t.after(() => w.close());

  const calls = [];
  const state = { graph: options.graph || graph() };
  const routes = {
    "/api/me": () => ({ email: "me@example.com", name: "Morgan Kay", home_at: null, csrf: "token", home: false, units: "km", order: "date", admin: false }),
    "/api/graph": () => state.graph,
    "/api/events": () => [],
    "/api/upcoming": () => ({ concerts: [], releases: [], teasers: [], played: [] }),
    ...options.routes,
  };
  w.fetch = async (url, init = {}) => {
    const [route] = url.split("?");
    const body = init.body && JSON.parse(init.body);
    calls.push({ url, route, body, headers: init.headers });
    const found = await (routes[route] || (() => ({ ok: true })))(body, url);
    if (found instanceof Reply) return found;
    return new Reply(200, found);
  };

  const timers = new Map();
  let next = 1;
  const realTimeout = w.setTimeout.bind(w);
  w.setTimeout = (fn, ms) => {
    if (!ms) return realTimeout(fn, 0);
    timers.set(-next, fn);
    return -next++;
  };
  w.clearTimeout = id => timers.delete(id);
  const intervals = [];
  w.setInterval = fn => intervals.push(fn);
  w.scrollTo = () => {};
  w.matchMedia = query => ({ matches: Boolean(options.narrow) && query.includes("max-width") });
  for (const [key, value] of Object.entries(options.storage || {})) w.localStorage.setItem(key, value);
  if (options.brokenStorage) {
    w.Storage.prototype.getItem = w.Storage.prototype.setItem = () => { throw new Error("blocked"); };
  }

  const context = dom.getInternalVMContext();
  script.runInContext(context);
  await settle();

  const $ = selector => w.document.querySelector(selector);
  const $$ = selector => [...w.document.querySelectorAll(selector)];
  return {
    w, $, $$, calls, routes, state, errors, intervals, settle,
    run: code => vm.runInContext(code, context),
    text: selector => $(selector).textContent.replace(/\s+/g, " ").trim(),
    sent: route => calls.filter(c => c.route === route),
    async click(target) {
      (typeof target === "string" ? $(target) : target).dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true }));
      await settle();
    },
    async fire(target, type) {
      (typeof target === "string" ? $(target) : target).dispatchEvent(new w.Event(type, { bubbles: true, cancelable: true }));
      await settle();
    },
    async type(selector, value, type = "input") {
      $(selector).value = value;
      await this.fire(selector, type);
    },
    async key(key, target) {
      (target ? $(target) : w.document.body).dispatchEvent(new w.KeyboardEvent("keydown", { key, bubbles: true }));
      await settle();
    },
    async go(hash) {
      w.location.hash = hash;
      await settle();
    },
    async tick() {
      const due = [...timers.values()];
      timers.clear();
      due.forEach(fn => fn());
      await settle();
    },
  };
}

class Reply {
  constructor(status, body) {
    this.status = status;
    this.ok = status < 400;
    this.body = body;
  }

  async json() {
    if (this.body === undefined) throw new Error("not JSON");
    return this.body;
  }
}

const fail = (status, body) => () => new Reply(status, body);
const offline = () => { throw new Error("offline"); };

module.exports = { start, graph, fail, offline, Reply, GROUP, MEMBER, UNIT, FORMER, SOLO };
