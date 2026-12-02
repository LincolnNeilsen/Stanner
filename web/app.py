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
from flask import (Flask, Response, abort, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)
from flask.signals import got_request_exception

import auth
from auth import login_required
from stanner import concerts, db, log as logs
from stanner.sources import musicbrainz

STATIC = Path(__file__).parent / "static"
OFFICIAL = "'musicbrainz', 'youtube', 'setlistfm', 'ticketmaster', 'jambase'"
MAX_FOLLOWS = 50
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
        a["id"]: {**a, "children": [], "parents": [], "counts": {}, "total": 0, "last": None}
        for a in run("SELECT id, name, mb_name, kind, youtube_channel_id FROM artists")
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
                 FILTER (WHERE COALESCE(published_at, event_time) <= now()) AS last
        FROM events GROUP BY 1, 2"""):
        a = arts.get(r["artist_id"])
        if not a:
            continue
        a["counts"][r["type"]] = r["n"]
        a["total"] += r["n"]
        if r["last"] and (not a["last"] or r["last"] > a["last"]):
            a["last"] = r["last"]
    return arts


def my_follows() -> list[dict]:
    return db.query("SELECT mbid, name, kind FROM user_follows WHERE user_id = %(u)s ORDER BY created_at",
                    {"u": auth.current_user()["id"]})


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
            "youtube_channel_id": None, "children": [], "parents": [], "counts": {}, "total": 0, "last": None}
        queue += [c["id"] for c in mine[aid]["children"]]
    return {"seeds": list(names),
            "artists": {i: {**a, "parents": [p for p in a["parents"] if p["id"] in mine]} for i, a in mine.items()}}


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
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def landing():
    if auth.current_user():
        return redirect(url_for("dashboard"))
    return render_template("landing.html")


@app.get("/app")
@login_required
def dashboard():
    return send_from_directory(STATIC, "index.html")


@app.get("/api/me")
@login_required
def me():
    user = auth.current_user()
    return jsonify(email=user["email"], csrf=auth.csrf_token(), home=user["home_lat"] is not None)


@app.get("/api/graph")
@login_required
def graph():
    return jsonify(my_graph())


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
    followed = {f["mbid"] for f in my_follows()}
    return jsonify([{**a, "followed": a["mbid"] in followed} for a in found])


@app.post("/api/follow")
@login_required
def follow():
    mbid = requested_mbid()
    follows = my_follows()
    if any(f["mbid"] == mbid for f in follows):
        return jsonify(ok=True)
    if len(follows) >= MAX_FOLLOWS:
        return jsonify(error=f"You can follow up to {MAX_FOLLOWS} artists."), 409
    known = db.query("SELECT name, kind FROM artists WHERE id = %(m)s", {"m": mbid})
    try:
        artist = known[0] if known else musicbrainz.find(mbid)
    except requests.RequestException as e:
        log.warning("MusicBrainz lookup of %s for a follow failed: %s", mbid, logs.reason(e))
        return jsonify(error="MusicBrainz is busy. Try again in a moment."), 502
    if not artist:
        return jsonify(error="No such artist."), 404
    db.query("""INSERT INTO user_follows (user_id, mbid, name, kind) VALUES (%(u)s, %(m)s, %(n)s, %(k)s)
                ON CONFLICT DO NOTHING RETURNING mbid""",
             {"u": auth.current_user()["id"], "m": mbid, "n": artist["name"], "k": artist["kind"] or "other"})
    return jsonify(ok=True)


@app.post("/api/unfollow")
@login_required
def unfollow():
    db.query("DELETE FROM user_follows WHERE user_id = %(u)s AND mbid = %(m)s RETURNING mbid",
             {"u": auth.current_user()["id"], "m": requested_mbid()})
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


@app.get("/api/upcoming")
@login_required
def upcoming_events():
    found = upcoming_for_user(request.args.get("tz"))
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


@app.get("/api/status")
@login_required
def status():
    def load():
        return {
            "sources": run("""
                SELECT s.source, s.last_ok, s.last_status, s.last_finished, s.last_new,
                       s.last_note AS last_error, s.errors_24h, c.n AS total, c.last_ingested
                FROM ingest_status s
                LEFT JOIN (SELECT source, COUNT(*) AS n, MAX(ingested_at) AS last_ingested
                           FROM events GROUP BY source) c USING (source)
                ORDER BY s.source"""),
            "runs": run("""
                SELECT source, mode, started_at, finished_at, status, rows_fetched, rows_new, error
                FROM ingest_runs ORDER BY started_at DESC LIMIT 25"""),
            "growth": run("""
                SELECT day, source, rows_ingested FROM daily_growth
                WHERE day >= CURRENT_DATE - 14 ORDER BY day"""),
        }
    return jsonify(cached("status", 60, load))


if __name__ == "__main__":
    logs.setup("web")
    db.setup()
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=5000, debug=False)
