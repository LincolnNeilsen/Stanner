import logging
import math
import os
import sys
import time
import uuid
import zoneinfo
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests
from flask import Flask, Response, abort, jsonify, render_template, request, url_for
from flask.signals import got_request_exception

import auth
from auth import admin_required, login_required
from stanner import concerts, db, log as logs
from stanner.sources import musicbrainz

STATIC = Path(__file__).parent / "static"
OFFICIAL = "'musicbrainz', 'youtube', 'setlistfm', 'ticketmaster', 'jambase'"
MAX_FOLLOWS = 50
MAX_GROUPS, MAX_GROUP_NAME = 20, 40
MAX_GENRES, MAX_GENRE_NAME = 2, 30
ZONES = zoneinfo.available_timezones() - {"localtime", "posixrules", "Factory"}
WHEN = "COALESCE(e.event_time, e.published_at)"
FROM_TODAY = f"""(CASE WHEN {WHEN} = date_trunc('day', {WHEN})
    THEN {WHEN} >= (%(now)s::timestamptz AT TIME ZONE %(tz)s)::date::timestamp AT TIME ZONE 'UTC'
    ELSE {WHEN} >= date_trunc('day', %(now)s::timestamptz AT TIME ZONE %(tz)s) AT TIME ZONE %(tz)s END)"""
app = Flask(__name__, static_folder=None)
auth.init_app(app)
_cache: dict = {}
log = logging.getLogger("stanner.web")


def log_crash(sender, exception, **extra):
    log.error("unhandled error on %s %s: %s", request.method, request.path, logs.reason(exception),
              exc_info=exception)


got_request_exception.connect(log_crash, app)


def cached(key, ttl, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.time(), val)
    return val


def plain(rows: list[dict]) -> list[dict]:
    return [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()} for r in rows]


def run(sql: str, **params):
    return plain(db.query(sql, params or None))


def build_graph():
    arts = {
        a["id"]: {**a, "children": [], "parents": [], "counts": {}, "total": 0, "last": None,
                  "new_release": False}
        for a in run("""SELECT a.id, a.name, a.mb_name, a.kind, a.youtube_channel_id, a.genres, p.url AS picture,
                               CASE WHEN w.url IS NOT NULL THEN jsonb_build_object('url', w.url, 'page', w.page,
                                 'author', w.author, 'license', w.license, 'license_url', w.license_url) END AS photo
                        FROM artists a LEFT JOIN channel_pictures p
                          ON p.channel_id = a.youtube_channel_id AND p.fetched_at > now() - interval '30 days'
                        LEFT JOIN commons_photos w ON w.artist_id = a.id""")
    }
    seen = set()
    for l in run("SELECT parent_id, child_id, relation, ended FROM artist_links"):
        p, c = l["parent_id"], l["child_id"]
        if p not in arts or c not in arts or (p, c) in seen:
            continue
        seen.add((p, c))
        arts[p]["children"].append({"id": c, "relation": l["relation"], "ended": l["ended"]})
        arts[c]["parents"].append({"id": p, "relation": l["relation"], "ended": l["ended"]})
    for r in run("""
        SELECT artist_id, type, COUNT(*) AS n,
               MAX(COALESCE(published_at, event_time))
                 FILTER (WHERE COALESCE(published_at, event_time) <= now()) AS last,
               COALESCE(bool_or(type = 'release' AND COALESCE(event_time, published_at)
                                BETWEEN now() - interval '7 days' AND now()), false) AS fresh
        FROM events GROUP BY 1, 2"""):
        a = arts.get(r["artist_id"])
        if not a:
            continue
        a["counts"][r["type"]] = r["n"]
        a["total"] += r["n"]
        a["new_release"] = a["new_release"] or r["fresh"]
        if r["last"] and (not a["last"] or r["last"] > a["last"]):
            a["last"] = r["last"]
    return arts


