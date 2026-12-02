const test = require("node:test");
const assert = require("node:assert/strict");
const { start, graph, fail, offline, Reply, GROUP, MEMBER, UNIT, FORMER, SOLO } = require("./harness");

const future = days => new Date(Date.now() + days * 86400000).toISOString();
const midnight = days => `${future(days).slice(0, 10)}T00:00:00+00:00`;
const event = (id, extra = {}) => ({ source: "jambase", source_id: id, artist_id: GROUP, type: "concert",
  title: `Show ${id}`, url: "https://tickets.test/1", event_time: future(10), published_at: null, payload: {},
  ...extra });

test("text helpers escape and format", async t => {
  const p = await start(t);
  assert.equal(p.run(`esc('<a href="x">&\\'')`), "&lt;a href=&quot;x&quot;&gt;&amp;&#39;");
  assert.equal(p.run("esc(null)"), "");
  assert.equal(p.run("fmt(undefined)"), "0");
  assert.equal(p.run("day(null)"), "");
  assert.match(p.run("day('2026-03-04T00:00:00+00:00')"), /2026/);
  assert.equal(p.run("ago(null)"), "never");
  for (const [minutes, shown] of [[5, "5 min ago"], [180, "3 h ago"], [4320, "3 days ago"]]) {
    assert.equal(p.run(`ago(new Date(Date.now() - ${minutes} * 60000).toISOString())`), shown);
  }
  assert.match(p.run("money({ price_min: 10, price_max: 20, currency: 'USD' })"), /10.* to .*20/);
  assert.match(p.run("money({ price_min: 10, currency: 'USD' })"), /^from /);
  assert.equal(p.run("money({ price_min: 10 })"), "from 10");
  assert.equal(p.run("money({ price_min: 10, currency: 'bad!' })"), "from 10 bad!");
  assert.match(p.run("countryName('US')"), /United States/);
  assert.equal(p.run("countryName('Utah')"), "Utah");
  p.run("Intl.DisplayNames = function () { throw new Error('unsupported'); }");
  assert.equal(p.run("countryName('US')"), "US");
});

test("an event shows where, when, price and links", async t => {
  const p = await start(t);
  const render = (e, showArtist = true) => {
    p.w.e = e;
    return p.run(`eventHtml(e, ${showArtist})`);
  };
  const full = render(event("1", { km: 100, best: 0, also: [{ source: "ticketmaster", url: "https://t.test" },
    { source: "other", url: null }], payload: { venue: "Hall", city: "Provo", country: "US", status: "cancelled",
    tour: "World", kinds: ["Album"], songs: 12, price_min: 30, currency: "USD" } }));
  for (const text of ["in 10 days", "Band", "JamBase", "also on Ticketmaster", "also on other", "100 km away",
    "Add to calendar", "Hall, Provo, US", "cancelled", "World", "Album", "12 songs", "from ", "nofollow"]) {
    assert.ok(full.includes(text), text);
  }
  assert.ok(render(event("2", { event_time: midnight(0) })).includes("today"));
  assert.ok(render(event("3", { event_time: future(1) })).includes("in 1 day<"));
  const video = render(event("v", { source: "youtube", type: "video", url: null, artist_id: "nobody",
    published_at: "2020-01-01T10:00:00+00:00", payload: null }));
  assert.ok(video.includes("i.ytimg.com"));
  assert.ok(!video.includes("<a href"));
  assert.ok(render(event("4", { event_time: null, payload: { first_release_date: "2026" } }), false).includes(">2026<"));
  p.run("UNITS = 'mi'");
  assert.ok(render(event("5", { km: 100 })).includes("62 mi away"));
});

test("requests explain what went wrong", async t => {
  const p = await start(t);
  const message = async handler => {
    p.routes["/x"] = handler;
    return p.run("api('/x').then(() => 'ok', e => e.message)");
  };
  assert.equal(await message(fail(500, { error: "Nope." })), "Nope.");
  assert.match(await message(fail(500)), /error 500/);
  assert.match(await message(offline), /Could not reach Stanner/);
  assert.match(await message(fail(200)), /Could not reach Stanner/);
  await message(fail(401, { error: "login required" }));
  assert.ok(p.errors.some(e => /navigation/i.test(e)));
});

