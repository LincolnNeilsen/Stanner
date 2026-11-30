import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flask import (Flask, abort, jsonify, redirect, render_template, request, send_from_directory,
                   url_for)

import auth
from auth import login_required
from stanner import db

STATIC = Path(__file__).parent / "static"
OFFICIAL = "'musicbrainz', 'youtube', 'setlistfm', 'ticketmaster'"
app = Flask(__name__, static_folder=None)
auth.init_app(app)
_cache: dict = {}


def cached(key, ttl, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.time(), val)
    return val


def run(sql: str, **params):
    return [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}
            for r in db.query(sql, params or None)]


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
    seeds = [r["mbid"] for r in run("SELECT mbid FROM seed_follows") if r["mbid"] in arts]
    return {"seeds": seeds, "artists": arts}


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
    return jsonify(email=auth.current_user()["email"], csrf=auth.csrf_token())


@app.get("/api/graph")
@login_required
def graph():
    return jsonify(cached("graph", 600, build_graph))


@app.post("/api/events")
@login_required
def events():
    if not request.is_json:
        abort(415)
    q = request.get_json() or {}
    upcoming = bool(q.get("upcoming"))
    if upcoming:
        when = f"""e.source IN ({OFFICIAL}) AND (
                     COALESCE(e.event_time, e.published_at) >= now()
                     OR (e.type = 'announcement' AND e.published_at >= now() - interval '30 days'))"""
        order = """(COALESCE(e.event_time, e.published_at) >= now()) DESC,
                   CASE WHEN COALESCE(e.event_time, e.published_at) >= now()
                        THEN EXTRACT(EPOCH FROM COALESCE(e.event_time, e.published_at))
                        ELSE -EXTRACT(EPOCH FROM e.published_at) END"""
    else:
        when = "COALESCE(e.published_at, e.event_time) <= now()"
        order = "COALESCE(e.published_at, e.event_time) DESC"
    sql = f"""
        SELECT e.source, e.source_id, e.artist_id, e.type, e.title, e.url, e.event_time, e.published_at,
               e.payload
        FROM events e
        WHERE (cardinality(%(ids)s::text[]) = 0 OR e.artist_id = ANY(%(ids)s::text[]))
          AND (%(type)s::text = '' OR e.type = %(type)s::text)
          AND (%(source)s::text = '' OR e.source = %(source)s::text)
          AND (%(q)s::text = '' OR strpos(lower(e.title), lower(%(q)s::text)) > 0)
          AND {when}
        ORDER BY {order}
        LIMIT %(limit)s OFFSET %(offset)s"""
    rows = run(sql, ids=list(q.get("ids") or []), type=q.get("type") or "", source=q.get("source") or "",
               q=(q.get("q") or "").strip(), limit=max(0, min(int(q.get("limit", 50)), 200)),
               offset=max(int(q.get("offset", 0)), 0))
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
    db.setup()
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=5000, debug=False)