def my_follows() -> list[dict]:
    return db.query("""SELECT f.mbid, a.name, a.kind, a.genres, f.custom_genres
                       FROM user_follows f JOIN artists a ON a.id = f.mbid
                       WHERE f.user_id = %(u)s ORDER BY f.created_at""", {"u": auth.current_user()["id"]})


def my_graph() -> dict:
    arts = cached("graph", 600, build_graph)
    follows = my_follows()
    mine, queue = {}, [f["mbid"] for f in follows]
    names = {f["mbid"]: f for f in follows}
    while queue:
        aid = queue.pop()
        if aid in mine:
            continue
        mine[aid] = arts.get(aid) or {
            "id": aid, "name": names[aid]["name"], "mb_name": names[aid]["name"], "kind": names[aid]["kind"],
            "youtube_channel_id": None, "picture": None, "photo": None, "genres": None, "children": [], "parents": [], "counts": {}, "total": 0,
            "last": None, "new_release": False}
        queue += [c["id"] for c in mine[aid]["children"]]
    found = {i: {**a, "parents": [p for p in a["parents"] if p["id"] in mine]} for i, a in mine.items()}
    for mbid, follow in names.items():
        default = found[mbid].get("genres") or follow["genres"] or []
        found[mbid].update(genres=follow["custom_genres"] or default, default_genres=default,
                           custom_genres=bool(follow["custom_genres"]))
    return {"seeds": list(names), "artists": found}


def my_groups() -> list[dict]:
    return db.query("""SELECT g.id, g.name, g.favorite,
                              COALESCE(array_agg(m.mbid) FILTER (WHERE m.mbid IS NOT NULL), '{}') AS members
                       FROM user_groups g LEFT JOIN group_members m ON m.group_id = g.id
                       WHERE g.user_id = %(u)s
                       GROUP BY g.id ORDER BY g.favorite DESC, lower(g.name), g.id""", {"u": auth.current_user()["id"]})


def requested_group(q: dict) -> dict:
    wanted = q.get("id")
    group = next((g for g in my_groups() if type(wanted) is int and g["id"] == wanted), None)
    if not group:
        abort(404)
    return group


def viewer_today(tz) -> dict:
    return {"now": db.now(), "tz": tz if isinstance(tz, str) and tz in ZONES else "UTC"}


def json_body() -> dict:
    if not request.is_json:
        abort(415)
    body = request.get_json()
    if not isinstance(body, dict):
        abort(400)
    return body


def requested_mbid() -> str:
    auth.check_csrf()
    try:
        return str(uuid.UUID(str(json_body().get("mbid"))))
    except ValueError:
        abort(400)


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def landing():
    return render_template("landing.html", signed_in=bool(auth.current_user()))


@app.get("/demo")
def demo():
    page, sample = ((STATIC / name).read_text(encoding="utf-8") for name in ("index.html", "demo.html"))
    return page.replace("<header", sample + "<header", 1), {"X-Frame-Options": "SAMEORIGIN"}


@app.get("/app")
@login_required
def dashboard():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    return page.replace('<footer class="site-footer"></footer>', render_template("_footer.html"))


@app.get("/api/me")
@login_required
def me():
    user = auth.current_user()
    at = [user["home_lat"], user["home_lon"]] if user["home_lat"] is not None else None
    return jsonify(email=user["email"], name=user["display_name"], csrf=auth.csrf_token(), home=at is not None,
                   home_at=at,
                   units=user["units"], order=user["concert_order"], admin=user["is_admin"])


@app.get("/api/graph")
@login_required
def graph():
    return jsonify({**my_graph(), "groups": my_groups()})


@app.get("/api/search")
@login_required
def search():
    text = request.args.get("q", "").strip()[:100]
    if len(text) < 2:
        return jsonify([])
    try:
        found = musicbrainz.search(text)
    except requests.RequestException as e:
        log.warning("MusicBrainz search for %r failed: %s", text, logs.reason(e))
        return jsonify(error="MusicBrainz is busy. Try again in a moment."), 502
    followed = {f["mbid"]: f["custom_genres"] for f in my_follows()}
    return jsonify([{**a, "genres": followed.get(a["mbid"]) or a.get("genres") or [],
                     "followed": a["mbid"] in followed} for a in found])