test("a failed start offers to try again", async t => {
  let up = false;
  const p = await start(t, { routes: { "/api/graph": () => (up ? graph() : new Reply(500)) } });
  assert.match(p.text("#view"), /error 500/);
  up = true;
  await p.click("#view button");
  assert.match(p.text("#view"), /Everything you follow/);
  assert.equal(p.text("#who"), "me@example.com");
  assert.equal(p.$("#csrf").value, "token");
});

test("a failed account lookup does not break the page", async t => {
  const p = await start(t, { routes: { "/api/me": fail(500) } });
  assert.match(p.text("#view"), /error 500/);
  await p.click("#view button");
});

test("the tree expands, filters and opens artists", async t => {
  const p = await start(t);
  const names = () => p.$$("#tree .nm").map(n => n.textContent.trim());
  assert.deepEqual(names(), ["Band", "Cara"]);
  await p.click(`#tree [data-toggle="${GROUP}"]`);
  assert.deepEqual(names(), ["Band", "Duo", "Ann", "Zed", "Cara"]);
  await p.click(`#tree [data-toggle="${GROUP}"]`);
  assert.deepEqual(names(), ["Band", "Cara"]);
  await p.type("#find", "ann");
  assert.deepEqual(names(), ["Ann · Band"]);
  await p.type("#find", "the band");
  assert.deepEqual(names(), ["Band"]);
  await p.type("#find", "nobody");
  assert.match(p.text("#tree"), /No match/);
  await p.type("#find", "");
  p.$("#side").classList.add("open");
  await p.click("#tree .node .nm");
  assert.equal(p.w.location.hash, `#/a/${GROUP}`);
  assert.ok(!p.$("#side").classList.contains("open"));
  await p.type("#find", "cara");
  await p.go(`#/a/${SOLO}`);
  assert.ok(p.$("#tree .node").classList.contains("active"));
  await p.click("#tree");
});

test("genre sorting and collapsed headings are remembered", async t => {
  const p = await start(t, { storage: { byGenre: "1", closedGenres: '["rock"]' } });
  const heads = () => p.$$("#tree [data-genre]").map(h => `${h.dataset.genre}:${h.getAttribute("aria-expanded")}`);
  assert.deepEqual(heads(), ["rock:false", "No genre listed:true"]);
  await p.click('#tree [data-genre="rock"]');
  assert.deepEqual(heads(), ["rock:true", "No genre listed:true"]);
  assert.equal(p.w.localStorage.getItem("closedGenres"), "[]");
  await p.click('#tree [data-genre="rock"]');
  assert.equal(p.w.localStorage.getItem("closedGenres"), '["rock"]');
  p.$("#by-genre").checked = false;
  await p.fire("#by-genre", "change");
  assert.equal(p.w.localStorage.getItem("byGenre"), "0");
  p.$("#by-genre").checked = true;
  await p.fire("#by-genre", "change");
  assert.equal(p.w.localStorage.getItem("byGenre"), "1");
});

test("blocked storage is tolerated", async t => {
  const p = await start(t, { brokenStorage: true });
  p.$("#by-genre").checked = true;
  await p.fire("#by-genre", "change");
  await p.click('#tree [data-genre="rock"]');
  await p.click("#collapse");
  assert.ok(p.$(".layout").classList.contains("collapsed"));
});

