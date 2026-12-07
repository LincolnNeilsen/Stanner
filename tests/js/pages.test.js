const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { pathToFileURL } = require("node:url");
const { JSDOM } = require("jsdom");

function load(template, body) {
  const html = fs.readFileSync(path.join(__dirname, "../../web/templates", template), "utf8");
  const code = html.slice(html.indexOf("<script>") + "<script>".length, html.indexOf("</script>"));
  const built = path.join(__dirname, "build", template.replace(".html", ".js"));
  fs.mkdirSync(path.dirname(built), { recursive: true });
  fs.writeFileSync(built, code);
  const markup = body ?? html.slice(0, html.indexOf("<script>")).replace(/\{%[\s\S]*?%\}/g, "").replace(/\{\{[\s\S]*?\}\}/g, "#");
  const dom = new JSDOM(`<!doctype html><body>${markup}</body>`, { runScripts: "outside-only" });
  const w = dom.window, waiting = [];
  w.setTimeout = fn => waiting.push(fn);
  w.matchMedia = () => ({ matches: false });
  new vm.Script(code, { filename: pathToFileURL(built).href }).runInContext(dom.getInternalVMContext());
  const $ = s => w.document.querySelector(s);
  const fire = (s, type) => {
    const e = new w.Event(type, { bubbles: true, cancelable: true });
    (typeof s === "string" ? $(s) : s).dispatchEvent(e);
    return e;
  };
  return { w, $, fire, $$: s => [...w.document.querySelectorAll(s)], text: s => $(s).textContent.replace(/\s+/g, " ").trim(),
    click: s => fire(s, "click"), type: (s, value) => { $(s).value = value; fire(s, "input"); },
    tick: () => waiting.splice(0).forEach(fn => fn()) };
}

const field = id => `<input id="${id}" name="${id}"><span id="e-${id}"></span>`;
const account = mode => `<form id="account" data-mode="${mode}">${mode === "register" ? field("name") : ""}${field("email")}
  <input id="password" type="password"><button type="button" id="toggle">Show</button><span id="e-password"></span>
  ${mode === "register" ? `<span id="strength" hidden><span id="meter"><i></i><i></i><i></i><i></i></span><b id="meterlabel"></b></span>
  <input id="confirm" type="password"><span id="e-confirm"></span><input id="agree" type="checkbox"><span id="e-agree"></span>` : ""}
  <button id="submit">Go</button></form><span id="holder">—</span>`;