@app.post("/api/follow")
@login_required
def follow():
    mbid = requested_mbid()
    follows = my_follows()
    if any(f["mbid"] == mbid for f in follows):
        return jsonify(ok=True)
    if len(follows) >= MAX_FOLLOWS:
        return jsonify(error=f"You can follow up to {MAX_FOLLOWS} artists."), 409
    known = db.query("SELECT name, kind, genres FROM artists WHERE id = %(m)s", {"m": mbid})
    try:
        artist = known[0] if known else musicbrainz.find(mbid)
    except requests.RequestException as e:
        log.warning("MusicBrainz lookup of %s for a follow failed: %s", mbid, logs.reason(e))
        return jsonify(error="MusicBrainz is busy. Try again in a moment."), 502
    if not artist:
        return jsonify(error="No such artist."), 404
    db.query("""WITH stored AS (
                  INSERT INTO artists (id, name, mb_name, mbid, kind, genres, updated_at)
                  VALUES (%(m)s, %(n)s, %(n)s, %(m)s, %(k)s, %(g)s::text[], now())
                  ON CONFLICT (id) DO NOTHING
                )
                INSERT INTO user_follows (user_id, mbid) VALUES (%(u)s, %(m)s)
                ON CONFLICT DO NOTHING RETURNING mbid""",
             {"u": auth.current_user()["id"], "m": mbid, "n": artist["name"], "k": artist["kind"] or "other",
              "g": list(artist.get("genres") or [])})
    return jsonify(ok=True)


@app.post("/api/unfollow")
@login_required
def unfollow():
    db.query("DELETE FROM user_follows WHERE user_id = %(u)s AND mbid = %(m)s RETURNING mbid",
             {"u": auth.current_user()["id"], "m": requested_mbid()})
    return jsonify(ok=True)


@app.post("/api/genres")
@login_required
def set_genres():
    mbid = requested_mbid()
    wanted = json_body().get("genres")
    if wanted is not None:
        if not isinstance(wanted, list) or not all(isinstance(g, str) and "\x00" not in g for g in wanted):
            abort(400)
        wanted = list(dict.fromkeys(filter(None, (" ".join(g.split()).lower() for g in wanted))))
        if len(wanted) > MAX_GENRES or any(len(g) > MAX_GENRE_NAME for g in wanted):
            return jsonify(error=f"Use up to {MAX_GENRES} genres of {MAX_GENRE_NAME} characters or fewer."), 400
    saved = db.query("""UPDATE user_follows SET custom_genres = %(g)s::text[]
                        WHERE user_id = %(u)s AND mbid = %(m)s RETURNING mbid""",
                     {"g": wanted or None, "u": auth.current_user()["id"], "m": mbid})
    if not saved:
        return jsonify(error="Follow the artist before changing its genre."), 404
    return jsonify(ok=True)


@app.post("/api/groups")
@login_required
def create_group():
    auth.check_csrf()
    name = json_body().get("name")
    name = " ".join(name.split()) if isinstance(name, str) else ""
    if not 1 <= len(name) <= MAX_GROUP_NAME or "\x00" in name:
        return jsonify(error=f"Give the group a name of 1 to {MAX_GROUP_NAME} characters."), 400
    if sum(not g["favorite"] for g in my_groups()) >= MAX_GROUPS:
        return jsonify(error=f"You can have up to {MAX_GROUPS} groups."), 409
    made = db.query("""INSERT INTO user_groups (user_id, name) VALUES (%(u)s, %(n)s)
                       ON CONFLICT (user_id, name) DO NOTHING RETURNING id""",
                    {"u": auth.current_user()["id"], "n": name})
    if not made:
        return jsonify(error="You already have a group with that name."), 409
    return jsonify(id=made[0]["id"])