test("the sidebar hides on wide screens and closes on narrow ones", async t => {
  const wide = await start(t, { storage: { sidebarHidden: "1" } });
  assert.ok(wide.$(".layout").classList.contains("collapsed"));
  await wide.click("main .menu-btn");
  assert.ok(!wide.$(".layout").classList.contains("collapsed"));
  await wide.click("#view h1");
  await wide.click("#collapse");
  assert.equal(wide.w.localStorage.getItem("sidebarHidden"), "1");

  const narrow = await start(t, { narrow: true });
  narrow.$("#side").classList.add("open");
  await narrow.click("#collapse");
  await narrow.click("main .menu-btn");
  assert.ok(!narrow.$("#side").classList.contains("open"));
  assert.ok(!narrow.$(".layout").classList.contains("collapsed"));
  narrow.$("#side").classList.add("open");
  await narrow.click(".home-btn");
  assert.ok(!narrow.$("#side").classList.contains("open"));
});

test("the graph refreshes and reports a failure", async t => {
  const p = await start(t);
  p.state.graph = { ...graph(), seeds: [] };
  await p.intervals[0]();
  assert.match(p.text("#tree"), /No artists yet/);
  p.routes["/api/graph"] = fail(500);
  await p.intervals[0]();
  assert.match(p.text("#tree"), /Could not refresh/);
});

test("stars add and remove favorites", async t => {
  const p = await start(t, { hash: "#/groups" });
  const star = () => p.$(`#tree [data-star="${SOLO}"]`);
  await p.click(star());
  assert.deepEqual(p.sent("/api/groups/member").at(-1).body, { id: 1, mbid: SOLO, member: true });
  assert.equal(p.sent("/api/groups/member").at(-1).headers["X-CSRF-Token"], "token");
  assert.equal(star().getAttribute("aria-pressed"), "true");
  await p.click(star());
  assert.equal(star().getAttribute("aria-pressed"), "false");
  await p.go("#/");
  p.routes["/api/groups/member"] = fail(500, { error: "No." });
  await p.click(star());
  assert.equal(star().title, "No.");
});

test("an empty account is invited to add artists", async t => {
  const p = await start(t, { graph: { seeds: [], artists: {}, groups: [] } });
  assert.match(p.text("#view"), /Follow your first artist/);
  await p.go("#/groups");
  assert.match(p.text("#view"), /No groups yet/);
  assert.match(p.text("#view"), /Follow an artist to see genres/);
});

test("search finds artists and follows them", async t => {
  const found = [{ mbid: "new", name: "New <One>", genres: ["pop"], kind: "group", detail: "", followed: false },
    { mbid: GROUP, name: "Band", kind: "group", followed: true }];
  const p = await start(t, { hash: "#/add", routes: { "/api/search": () => found } });
  await p.type("#q", "a");
  await p.fire(".add", "submit");
  assert.equal(p.sent("/api/search").length, 0);
  await p.type("#q", "new one");
  await p.fire(".add", "submit");
  assert.equal(p.sent("/api/search")[0].url, "/api/search?q=new%20one");
  assert.match(p.text("#results"), /New <One>pop · group/);
  const [follow, unfollow] = p.$$("#results button");
  await p.click(follow);
  assert.equal(follow.textContent, "Unfollow");
  assert.deepEqual(p.sent("/api/follow")[0].body, { mbid: "new" });
  await p.click(unfollow);
  assert.equal(unfollow.textContent, "Follow");
  p.routes["/api/follow"] = fail(409, { error: "Too many." });
  await p.click(unfollow);
  assert.match(p.text("#results"), /Too many/);
});

test("search explains empty, slow and failed results", async t => {
  let answer;
  const p = await start(t, { hash: "#/add", routes: { "/api/search": () => new Promise(done => { answer = done; }) } });
  await p.type("#q", "slow");
  await p.fire(".add", "submit");
  await p.tick();
  assert.match(p.text("#results"), /Still trying/);
  answer([]);
  await p.settle();
  assert.match(p.text("#results"), /No artists found/);
  p.routes["/api/search"] = fail(502, { error: "Busy." });
  await p.fire(".add", "submit");
  assert.match(p.text("#results"), /Busy/);
  p.routes["/api/search"] = () => [];
  await p.click("#results button");
  assert.match(p.text("#results"), /No artists found/);
});