test("registration checks every field and then keeps checking", () => {
  const p = load("_account.html", account("register"));
  assert.equal(p.fire("#account", "submit").defaultPrevented, true);
  assert.equal(p.text("#e-name"), "Add a display name.");
  assert.equal(p.text("#e-email"), "Enter your email.");
  assert.equal(p.text("#e-password"), "Enter your password.");
  assert.match(p.text("#e-agree"), /privacy policy/);
  p.type("#email", "nope");
  assert.match(p.text("#e-email"), /doesn't look right/);
  p.type("#password", "short");
  assert.match(p.text("#e-password"), /at least 8/);
  for (const [value, label] of [["short", "Too short"], ["longenough", "Weak"], ["Longenough1", "Okay"],
    ["Longenough123", "Good"], ["Longenough123!", "Strong"]]) {
    p.type("#password", value);
    assert.equal(p.text("#meterlabel"), label, value);
  }
  assert.equal(p.$("#strength").hidden, false);
  assert.match(p.text("#e-confirm"), /don't match/);
  p.type("#confirm", "Longenough123!");
  p.type("#name", "Morgan");
  assert.equal(p.text("#holder"), "Morgan");
  p.type("#email", "mk@example.com");
  p.$("#agree").checked = true;
  p.fire("#agree", "change");
  assert.equal(p.fire("#account", "submit").defaultPrevented, false);
  assert.equal(p.text("#submit"), "Creating account…");
});

test("log in asks only for email and password and can show the password", () => {
  const p = load("_account.html", account("login"));
  p.type("#email", "mk@example.com");
  assert.equal(p.text("#holder"), "mk@example.com");
  assert.equal(p.text("#e-email"), "");
  p.click("#toggle");
  assert.deepEqual([p.$("#password").type, p.text("#toggle")], ["text", "Hide"]);
  p.click("#toggle");
  assert.equal(p.$("#password").type, "password");
  p.type("#password", "x");
  assert.equal(p.fire("#account", "submit").defaultPrevented, false);
  assert.equal(p.text("#submit"), "Logging in…");
});

const read = file => fs.readFileSync(path.join(__dirname, "../../web/static", file), "utf8");
const between = (html, from, to) => html.slice(html.indexOf(from) + from.length, html.indexOf(to, html.indexOf(from)));

test("the demo is the real dashboard filled with sample data", async t => {
  const index = read("index.html");
  const dom = new JSDOM(`<!doctype html><body>${between(index, "<body>", "<script>")}</body>`,
    { runScripts: "outside-only", url: "http://stanner.test/demo" });
  const w = dom.window;
  t.after(() => w.close());
  w.scrollTo = () => {};
  w.matchMedia = () => ({ matches: false });
  const built = path.join(__dirname, "build", "demo.js");
  fs.mkdirSync(path.dirname(built), { recursive: true });
  fs.writeFileSync(built, between(read("demo.html"), "<script>", "</script>"));
  const context = dom.getInternalVMContext();
  new vm.Script(fs.readFileSync(built, "utf8"), { filename: pathToFileURL(built).href }).runInContext(context);
  new vm.Script(between(index, "<script>", "</script>")).runInContext(context);
  const wait = (ms = 30) => new Promise(done => setTimeout(done, ms));
  const $ = s => w.document.querySelector(s), count = s => w.document.querySelectorAll(s).length;
  const go = async hash => { w.location.hash = hash; await wait(); };
  const click = async s => { $(s).dispatchEvent(new w.MouseEvent("click", { bubbles: true, cancelable: true })); await wait(); };
  await wait();
  assert.ok(count("#case [data-open]") >= 8);
  assert.ok(count("#case .dot.rel") && count("#case .dot.show"));
  await click('[data-sort="az"]');
  assert.equal(w.localStorage.length, 0);
  await click("#case [data-open]");
  await wait(600);
  assert.ok(count("#pane .row") >= 2);
  await click("#drawer [data-star]");
  assert.equal($("#drawer [data-star]").title, "Create a free account to make changes.");
  const leaves = new w.MouseEvent("click", { bubbles: true, cancelable: true });
  w.document.body.insertAdjacentHTML("beforeend", '<a id="away" href="/profile">away</a>');
  $("#away").dispatchEvent(leaves);
  assert.equal(leaves.defaultPrevented, true);
  await go("#/concerts");
  assert.ok(count("#book .polaroid") >= 8);
  await go("#/tours");
  assert.ok(count("#stops .stop") >= 3 && count("#stops .stop.past"));
  await go("#/releases");
  assert.ok(count("#rundown [data-story]") >= 3);
  await go("#/groups");
  assert.ok(count("[data-frame]") >= 2);
});

test("landing demos scale to their box, and stay unscaled on phones", () => {
  const p = load("landing.html");
  const boxes = p.$$(".demo");
  assert.deepEqual(boxes.map(b => b.querySelector("iframe").getAttribute("src")),
    ["/demo#/", "/demo#/concerts", "/demo#/tours", "/demo#/releases", "/demo#/groups"]);
  boxes.forEach(b => Object.defineProperty(b, "clientWidth", { value: 550 }));
  const state = () => [boxes[0].querySelector("iframe").style.transform, boxes[0].style.height];
  p.w.matchMedia = () => ({ matches: false });
  p.w.onresize();
  assert.deepEqual(state(), ["scale(0.5)", "435px"]);
  p.w.matchMedia = () => ({ matches: true });
  p.w.onresize();
  assert.deepEqual(state(), ["", ""]);
});
