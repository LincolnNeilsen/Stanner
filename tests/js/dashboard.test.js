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
  assert.match(p.text("#view h1"), /Your shelf/);
  assert.equal(p.text("#who"), "me@example.com");
  assert.equal(p.text("#avatar"), "MK");
  assert.equal(p.$("#csrf").value, "token");
});

test("the top bar marks the current page", async t => {
  const p = await start(t);
  const on = () => p.$$("#nav a.on").map(a => a.textContent);
  assert.deepEqual(p.$$("#nav a").map(a => a.textContent), ["Shelf", "Concerts", "Tours", "Releases", "Groups"]);
  assert.deepEqual(on(), ["Shelf"]);
  for (const [hash, name] of [["#/concerts/all", "Concerts"], ["#/tours", "Tours"], ["#/releases", "Releases"],
    ["#/g/1", "Groups"], ["#/groups/2", "Groups"]]) {
    await p.go(hash);
    assert.deepEqual(on(), [name], hash);
  }
  await p.go("#/add");
  assert.deepEqual(on(), []);
  p.$("#menu").open = true;
  await p.click("#menu a");
  await p.go("#/");
  assert.equal(p.$("#menu").open, false);
});

test("a failed account lookup does not break the page", async t => {
  const p = await start(t, { routes: { "/api/me": fail(500) } });
  assert.match(p.text("#view"), /error 500/);
  await p.click("#view button");
});

test("blocked storage is tolerated", async t => {
  const p = await start(t, { brokenStorage: true });
  await p.click('[data-sort="az"]');
  assert.ok(p.$('[data-sort="az"]').classList.contains("on"));
  await p.go("#/releases");
  await p.click('[data-ch="2"]');
  assert.match(p.text("#chlabel"), /CH 02/);
});

test("the graph refreshes and reports a failure", async t => {
  const p = await start(t);
  p.state.graph = { ...graph(), seeds: [] };
  await p.intervals[0]();
  assert.equal(p.text("#note"), "");
  p.routes["/api/graph"] = fail(500);
  await p.intervals[0]();
  assert.match(p.text("#note"), /Could not refresh/);
});

test("stars add and remove favorites", async t => {
  const p = await start(t, { hash: `#/a/${SOLO}` });
  const star = () => p.$(`#view [data-star="${SOLO}"]`);
  await p.click(star());
  assert.deepEqual(p.sent("/api/groups/member").at(-1).body, { id: 1, mbid: SOLO, member: true });
  assert.equal(p.sent("/api/groups/member").at(-1).headers["X-CSRF-Token"], "token");
  assert.equal(star().getAttribute("aria-pressed"), "true");
  await p.click(star());
  assert.equal(star().getAttribute("aria-pressed"), "false");
  p.routes["/api/groups/member"] = fail(500, { error: "No." });
  await p.click(star());
  assert.equal(star().title, "No.");
});