test("the home page shows totals, status and the feed", async t => {
  const sources = [
    { source: "youtube", last_status: "ok", last_finished: future(-1), last_new: 1, errors_24h: 0, total: 5 },
    { source: "custom", last_status: "error", last_error: "quota", last_finished: null, errors_24h: 2 },
    { source: "jambase", last_status: "partial" },
  ];
  const p = await start(t, { routes: { "/api/status": () => ({ sources }), "/api/events": () => [event("1")] } });
  assert.match(p.text("#status"), /YouTube.*custom: quota.*JamBase: partial/);
  assert.match(p.text("#feed"), /Show 1/);
  await p.click('.tiles .tile[data-k="video"]');
  assert.equal(p.sent("/api/events").at(-1).body.type, "video");
  await p.click('.tiles .tile[data-k="announcement"]');
  await p.click('#feed .chip[data-k="upcoming"]');
  assert.equal(p.sent("/api/events").at(-1).body.upcoming, true);
  await p.type("#feed input[type=search]", "first");
  await p.type("#feed input[type=search]", "tour");
  await p.tick();
  assert.equal(p.sent("/api/events").at(-1).body.q, "tour");
});

test("status can be retried after a failure", async t => {
  const p = await start(t, { routes: { "/api/status": fail(500) } });
  assert.match(p.text("#status"), /error 500/);
  p.routes["/api/status"] = () => ({ sources: [] });
  await p.click("#status button");
  assert.ok(p.$("#status table"));
});

test("answers that arrive after leaving the page are ignored", async t => {
  const waiting = [];
  const later = () => new Promise(done => waiting.push(done));
  const p = await start(t, { routes: { "/api/status": later, "/api/upcoming": later } });
  await p.go("#/tours");
  await p.go("#/groups");
  waiting.splice(0).forEach(done => done({ sources: [], concerts: [] }));
  await p.settle();
  await p.go("#/");
  await p.go("#/releases");
  await p.go("#/groups");
  waiting.splice(0).forEach(done => done(new Reply(500)));
  await p.settle();
  assert.match(p.text("#view h1"), /Groups/);
  assert.equal(p.$("#view [role=alert].empty"), null);
});

test("a long feed loads more and recovers from errors", async t => {
  const page = Array.from({ length: 50 }, (_, i) => event(String(i)));
  const p = await start(t, { routes: { "/api/events": () => page } });
  assert.equal(p.$$("#feed .ev").length, 50);
  p.routes["/api/events"] = fail(500);
  await p.click("#feed .more button");
  assert.equal(p.$$("#feed .ev").length, 50);
  p.routes["/api/events"] = () => [event("last")];
  await p.click("#feed [role=alert] button");
  assert.equal(p.$$("#feed .ev").length, 51);
  assert.equal(p.sent("/api/events").at(-1).body.offset, 50);
  p.routes["/api/events"] = fail(500);
  await p.click('#feed .chip[data-k=""]');
  assert.equal(p.$$("#feed .ev").length, 0);
  p.routes["/api/events"] = () => [];
  await p.click("#feed [role=alert] button");
  assert.match(p.text("#feed .list"), /Nothing here yet/);
  await p.click('#feed .chip[data-k="upcoming"]');
  assert.match(p.text("#feed .list"), /No upcoming official releases/);
});

test("an artist page shows relatives and can include them", async t => {
  const p = await start(t, { hash: `#/a/${GROUP}` });
  assert.match(p.text("#view h1"), /Band/);
  assert.match(p.text("#view"), /The Band.*last activity/);
  assert.match(p.text("#view"), /Sub-units ?Duo ?Members ?Ann ?Zed/);
  assert.deepEqual(p.sent("/api/events").at(-1).body.ids.sort(), [GROUP, MEMBER, UNIT, FORMER].sort());
  await p.click('#tiles .tile[data-k="release"]');
  assert.equal(p.sent("/api/events").at(-1).body.type, "release");
  p.$("#inc").checked = false;
  await p.fire("#inc", "change");
  assert.deepEqual(p.sent("/api/events").at(-1).body.ids, [GROUP]);
  await p.go(`#/a/${FORMER}`);
  assert.match(p.text("#view"), /Former member of Band/);
  assert.equal(p.$("#inc"), null);
  assert.equal(p.$("#genres form"), null);
  await p.go(`#/a/${UNIT}`);
  assert.match(p.text("#view"), /sub-unit of Band/);
  await p.go("#/a/99999999-9999-9999-9999-999999999999");
  assert.match(p.text("#view"), /Everything|Unknown/);
  p.run("renderArtist('missing')");
  assert.match(p.text("#view"), /Unknown artist/);
});