@app.post("/api/groups/delete")
@login_required
def delete_group():
    auth.check_csrf()
    group = requested_group(json_body())
    if group["favorite"]:
        return jsonify(error=f"{group['name']} can't be deleted."), 400
    db.query("DELETE FROM user_groups WHERE id = %(g)s RETURNING id", {"g": group["id"]})
    return jsonify(ok=True)


@app.post("/api/groups/member")
@login_required
def set_group_member():
    auth.check_csrf()
    q = json_body()
    group, mbid = requested_group(q), str(q.get("mbid"))
    params = {"g": group["id"], "u": auth.current_user()["id"], "m": mbid}
    if q.get("member") is False:
        db.query("DELETE FROM group_members WHERE group_id = %(g)s AND mbid = %(m)s RETURNING mbid", params)
    elif mbid not in {f["mbid"] for f in my_follows()}:
        return jsonify(error="Follow the artist before adding it to a group."), 404
    else:
        db.query("""INSERT INTO group_members (group_id, user_id, mbid) VALUES (%(g)s, %(u)s, %(m)s)
                    ON CONFLICT DO NOTHING RETURNING mbid""", params)
    return jsonify(ok=True)


@app.post("/api/home")
@login_required
def set_home():
    auth.check_csrf()
    q = json_body()
    lat, lon = q.get("lat"), q.get("lon")
    if not q.get("clear"):
        numbers = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                      for v in (lat, lon))
        if not numbers or abs(lat) > 90 or abs(lon) > 180:
            abort(400)
        lat, lon = round(lat, 1), round(lon, 1)
    else:
        lat = lon = None
    db.query("UPDATE users SET home_lat = %(a)s, home_lon = %(o)s WHERE id = %(u)s RETURNING id",
             {"a": lat, "o": lon, "u": auth.current_user()["id"]})
    return jsonify(ok=True, home=lat is not None)


@app.get("/privacy")
def privacy():
    return render_template("privacy.html")


def upcoming_for_user(tz) -> dict:
    rows = db.query(f"""
        SELECT e.source, e.source_id, e.artist_id, e.type, e.title, e.url, e.event_time, e.published_at,
               e.payload,
               CASE WHEN e.source = 'youtube' THEN 'teasers'
                    WHEN e.type = 'concert' THEN 'concerts' ELSE 'releases' END AS section
        FROM events e
        WHERE e.artist_id = ANY(%(ids)s::text[]) AND e.source IN ({OFFICIAL})
          AND ((e.type IN ('concert', 'release', 'announcement') AND e.source <> 'youtube' AND {FROM_TODAY})
               OR (e.type = 'announcement' AND e.source = 'youtube'
                   AND e.published_at >= now() - interval '30 days'))
        ORDER BY COALESCE(e.event_time, e.published_at), e.source, e.source_id
        LIMIT 2000""", {"ids": list(my_graph()["artists"]), **viewer_today(tz)})
    found = {"concerts": [], "releases": [], "teasers": []}
    for r in rows:
        r["payload"] = r["payload"] or {}
        found[r.pop("section")].append(r)
    found["teasers"].reverse()
    user = auth.current_user()
    home = (user["home_lat"], user["home_lon"]) if user["home_lat"] is not None else None
    found["concerts"] = concerts.rank(concerts.merge(found["concerts"]), home, db.now())
    return found


def played_for_user(tz) -> list[dict]:
    rows = db.query(f"""
        SELECT e.source, e.source_id, e.artist_id, e.type, e.title, e.url, e.event_time, e.published_at, e.payload
        FROM events e
        WHERE e.artist_id = ANY(%(ids)s::text[]) AND e.source IN ({OFFICIAL}) AND e.type = 'concert'
          AND e.event_time >= %(now)s::timestamptz - interval '60 days' AND NOT {FROM_TODAY}
          AND e.payload->>'lat' IS NOT NULL AND e.payload->>'lon' IS NOT NULL
        ORDER BY e.event_time, e.source, e.source_id
        LIMIT 500""", {"ids": list(my_graph()["artists"]), **viewer_today(tz)})
    return concerts.rank(concerts.merge(rows), None, db.now())