test("an empty account is invited to add artists", async t => {
  const p = await start(t, { graph: { seeds: [], artists: {}, groups: [] } });
  assert.match(p.text("#view"), /Follow your first artist/);
  await p.go("#/groups");
  assert.ok(p.$("#newframe"));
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

test("the activity page shows totals and the feed, without pipeline status", async t => {
  const p = await start(t, { hash: "#/feed", routes: { "/api/events": () => [event("1")] } });
  assert.equal(p.$("#status"), null);
  assert.equal(p.sent("/api/status").length, 0);
  assert.doesNotMatch(p.text("#view"), /Pipeline status/);
  assert.equal(p.$("#admin").hidden, true);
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

test("only an admin gets a link to the admin page", async t => {
  const me = () => ({ email: "me@example.com", csrf: "token", home: false, units: "km", order: "date", admin: true });
  const p = await start(t, { routes: { "/api/me": me } });
  assert.equal(p.$("#admin").hidden, false);
  assert.equal(p.$("#admin").getAttribute("href"), "/admin");
});

test("answers that arrive after leaving the page are ignored", async t => {
  const waiting = [];
  const later = () => new Promise(done => waiting.push(done));
  const p = await start(t, { routes: { "/api/upcoming": later } });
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
  const p = await start(t, { hash: "#/feed", routes: { "/api/events": () => page } });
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
  assert.match(p.text("#view"), /Your shelf|Unknown/);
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
  const p = await start(t, { hash: "#/concerts/all", routes: {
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
  const p = await start(t, { hash: "#/concerts/all", routes: { "/api/upcoming": () => ({ concerts: concerts() }) } });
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
  await p.go("#/concerts/all");
  assert.equal(p.text("#place"), "Account unavailable.");
});

const away = (id, extra = {}, payload = {}) => event(id, { best: 0, km: 50, event_time: future(30),
  payload: { city: "Provo", venue: "Hall", country: "US", lat: 40.2, lon: -111.6, tour: "World", price_min: 30,
    currency: "USD", ...payload }, ...extra });
const tourData = () => ({ releases: [], teasers: [],
  concerts: [away("next"), away("later", { km: 5, event_time: future(60) }, { city: "Tokyo", lat: 35.7, lon: 139.7 }),
    away("solo", { artist_id: SOLO, km: null }, { lat: null, lon: null, city: "Nowhere" })],
  played: [away("done", { event_time: future(-5) }, { city: "Boise" })] });

function leaflet(w) {
  const drawn = { lines: [], markers: 0, fits: 0, flights: 0 };
  const thing = () => {
    const it = { addTo: () => it, bindPopup: () => it, openPopup: () => it, on: () => it, setView: () => it,
      clearLayers: () => it, remove: () => it, invalidateSize: () => it, getZoom: () => 3,
      flyTo: () => { drawn.flights++; }, fitBounds: () => { drawn.fits++; } };
    return it;
  };
  w.L = { map: thing, tileLayer: thing, layerGroup: thing, latLngBounds: points => points, divIcon: o => o,
    polyline: (points, style) => { drawn.lines.push(style); return thing(); },
    marker: () => { drawn.markers++; return thing(); } };
  return drawn;
}

test("tours list an artist's stops with the next and closest ones", async t => {
  const p = await start(t, { routes: { "/api/upcoming": tourData,
    "/api/me": () => ({ email: "e", csrf: "t", home: true, home_at: [40, -111], units: "mi", order: "date" }) } });
  const drawn = leaflet(p.w);
  await p.go("#/tours");
  await p.tick();
  assert.deepEqual(p.$$("#picks button").map(b => b.textContent.trim()), ["Band", "Cara"]);
  assert.equal(p.text("#tourname"), "Band");
  assert.match(p.text("#toursub"), /World · 3 dates, 2 upcoming/);
  const stops = p.$$("#stops .stop");
  assert.equal(stops.length, 3);
  assert.ok(stops[0].classList.contains("past"));
  assert.match(stops[1].textContent, /Next.*Provo/);
  assert.match(stops[2].textContent, /Closest to you.*Tokyo/);
  assert.match(p.text(".credit"), /Concert data by JamBase/);
  assert.equal(drawn.lines.length, 2);
  assert.ok(drawn.lines[0].dashArray === undefined || drawn.lines[1].dashArray === undefined);
  await p.click(stops[2]);
  assert.ok(p.$("#stops .stop.sel"));
  assert.equal(drawn.flights, 1);
  const fits = drawn.fits;
  await p.click("#fit");
  assert.equal(drawn.fits, fits + 1);
  await p.click(`#picks [data-pick="${SOLO}"]`);
  assert.ok(p.$("#loading").classList.contains("on"));
  await p.tick();
  assert.ok(!p.$("#loading").classList.contains("on"));
  assert.equal(p.text("#tourname"), "Cara");
  await p.click('#modes [data-mode="group"]');
  await p.tick();
  assert.equal(p.text("#tourname"), "Favorites");
  assert.match(p.w.localStorage.getItem("stanner.tours"), /group/);
});

test("tours open again after the map library takes over the leaflet name", async t => {
  const p = await start(t, { routes: { "/api/upcoming": tourData } });
  const drawn = leaflet(p.w);
  p.run("window.leaflet = {}");
  for (const hash of ["#/tours", "#/", "#/tours"]) {
    await p.go(hash);
    await p.tick();
  }
  assert.equal(p.$$("#stops .stop").length, 3);
  assert.doesNotMatch(p.text("#view"), /not a function/);
  assert.equal(drawn.lines.length, 4);
});

test("tours still list stops when the map cannot load", async t => {
  const p = await start(t, { hash: "#/tours", routes: { "/api/upcoming": tourData } });
  const script = p.$('script[src*="leaflet"]');
  assert.ok(script.integrity.startsWith("sha"));
  script.onerror();
  await p.settle();
  assert.match(p.text("#map"), /map could not load/i);
  assert.equal(p.$$("#stops .stop").length, 3);
  await p.click("#stops .stop");
});

test("upcoming pages say when there is nothing and can be retried", async t => {
  const p = await start(t, { hash: "#/tours" });
  assert.match(p.text("#ahead"), /No upcoming concerts/);
  await p.go("#/concerts/all");
  assert.match(p.text("#ahead"), /No upcoming concerts/);
  p.routes["/api/upcoming"] = fail(500);
  await p.go("#/releases");
  assert.match(p.text("#ahead"), /error 500/);
  p.routes["/api/upcoming"] = () => ({ concerts: [], releases: [], teasers: [], played: [] });
  await p.click("#ahead button");
  assert.match(p.text("#story"), /Nothing on this channel/);
});

const releases = () => ({ concerts: [], played: [], releases: [
  event("soon", { type: "release", source: "musicbrainz", title: "Soon", event_time: future(3), published_at: future(-9) }),
  event("later", { type: "release", source: "musicbrainz", artist_id: MEMBER, title: "Later",
    event_time: "2031-05-01T00:00:00+00:00", published_at: future(-8) })],
  teasers: [event("teaser", { source: "youtube", type: "announcement", title: "Teaser", artist_id: SOLO,
    event_time: null, published_at: future(-1) })] });

test("phones lay out the album and TV instead of shrinking them", async t => {
  for (const narrow of [false, true]) {
    const p = await start(t, { narrow, hash: "#/concerts" });
    for (const hash of ["#/concerts", "#/releases"]) {
      await p.go(hash);
      assert.deepEqual([p.$(".stage").classList.contains("flow"), p.$(".stage").style.width === ""], [narrow, narrow], hash);
    }
  }
});

test("releases play as TV channels", async t => {
  const p = await start(t, { hash: "#/releases", routes: { "/api/upcoming": releases } });
  assert.match(p.text("#chlabel"), /CH 01/);
  assert.match(p.text("#chname"), /Just announced/);
  assert.match(p.text("#story"), /Teaser/);
  assert.match(p.text("#counter"), /Story 1 of 3/);
  await p.click('#rundown [data-story="1"]');
  assert.match(p.text("#counter"), /Story 2 of 3/);
  await p.tick();
  assert.match(p.text("#counter"), /Story 3 of 3/);
  await p.key("ArrowUp");
  assert.match(p.text("#chname"), /Your groups/);
  await p.key("ArrowDown");
  await p.key("0");
  assert.match(p.text("#story"), /Guide.*Just announced/);
  await p.click("#chup");
  await p.click("#chdown");
  await p.click('[data-ch="5"]');
  assert.match(p.text("#chname"), /Members & solo/);
  assert.match(p.text("#story"), /Later/);
  assert.equal(p.w.localStorage.getItem("stanner.tv.ch"), "5");
  await p.click("#guide");
  await p.click('#story [data-ch="6"]');
  assert.match(p.text("#story"), /Later/);
  assert.match(p.text(".credit"), /MusicBrainz.*YouTube.*YouTube Terms/);
  await p.go("#/groups");
  await p.key("3");
  await p.tick();
});

test("the TV counts releases already out this month and skips repeated teasers", async t => {
  const now = new Date();
  const on = (months, day) => new Date(Date.UTC(now.getFullYear(), now.getMonth() + months, day, 12)).toISOString();
  const out = (id, when) => event(id, { type: "release", source: "musicbrainz", title: id, event_time: when, published_at: when });
  const teaser = (id, video) => event(video, { source: "youtube", type: "announcement", title: id, event_time: null, published_at: future(-1) });
  const p = await start(t, { hash: "#/releases", routes: { "/api/upcoming": () => ({ concerts: [], played: [], releases: [],
    recent: [out("Fresh", on(0, 1)), out("LastMonth", on(-1, 15))],
    teasers: [teaser("Twice", "v1"), teaser("Twice", "v2"), teaser("Once", "v3")] }) } });
  assert.match(p.text("#counter"), /Story 1 of 2/);
  await p.key("3");
  assert.match(p.text("#chname"), /Out this month/);
  assert.deepEqual(p.$$("#rundown em").map(e => e.textContent), ["Band: Fresh"]);
});

test("a TV story without cover art shows the artist's photo, credited", async t => {
  const g = graph();
  g.artists[GROUP].picture = "https://yt3.ggpht.com/band";
  g.artists[SOLO].photo = { url: "https://upload.wikimedia.org/cara.jpg", page: "https://commons.wikimedia.org/cara",
    author: "Pat", license: "CC BY 4.0", license_url: null };
  const stop = (id, days, artist) => away(id, { event_time: future(days), artist_id: artist }, { tour: "Tour" });
  const release = event("rel", { type: "release", source: "musicbrainz", title: "Album", event_time: future(3), published_at: future(-1) });
  const p = await start(t, { graph: g, hash: "#/releases", routes: { "/api/upcoming": () => ({ releases: [release], teasers: [],
    played: [], concerts: [stop("a", 5, GROUP), stop("b", 9, SOLO)] }) } });
  const shown = () => p.$$("#story .pic img").map(i => i.getAttribute("src"));
  assert.deepEqual(shown(), ["https://coverartarchive.org/release-group/rel/front-250"]);
  assert.equal(p.text("#tvcredit"), "");
  await p.key("7");
  assert.deepEqual(shown(), ["https://yt3.ggpht.com/band"]);
  assert.match(p.text("#tvcredit"), /Picture from YouTube/);
  await p.click('#rundown [data-story="1"]');
  assert.deepEqual(shown(), ["https://upload.wikimedia.org/cara.jpg"]);
  assert.match(p.text("#tvcredit"), /Photo: Pat · CC BY 4\.0 · Wikimedia Commons/);
});

test("one TV channel is dedicated to tour stops", async t => {
  const stop = (id, days, extra = {}, tour = "World Tour") => away(id, { event_time: future(days), ...extra },
    { tour, city: "Tokyo", venue: "Dome" });
  const concerts = [stop("late", 30), stop("soon", 5), stop("other", 10, { artist_id: SOLO }, "Solo Tour"),
    stop("loose", 20, { artist_id: MEMBER }, ""), stop("off", 2, { artist_id: UNIT, payload: { status: "cancelled" } })];
  const p = await start(t, { hash: "#/releases", routes: { "/api/upcoming": () => ({ releases: [], teasers: [], played: [], concerts }) } });
  assert.equal(p.$$(".dial button").length, 8);
  await p.key("7");
  assert.match(p.text("#chname"), /Tour stops/);
  assert.match(p.text("#counter"), /Story 1 of 3/);
  assert.match(p.text("#story"), /Tour stop.*Band: World Tour.*Tokyo, Dome/);
  assert.deepEqual(p.$$("#rundown em").map(e => e.textContent), ["Band: World Tour", "Cara: Solo Tour", "Ann: Next show"]);
  await p.click("#guide");
  assert.match(p.text("#story"), /7 · Tour stops.*Now showing: Band: World Tour/);
  assert.match(p.text(".credit"), /0–7 jump/);
  await p.click("#chdown");
  assert.match(p.text("#chname"), /Tour stops/);
  await p.click("#chup");
  assert.match(p.text("#chname"), /Guide/);
});

const shows = () => ({ releases: [], teasers: [], played: [], concerts: [
  away("a", { km: 40, best: 1 }), away("b", { km: 900, best: 2, artist_id: SOLO }, { venue: "Big Stadium" }),
  away("c", { km: 5, best: 0, artist_id: MEMBER, event_time: "2031-01-05T20:00:00+00:00" })] });

test("concerts are a scrapbook with an index and turning pages", async t => {
  const p = await start(t, { hash: "#/concerts", routes: { "/api/upcoming": shows } });
  assert.deepEqual(p.$$("#contents button b").map(b => b.textContent),
    ["Closest to home", "Your groups", "This month", "Worth the drive", "Big nights", "Coming next year"]);
  assert.equal(p.text("#pagelabel"), "Contents · page 1");
  assert.match(p.$(".page .polaroid").textContent, /Ann/);
  assert.equal(p.$(".page .polaroid").getAttribute("href"), `#/concerts/artist/${MEMBER}`);
  assert.ok(p.$(`.polaroid.stack[href="#/concerts/group/1"]`));
  assert.match(p.text("#book"), /Concert data by JamBase/);
  await p.click("#next");
  await p.click("#next");
  await p.tick();
  assert.equal(p.text("#pagelabel"), "Pages 2–3 of 6");
  await p.key("ArrowRight");
  await p.tick();
  await p.tick();
  assert.equal(p.text("#pagelabel"), "Pages 4–5 of 6");
  await p.key("ArrowLeft");
  await p.tick();
  await p.tick();
  await p.click("#ribbon");
  await p.tick();
  await p.tick();
  assert.equal(p.text("#pagelabel"), "Contents · page 1");
  await p.click('#contents [data-goto="5"]');
  await p.tick();
  await p.tick();
  assert.equal(p.text("#pagelabel"), "End of album");
  await p.click("#prev");
  await p.tick();
  await p.tick();
  assert.ok(p.$('a[href="#/concerts/all"]'));
});

test("scrapbook photos show each artist's picture with its credit", async t => {
  const g = graph();
  g.artists[MEMBER].picture = "https://yt3.ggpht.com/ann";
  g.artists[GROUP].picture = "https://yt3.ggpht.com/band";
  g.artists[SOLO].photo = { url: "https://upload.wikimedia.org/cara.jpg", page: "https://commons.wikimedia.org/cara",
    author: "Pat", license: "CC BY 4.0", license_url: null };
  const p = await start(t, { graph: g, hash: "#/concerts", routes: { "/api/upcoming": shows } });
  const src = href => p.$(`.polaroid[href="${href}"] img`)?.getAttribute("src");
  assert.equal(src(`#/concerts/artist/${MEMBER}`), "https://yt3.ggpht.com/ann");
  assert.equal(src(`#/concerts/artist/${SOLO}`), "https://upload.wikimedia.org/cara.jpg");
  assert.equal(src("#/concerts/group/1"), "https://yt3.ggpht.com/band");
  assert.match(p.text("#photocredit"), /Pictures from YouTube/);
  assert.match(p.text("#photocredit"), /Cara: Photo: Pat · CC BY 4\.0 · Wikimedia Commons/);
  const bare = await start(t, { hash: "#/concerts", routes: { "/api/upcoming": shows } });
  assert.equal(bare.$$(".polaroid img").length, 0);
  assert.equal(bare.text("#photocredit"), "");
});

test("a scrapbook page shows only the best show of each artist", async t => {
  const same = (id, km, price) => away(id, { km, best: km }, { price_min: price, venue: "Sphere" });
  const p = await start(t, { hash: "#/concerts", routes: { "/api/upcoming": () => ({ releases: [], teasers: [], played: [],
    concerts: [same("x1", 50, 300), same("x2", 50, 200), same("x3", 60, 100), away("y", { km: 70, artist_id: SOLO })] }) } });
  const page = p.$(".page");
  assert.deepEqual([...page.querySelectorAll(".polaroid")].map(a => a.getAttribute("href")),
    [`#/concerts/artist/${GROUP}`, `#/concerts/artist/${SOLO}`]);
  assert.match(page.querySelector(".polaroid").textContent, /\$?200/);
});

test("the scrapbook's this-month page lists the soonest show first", async t => {
  const now = new Date();
  const on = day => new Date(Date.UTC(now.getFullYear(), now.getMonth(), day, 20)).toISOString();
  const p = await start(t, { hash: "#/concerts", routes: { "/api/upcoming": () => ({ releases: [], teasers: [], played: [],
    concerts: [away("late", { artist_id: GROUP, event_time: on(25) }), away("early", { artist_id: SOLO, event_time: on(5) }),
      away("middle", { artist_id: MEMBER, event_time: on(15) })] }) } });
  const month = p.$$(".page").find(page => page.querySelector(".ptitle b").textContent === "This month");
  assert.deepEqual([...month.querySelectorAll(".polaroid")].map(a => a.getAttribute("href")),
    [SOLO, MEMBER, GROUP].map(id => `#/concerts/artist/${id}`));
});

test("a miles user sees no kilometers on any view", async t => {
  const p = await start(t, { routes: { "/api/upcoming": shows,
    "/api/me": () => ({ email: "e", csrf: "t", home: true, home_at: [40, -111], units: "mi", order: "best" }) } });
  leaflet(p.w);
  for (const hash of ["#/", "#/concerts", "#/concerts/all", "#/tours"]) {
    await p.go(hash);
    await p.tick();
    assert.match(p.text("#view"), /\d mi/, hash);
    assert.doesNotMatch(p.text("#view"), /\d ?km/, hash);
  }
});

test("a concert list can start on one artist or group", async t => {
  const p = await start(t, { hash: `#/concerts/artist/${SOLO}`, routes: { "/api/upcoming": shows } });
  assert.equal(p.text("#view h1"), "Cara: concerts");
  assert.equal(p.$$("#shows .ev").length, 1);
  await p.go("#/concerts/group/1");
  assert.equal(p.text("#view h1"), "Favorites: concerts");
  assert.equal(p.$$("#shows .ev").length, 2);
  await p.go("#/concerts/group/99");
  assert.equal(p.text("#view h1"), "Upcoming concerts");
});

test("the shelf holds a spine for each followed artist", async t => {
  const g = graph();
  g.artists[SOLO].new_release = true;
  const p = await start(t, { graph: g, routes: { "/api/upcoming": shows } });
  const shelves = () => p.$$("#case .shelf").map(s => `${s.querySelector(".label").textContent}:${
    [...s.querySelectorAll("[data-open]")].map(b => b.title).join(",")}`);
  assert.deepEqual(shelves(), ["Favorites · 1 artist:Band", "Road · 1 artist:Cara"]);
  assert.match(p.text("#summary"), /2 artists · 1 new release this week · 1 with shows within 160 km/);
  assert.ok(p.$(`[data-open="${SOLO}"].face`));
  assert.ok(p.$(`[data-open="${GROUP}"] .dot.show`));
  assert.ok(p.$('.feedlink[href="#/g/2"]'));
  await p.click('[data-sort="az"]');
  assert.deepEqual(shelves(), ["B · 1 artist:Band", "C · 1 artist:Cara"]);
  await p.click('[data-sort="activity"]');
  assert.deepEqual(shelves(), ["New releases & nearby shows · 2 artists:Cara,Band"]);
  await p.click('[data-sort="genre"]');
  assert.deepEqual(shelves(), ["rock · 1 artist:Band", "No genre listed · 1 artist:Cara"]);
  assert.equal(p.w.localStorage.getItem("stanner.sort"), "genre");
  p.$("#faceout").checked = false;
  await p.fire("#faceout", "change");
  assert.equal(p.$(".face"), null);
  await p.type("#finish", "walnut", "change");
  assert.ok(p.$("#case").classList.contains("walnut"));
  await p.type("#find", "rock");
  assert.deepEqual(shelves(), ["rock · 1 artist:Band"]);
  await p.type("#find", "zzz");
  assert.match(p.text("#case"), /Nothing on your shelf matches/);
});

test("pulling a spine opens the artist drawer", async t => {
  const video = event("v", { source: "youtube", type: "video", title: "Clip", published_at: future(-2) });
  const p = await start(t, { routes: { "/api/upcoming": shows, "/api/events": () => [video] } });
  await p.click(`[data-open="${GROUP}"]`);
  assert.ok(p.$(`[data-open="${GROUP}"]`).closest(".slot").classList.contains("pulling"));
  assert.equal(p.$("#drawer"), null);
  await p.tick();
  assert.match(p.text("#drawer h2"), /Band/);
  assert.match(p.text("#drawer .eyebrow"), /rock · Favorites/);
  assert.deepEqual(p.$$("#drawer [data-tab]").map(b => b.textContent), ["Feed", "Concerts", "Releases", "Videos", "Members"]);
  assert.match(p.text("#pane"), /Clip/);
  await p.click('#drawer [data-tab="Concerts"]');
  assert.match(p.text("#pane"), /Hall.*Concert data by JamBase/);
  assert.ok(p.$('#pane a[href^="/calendar.ics?"]'));
  await p.click('#drawer [data-tab="Releases"]');
  assert.equal(p.sent("/api/events").at(-1).body.type, "release");
  await p.click('#drawer [data-tab="Videos"]');
  assert.match(p.text("#pane"), /YouTube Terms of Service/);
  assert.ok(p.$('#pane img[src*="i.ytimg.com"]'));
  await p.click('#drawer [data-tab="Members"]');
  assert.match(p.text("#pane"), /Ann.*Duo.*Zed/);
  await p.click(`#drawer [data-star="${GROUP}"]`);
  assert.deepEqual(p.sent("/api/groups/member").at(-1).body, { id: 1, mbid: GROUP, member: false });
  await p.key("Escape");
  assert.equal(p.$("#drawer"), null);
  await p.click(`[data-open="${SOLO}"]`);
  await p.tick();
  await p.click("#scrim");
  assert.equal(p.$("#drawer"), null);
  await p.click(`[data-open="${SOLO}"]`);
  await p.tick();
  p.routes["/api/events"] = fail(500);
  await p.click('#drawer [data-tab="Feed"]');
  assert.match(p.text("#pane"), /error 500/);
  await p.click("#close");
  assert.equal(p.$("#drawer"), null);
});

test("an artist shows what's next, counting members and sub-units", async t => {
  const upcoming = () => ({ teasers: [], played: [], concerts: [
    away("far", { event_time: future(40) }, { city: "Tokyo" }),
    away("off", { event_time: future(2) }, { city: "Nowhere", status: "cancelled" }),
    away("soon", { artist_id: MEMBER, event_time: future(9) })],
    releases: [event("album", { source: "musicbrainz", type: "announcement", title: "New Album", event_time: future(20) })] });
  const video = event("v", { source: "youtube", type: "video", title: "Clip", published_at: future(-2) });
  const p = await start(t, { hash: `#/a/${GROUP}`, routes: { "/api/upcoming": upcoming,
    "/api/events": body => body.type === "video" ? [video] : [] } });
  assert.match(p.text(".whatsnext"), /Next concert.*Ann.*Hall, Provo.*Next release.*New Album.*Latest video.*Clip/);
  assert.doesNotMatch(p.text(".whatsnext"), /Tokyo|Nowhere/);
  assert.match(p.text(".whatsnext"), /Concert data by JamBase/);
  assert.match(p.text(".whatsnext"), /YouTube Terms/);
  assert.ok(p.$('.whatsnext a[href^="/calendar.ics?"]'));
  assert.deepEqual(p.sent("/api/events").find(c => c.body.type === "video").body,
    { ids: [GROUP, MEMBER, UNIT, FORMER], type: "video", limit: 1 });
  await p.go("#/");
  await p.click(`[data-open="${GROUP}"]`);
  await p.tick();
  assert.match(p.text("#drawer .whatsnext"), /Next concert.*Hall, Provo/);
});

test("what's next says when nothing is announced and can be retried", async t => {
  const p = await start(t, { hash: `#/a/${SOLO}`, routes: { "/api/upcoming": fail(500) } });
  assert.match(p.text(".whatsnext"), /error 500/);
  p.routes["/api/upcoming"] = () => ({});
  await p.click(".whatsnext button");
  assert.match(p.text(".whatsnext"), /Next concert ?None announced ?Next release ?None announced ?Latest video ?None yet/);
});

test("YouTube channel pictures show whole, linked and credited", async t => {
  const g = graph();
  Object.assign(g.artists[GROUP], { picture: "https://yt3.ggpht.com/band", new_release: true });
  const p = await start(t, { graph: g });
  const src = selector => p.$(`${selector} img`)?.getAttribute("src");
  assert.equal(src(`[data-open="${GROUP}"].face`), "https://yt3.ggpht.com/band");
  assert.equal(src(`[data-open="${SOLO}"].face`), undefined);
  assert.equal(p.$$("#case img").length, 1);
  assert.match(p.text("#view"), /Pictures from YouTube/);
  await p.click(`[data-open="${GROUP}"]`);
  await p.tick();
  assert.equal(src('#drawer .dhead a[href="https://www.youtube.com/channel/UCx"]'), "https://yt3.ggpht.com/band");
  await p.go(`#/a/${GROUP}`);
  assert.equal(src('#view a[href="https://www.youtube.com/channel/UCx"]'), "https://yt3.ggpht.com/band");
  assert.match(p.text("#view"), /Picture from YouTube/);
  await p.go(`#/a/${SOLO}`);
  assert.equal(p.$("#view img"), null);
});

test("MusicBrainz releases show their cover art, and a missing cover leaves the placeholder", async t => {
  const release = event("rg-1", { source: "musicbrainz", type: "release", published_at: future(-1), event_time: future(-1),
    payload: { kinds: ["Album"] } });
  const cover = "https://coverartarchive.org/release-group/rg-1/front-250";
  const p = await start(t, { routes: { "/api/events": () => [release],
    "/api/upcoming": () => ({ releases: [release] }) } });
  p.w.e = release;
  assert.ok(p.run("eventHtml(e)").includes(cover));
  assert.ok(!p.run("eventHtml({ ...e, type: 'concert' })").includes("coverartarchive"));
  await p.click(`[data-open="${GROUP}"]`);
  await p.tick();
  await p.click('#drawer [data-tab="Releases"]');
  const shown = p.$("#drawer .cover .blank img");
  assert.equal(shown.getAttribute("src"), cover);
  assert.match(p.text("#pane .credit"), /Cover Art Archive/);
  shown.dispatchEvent(new p.w.Event("error"));
  assert.equal(p.$("#drawer .cover img"), null);
  assert.match(p.text("#drawer .cover .blank"), /cover art/);
  await p.go("#/releases");
  assert.equal(p.$("#story .pic img").getAttribute("src"), cover);
  assert.match(p.text("#view .credit"), /Cover Art Archive/);
});

test("a member without a photo shows the artist's, with credit", async t => {
  const g = graph();
  const photo = name => ({ url: `https://upload.wikimedia.org/${name}.jpg`, page: `https://commons.wikimedia.org/${name}`,
    author: `${name} author`, license: "CC BY 4.0", license_url: "https://creativecommons.org/licenses/by/4.0" });
  Object.assign(g.artists[GROUP], { picture: "https://yt3.ggpht.com/band" });
  g.artists[MEMBER].photo = photo("ann");
  g.artists[SOLO].photo = photo("cara");
  g.artists[SOLO].new_release = true;
  const p = await start(t, { graph: g });
  assert.equal(p.$(`[data-open="${SOLO}"].face img`).getAttribute("src"), photo("cara").url);
  assert.match(p.text("#photocredit"), /Cara.*cara author.*CC BY 4\.0.*Wikimedia Commons/);
  await p.click(`[data-open="${GROUP}"]`);
  await p.tick();
  await p.click('#drawer [data-tab="Members"]');
  const rows = p.$$("#pane .member");
  const row = name => rows.find(r => r.textContent.includes(name));
  assert.equal(row("Ann").querySelector("img").getAttribute("src"), photo("ann").url);
  assert.ok(row("Ann").querySelector('a[href="https://commons.wikimedia.org/ann"]'));
  assert.match(row("Ann").textContent, /ann author/);
  assert.equal(row("Zed").querySelector("img").getAttribute("src"), "https://yt3.ggpht.com/band");
  assert.match(row("Zed").textContent, /Shown: Band.*Picture from YouTube/);
  await p.go(`#/a/${FORMER}`);
  assert.equal(p.$("#view .portrait img").getAttribute("src"), "https://yt3.ggpht.com/band");
  assert.match(p.text("#view"), /Shown: Band/);
  await p.go(`#/a/${MEMBER}`);
  assert.equal(p.$("#view .portrait img").getAttribute("src"), photo("ann").url);
  assert.match(p.text("#view"), /Photo: ann author/);
});

test("groups hang as frames and a new one can be made", async t => {
  const p = await start(t, { hash: "#/groups", routes: { "/api/upcoming": shows } });
  assert.deepEqual(p.$$("#wall [data-frame] b").map(b => b.textContent), ["★ Favorites", "Road", "Empty"]);
  assert.match(p.text('[data-frame="1"]'), /1 artist · 0 new releases · 2 upcoming shows/);
  await p.click("#newframe");
  await p.click("#cancel");
  await p.click("#newframe");
  await p.type("#group-name", "Trip");
  p.routes["/api/groups"] = () => ({ id: 3 });
  await p.fire(".new-group", "submit");
  assert.deepEqual(p.sent("/api/groups")[0].body, { name: "Trip" });
  assert.equal(p.w.location.hash, "#/groups/3");
  await p.tick();
  assert.equal(p.$("#picker").hidden, false);
  await p.go("#/groups");
  await p.click("#newframe");
  p.routes["/api/groups"] = fail(409, { error: "Name taken." });
  await p.fire(".new-group", "submit");
  assert.equal(p.text("#group-note"), "Name taken.");
});

test("group frames hold each artist's picture, credited", async t => {
  const g = graph();
  g.artists[GROUP].picture = "https://yt3.ggpht.com/band";
  g.artists[SOLO].photo = { url: "https://upload.wikimedia.org/cara.jpg", page: "https://commons.wikimedia.org/cara",
    author: "Pat", license: "CC BY 4.0", license_url: null };
  g.groups[0].members = [GROUP, SOLO];
  const p = await start(t, { graph: g, hash: "#/groups", routes: { "/api/upcoming": shows } });
  assert.deepEqual(p.$$('[data-frame="1"] .photo img').map(i => i.getAttribute("src")),
    ["https://yt3.ggpht.com/band", "https://upload.wikimedia.org/cara.jpg"]);
  assert.equal(p.$$('[data-frame="3"] img').length, 0);
  assert.match(p.text("#photocredit"), /Pictures from YouTube/);
  assert.match(p.text("#photocredit"), /Cara: Photo: Pat · CC BY 4\.0 · Wikimedia Commons/);
  await p.go("#/groups/1");
  await p.tick();
  assert.equal(p.$$("#modal .big-art a.photo img").length, 2);
});

test("an opened frame shows its feed and manages its artists", async t => {
  const p = await start(t, { hash: "#/groups", routes: { "/api/upcoming": shows,
    "/api/events": () => [event("1", { type: "release", title: "Album" })] } });
  await p.click('[data-frame="2"]');
  assert.ok(p.$('[data-frame="2"]').classList.contains("lift"));
  await p.tick();
  assert.equal(p.w.location.hash, "#/groups/2");
  await p.tick();
  assert.equal(p.text("#modal h2"), "Road");
  assert.match(p.text("#gfeed"), /Album/);
  await p.click('#modal [data-gtab="video"]');
  assert.equal(p.sent("/api/events").at(-1).body.type, "video");
  await p.click("#addbtn");
  assert.deepEqual(p.$$("#picker [data-add]").map(b => b.dataset.add), [GROUP]);
  await p.type("#pickq", "zzz");
  assert.equal(p.$$("#picker [data-add]").length, 0);
  await p.type("#pickq", "ban");
  await p.click("#picker [data-add]");
  assert.deepEqual(p.sent("/api/groups/member").at(-1).body, { id: 2, mbid: GROUP, member: true });
  await p.click(`#modal [data-remove="${SOLO}"]`);
  assert.deepEqual(p.sent("/api/groups/member").at(-1).body, { id: 2, mbid: SOLO, member: false });
  await p.click("#modal [data-delete]");
  assert.equal(p.text("#modal [data-delete]"), "Click again to delete");
  await p.click("#modal [data-delete]");
  assert.deepEqual(p.sent("/api/groups/delete")[0].body, { id: 2 });
  assert.equal(p.w.location.hash, "#/groups");
  await p.go("#/groups/1");
  await p.tick();
  assert.equal(p.$("#modal [data-delete]"), null);
  p.routes["/api/groups/member"] = fail(500, { error: "No." });
  await p.click("#modal [data-remove]");
  assert.equal(p.text("#group-note"), "No.");
  await p.key("Escape");
  assert.equal(p.w.location.hash, "#/groups");
});

test("group and genre feeds cover their artists", async t => {
  const p = await start(t, { hash: "#/g/1" });
  assert.equal(p.text("#view h1"), "Favorites");
  assert.equal(p.sent("/api/events").at(-1).body.upcoming, true);
  assert.equal(p.sent("/api/events").at(-1).body.ids.length, 4);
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