test("unfollowing from the artist page leaves it when the artist is gone", async t => {
  const p = await start(t, { hash: `#/a/${SOLO}` });
  await p.click("#follow button");
  assert.match(p.text("#view h1"), /Cara/);
  const without = graph();
  delete without.artists[SOLO];
  without.seeds = [GROUP];
  p.state.graph = without;
  await p.click("#follow button");
  assert.equal(p.w.location.hash, "#/");
});

test("genres can be saved and reset", async t => {
  const p = await start(t, { hash: `#/a/${GROUP}` });
  assert.match(p.text("#genres"), /Genre: rock, pop \(your choice\)/);
  p.$$("#genres input")[0].value = "folk";
  await p.fire("#genres form", "submit");
  assert.deepEqual(p.sent("/api/genres")[0].body, { mbid: GROUP, genres: ["folk", "pop"] });
  await p.click("#genres [data-reset]");
  assert.equal(p.sent("/api/genres")[1].body.genres, null);
  p.routes["/api/genres"] = fail(400, { error: "Too long." });
  await p.fire("#genres form", "submit");
  assert.equal(p.text("#genres .err"), "Too long.");
  await p.go(`#/a/${SOLO}`);
  assert.match(p.text("#genres"), /none listed.*Default: none/);
  assert.equal(p.$("#genres [data-reset]"), null);
});

const concerts = () => [
  event("far", { best: 1, km: 900, event_time: "2030-02-01T20:00:00+00:00",
    payload: { tour: "World", city: "Paris", country: "FR", venue: "Arena" } }),
  event("near", { best: 0, km: 3, event_time: "2030-03-01T00:00:00+00:00",
    payload: { tour: "World", city: "Provo", country: "US" } }),
  event("lost", { artist_id: "unknown", best: 2, km: null, event_time: "2030-03-02T20:00:00+00:00" }),
];

test("concerts can be filtered and sorted", async t => {
  const p = await start(t, { hash: "#/concerts", routes: {
    "/api/upcoming": () => ({ concerts: concerts() }),
    "/api/me": () => ({ email: "e", csrf: "token", home: true, units: "mi", order: "best" }),
  } });
  assert.equal(p.$("#order").value, "best");
  assert.match(p.text("#count"), /3 shows · 1 without a venue location/);
  assert.match(p.text("#shows .ev"), /Show near/);
  assert.match(p.text("#place"), /weighs distance/);
  assert.equal(p.$("#forget").hidden, false);
  await p.type("#order", "date");
  await p.fire("#order", "change");
  assert.equal(p.$$("#shows .month").length, 2);
  await p.type("#where", "paris");
  assert.match(p.text("#count"), /^1 show$/);
  await p.type("#where", "");
  await p.type("#country", "US");
  assert.match(p.text("#count"), /^1 show$/);
  await p.type("#country", "");
  await p.type("#who-plays", GROUP);
  assert.match(p.text("#count"), /^2 shows$/);
  await p.type("#where", "zzz");
  assert.match(p.text("#shows"), /No shows match/);
});