@app.get("/api/upcoming")
@login_required
def upcoming_events():
    tz = request.args.get("tz")
    found = {**upcoming_for_user(tz), "played": played_for_user(tz)}
    return jsonify({section: plain(rows) for section, rows in found.items()})


@app.get("/calendar.ics")
@login_required
def calendar():
    rows = upcoming_for_user(request.args.get("tz"))["concerts"]
    source, source_id = request.args.get("source"), request.args.get("id")
    if source or source_id:
        rows = [r for r in rows if (r["source"], r["source_id"]) == (source, source_id)]
        if not rows:
            abort(404)
    names = {i: a["name"] for i, a in my_graph()["artists"].items()}
    return Response(concerts.ics(rows, names, db.now()), mimetype="text/calendar",
                    headers={"Content-Disposition": "attachment; filename=stanner.ics"})


@app.post("/api/events")
@login_required
def events():
    q = json_body()
    mine = set(my_graph()["artists"])
    wanted = {str(i) for i in q.get("ids") or []}
    ids = sorted(mine & wanted if wanted else mine)
    if not ids:
        return jsonify([])
    upcoming = bool(q.get("upcoming"))
    if upcoming:
        when = f"""e.source IN ({OFFICIAL}) AND (
                     {FROM_TODAY}
                     OR (e.type = 'announcement' AND e.published_at >= now() - interval '30 days'))"""
        order = f"""{FROM_TODAY} DESC,
                   CASE WHEN {FROM_TODAY}
                        THEN EXTRACT(EPOCH FROM {WHEN})
                        ELSE -EXTRACT(EPOCH FROM e.published_at) END"""
    else:
        when = "COALESCE(e.published_at, e.event_time) <= now()"
        order = "COALESCE(e.published_at, e.event_time) DESC"
    sql = f"""
        SELECT e.source, e.source_id, e.artist_id, e.type, e.title, e.url, e.event_time, e.published_at,
               e.payload
        FROM events e
        WHERE e.artist_id = ANY(%(ids)s::text[])
          AND (%(type)s::text = '' OR e.type = %(type)s::text)
          AND (%(source)s::text = '' OR e.source = %(source)s::text)
          AND (%(q)s::text = '' OR strpos(lower(e.title), lower(%(q)s::text)) > 0)
          AND {when}
        ORDER BY {order}
        LIMIT %(limit)s OFFSET %(offset)s"""
    rows = run(sql, ids=ids, type=q.get("type") or "", source=q.get("source") or "",
               q=(q.get("q") or "").strip(), limit=max(0, min(int(q.get("limit", 50)), 200)),
               offset=max(int(q.get("offset", 0)), 0), **viewer_today(q.get("tz")))
    for r in rows:
        r["payload"] = r["payload"] or {}
    return jsonify(rows)


@app.post("/api/activities")
@login_required
def activities():
    q = json_body()
    mine = set(my_graph()["artists"])
    ids = sorted(mine & {str(i) for i in q.get("ids") or []})
    return jsonify(run("""SELECT source, artist_id, kind, title, url, happened_on FROM activities
                          WHERE artist_id = ANY(%(ids)s::text[])
                          ORDER BY happened_on DESC NULLS LAST, title
                          LIMIT %(limit)s OFFSET %(offset)s""", ids=ids,
                      limit=max(0, min(int(q.get("limit", 100)), 500)), offset=max(int(q.get("offset", 0)), 0)))


@app.get("/admin")
@admin_required
def admin():
    return render_template(
        "admin.html",
        sources=db.query("SELECT * FROM ingest_status ORDER BY source"),
        runs=db.query("""SELECT source, mode, started_at, status, rows_fetched, rows_new, error
                         FROM ingest_runs ORDER BY started_at DESC LIMIT 25"""))


def create():
    logs.setup("web")
    db.setup()
    return app


if __name__ == "__main__":
    create().run(host=os.getenv("HOST", "127.0.0.1"), port=5000, debug=False)