test("the home location is shared, refused and forgotten", async t => {
  const p = await start(t, { hash: "#/concerts", routes: { "/api/upcoming": () => ({ concerts: concerts() }) } });
  const geo = value => Object.defineProperty(p.w.navigator, "geolocation", { value, configurable: true });
  assert.match(p.text("#place"), /Share your location/);
  geo(undefined);
  await p.click("#locate");
  assert.match(p.text("#place"), /cannot share/);
  geo({ getCurrentPosition: (ok, no) => no({ message: "denied" }) });
  await p.click("#locate");
  assert.match(p.text("#place"), /Location not shared: denied/);
  geo({ getCurrentPosition: ok => ok({ coords: { latitude: 40, longitude: -111 } }) });
  await p.click("#locate");
  assert.deepEqual(p.sent("/api/home")[0].body, { lat: 40, lon: -111 });
  assert.equal(p.$("#order").value, "best");
  await p.click("#forget");
  assert.deepEqual(p.sent("/api/home")[1].body, { clear: true });
  assert.equal(p.$("#order").value, "date");
  p.routes["/api/home"] = fail(500);
  await p.click("#locate");
  assert.match(p.text("#place"), /Could not save your location/);
  await p.click("#forget");
  assert.match(p.text("#place"), /Could not save your location/);
});

test("a failed account lookup is shown beside the concerts", async t => {
  const p = await start(t, { routes: { "/api/upcoming": () => ({ concerts: concerts() }) } });
  p.run("me = Promise.reject(new Error('Account unavailable.')); me.catch(() => {})");
  await p.go("#/concerts");
  assert.equal(p.text("#place"), "Account unavailable.");
});

test("tours group shows by artist and tour", async t => {
  const p = await start(t, { hash: "#/tours", routes: { "/api/upcoming": () => ({ concerts: concerts() }) } });
  const summaries = p.$$(".tour summary").map(s => s.textContent.replace(/\s+/g, " ").trim());
  assert.equal(summaries.length, 2);
  assert.match(summaries[0], /Band: World 2 shows · .* to .* · France, United States/);
  assert.match(summaries[1], /^1 show ·/);
});

test("upcoming pages say when there is nothing and can be retried", async t => {
  const p = await start(t, { hash: "#/tours" });
  assert.match(p.text("#ahead"), /No upcoming concerts/);
  await p.go("#/concerts");
  assert.match(p.text("#ahead"), /No upcoming concerts/);
  await p.go("#/releases");
  assert.match(p.text("#ahead"), /No dated releases.*No recent teasers/);
  p.routes["/api/upcoming"] = fail(500);
  await p.go("#/tours");
  assert.match(p.text("#ahead"), /error 500/);
  p.routes["/api/upcoming"] = () => ({ releases: [event("album", { type: "release", published_at: future(3) })],
    teasers: [event("teaser", { source: "youtube", type: "announcement", published_at: future(-3) })] });
  await p.go("#/releases");
  assert.match(p.text("#ahead"), /Show album.*Show teaser/);
  p.routes["/api/upcoming"] = fail(500);
  await p.go("#/tours");
  p.routes["/api/upcoming"] = () => ({ concerts: [] });
  await p.click("#ahead button");
  assert.match(p.text("#ahead"), /No upcoming concerts/);
});

test("groups are created, filled, emptied and deleted", async t => {
  const p = await start(t, { hash: "#/groups" });
  await p.type("#group-name", "Trip");
  await p.fire(".new-group", "submit");
  assert.deepEqual(p.sent("/api/groups")[0].body, { name: "Trip" });

  const pick = () => p.$(`#view [data-pick="${SOLO}"]`);
  await p.click(pick());
  assert.equal(pick().getAttribute("aria-pressed"), "true");
  assert.equal(p.$('[data-place="2"]').hidden, true);
  assert.equal(p.$('[data-place="3"]').textContent, "Add Cara here");
  await p.click(pick());
  assert.equal(p.$('[data-place="3"]').hidden, true);
  await p.click(pick());
  await p.click('[data-place="3"]');
  assert.deepEqual(p.sent("/api/groups/member").at(-1).body, { id: 3, mbid: SOLO, member: true });

  await p.click('[data-remove][data-group="2"]');
  assert.deepEqual(p.sent("/api/groups/member").at(-1).body, { id: 2, mbid: SOLO, member: false });

  await p.click('[data-delete="3"]');
  assert.equal(p.text('[data-delete="3"]'), "Click again to delete");
  assert.equal(p.sent("/api/groups/delete").length, 0);
  await p.click('[data-delete="3"]');
  assert.deepEqual(p.sent("/api/groups/delete")[0].body, { id: 3 });

  p.routes["/api/groups"] = fail(409, { error: "Name taken." });
  await p.fire(".new-group", "submit");
  assert.equal(p.text("#group-note"), "Name taken.");
});

test("genre sections open and close", async t => {
  const p = await start(t, { hash: "#/groups" });
  const section = p.$('[data-section="rock"]');
  section.open = false;
  section.ontoggle();
  assert.equal(p.w.localStorage.getItem("closedGenres"), '["rock"]');
  section.ontoggle();
  section.open = true;
  section.ontoggle();
  assert.equal(p.w.localStorage.getItem("closedGenres"), "[]");
});

test("artists can be dragged onto a group", async t => {
  const p = await start(t, { hash: "#/groups" });
  const data = new Map();
  const transfer = { setData: (k, v) => data.set(k, v), getData: k => data.get(k), get types() { return [...data.keys()]; } };
  const drag = async (type, target) => {
    const e = new p.w.Event(type, { bubbles: true, cancelable: true });
    Object.defineProperty(e, "dataTransfer", { value: transfer });
    (typeof target === "string" ? p.$(target) : target).dispatchEvent(e);
    await p.settle();
    return e.defaultPrevented;
  };
  const sent = () => p.sent("/api/groups/member").length;

  assert.equal(await drag("dragover", '[data-zone="3"]'), false);
  await drag("dragstart", "#view h1");
  await drag("dragstart", `#view [data-pick="${SOLO}"]`);
  assert.equal(transfer.effectAllowed, "copy");
  assert.equal(await drag("dragover", '[data-zone="3"] h3'), true);
  assert.ok(p.$('[data-zone="3"]').classList.contains("over"));
  await drag("dragover", '[data-zone="2"]');
  assert.ok(!p.$('[data-zone="3"]').classList.contains("over"));
  assert.equal(await drag("dragover", "#view h1"), false);
  await drag("dragover", '[data-zone="3"]');
  await drag("dragend", '[data-zone="3"]');
  assert.equal(p.$$(".drop.over").length, 0);
  assert.equal(await drag("drop", "#view h1"), false);
  await drag("drop", '[data-zone="2"]');
  assert.equal(p.text("#group-note"), "Cara is already in Road.");
  assert.equal(sent(), 0);
  await drag("drop", '[data-zone="3"]');
  assert.equal(sent(), 1);
  p.run(`addToGroup(99, "${SOLO}"); addToGroup(3, "stranger")`);
  assert.equal(sent(), 1);
});

test("group and genre feeds cover their artists", async t => {
  const p = await start(t, { hash: "#/g/1" });
  assert.equal(p.text("#view h1"), "Favorites");
  assert.equal(p.sent("/api/events").at(-1).body.upcoming, true);
  assert.equal(p.sent("/api/events").at(-1).body.ids.length, 4);
  assert.ok(p.$('.home-btn[href="#/groups"]').classList.contains("active"));
  await p.click('#feed .chip[data-k=""]');
  assert.equal(p.sent("/api/events").at(-1).body.type, "");
  await p.go("#/g/3");
  assert.match(p.text("#feed"), /No artists here yet/);
  await p.go("#/genre/rock");
  assert.equal(p.text("#view h1"), "rock");
  for (const hash of ["#/g/99", "#/genre/none-such"]) {
    await p.go("#/");
    await p.go(hash);
    assert.equal(p.text("#view h1"), "Groups");
  }
});

test("opening a nested artist expands its ancestors", async t => {
  const p = await start(t, { hash: `#/a/${UNIT}` });
  assert.ok(p.$(`#tree .kids [data-id="${UNIT}"]`).classList.contains("active"));
});
