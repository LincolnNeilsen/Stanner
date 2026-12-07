import json
import logging
import uuid
from datetime import timedelta

from . import artists as artists_mod
from . import config, db
from .log import reason
from .sources import (describe, jambase, mbevents, musicbrainz, setlistfm, ticketmaster, wikidata, wikimedia,
                      youtube)

log = logging.getLogger(__name__)
REFRESH_AFTER_DAYS = youtube.REFRESH_AFTER_DAYS
SOURCES = {m.NAME: m for m in (youtube, ticketmaster, jambase, musicbrainz, setlistfm, wikimedia, mbevents, wikidata)}


def refresh_artist_tree(dry_run: bool) -> list[dict]:
    f = config.load_follows()
    if not dry_run:
        extra = db.query("SELECT DISTINCT mbid FROM user_follows ORDER BY mbid")
        f["follow"] = list(dict.fromkeys(f["follow"] + [r["mbid"] for r in extra]))
    if not f["follow"]:
        raise RuntimeError("no followed artists in config/follows.toml or user accounts")
    print("Walking MusicBrainz tree...")
    try:
        known, known_links = {}, []
        if not dry_run:
            known = {r["id"]: r for r in db.query(
                "SELECT id, name, mb_name, mbid, kind, youtube_channel_id, genres FROM artists")}
            known_links = db.query("SELECT parent_id, child_id, relation, ended FROM artist_links")
        arts, links, _ = musicbrainz.crawl(f["follow"], f["overrides"], known, known_links)
    except Exception as e:
        if dry_run:
            raise
        log.error("musicbrainz: could not walk the artist tree: %s", reason(e), exc_info=True)
        musicbrainz.warnings.append(f"artist list not updated, kept the existing one; {describe(e)}")
        return artists_mod.followed()
    tree = artists_mod.write_cache(arts, links, f["follow"])
    if not dry_run:
        ts = db.now()
        db.replace_artists([{**a, "updated_at": ts} for a in arts.values()])
        db.load_rows("artist_links", links, db.LINK_FIELDS, truncate=True)
        db.load_rows("seed_follows", [{"mbid": m, "note": arts.get(m, {}).get("name"), "loaded_at": ts}
                                      for m in f["follow"]], db.FOLLOW_FIELDS, truncate=True)
    print(f"{len(arts)} artists, {len(links)} links")
    return tree


def mark_new(source: str, arts: list[dict]):
    known = {r["artist_id"] for r in
             db.query("SELECT DISTINCT artist_id FROM events WHERE source = %(s)s", {"s": source})}
    for a in arts:
        a["backfill"] = a["id"] not in known


def refresh_youtube(days: int = REFRESH_AFTER_DAYS) -> bool:
    due = db.youtube_due(days)
    print(f"[youtube] {len(due)} stored videos are due for refresh")
    kept = removed = 0
    db.expire_pictures()
    try:
        for start in range(0, len(due), 50):
            batch = due[start:start + 50]
            found = youtube.refresh(batch)
            if found:
                db.insert_events(found)
            gone = list({r["source_id"] for r in batch} - {r["source_id"] for r in found})
            removed += db.delete_events("youtube", gone) if gone else 0
            kept += len(found)
        youtube.update_pictures(days)
    except Exception as e:
        log.error("youtube: refresh stopped after %s refreshed and %s deleted: %s", kept, removed, reason(e),
                  exc_info=True)
        log.error("youtube: %s rows are over 30 days old. Run the refresh again, "
                  "or run: python -m stanner purge youtube", len(db.youtube_due(30)))
        return False
    print(f"[youtube] refreshed {kept}, deleted {removed} no longer on YouTube")
    return True


def run_source(name: str, dry_run: bool = False, full: bool = False) -> bool:
    mod = SOURCES[name]
    if dry_run and getattr(mod, "METERED", False):
        print(f"[{name}] skipped: a dry run would spend metered API calls")
        return True
    started = db.now()
    run = {"run_id": uuid.uuid4().hex, "source": name, "mode": "live", "started_at": started,
           "rows_fetched": 0, "rows_new": 0, "watermark": None, "error": None}
    try:
        if name == "musicbrainz":
            arts = refresh_artist_tree(dry_run)
        else:
            arts = artists_mod.followed(offline=dry_run)
        wm = None if dry_run or full else db.last_watermark(name)
        since = wm - timedelta(days=config.OVERLAP_DAYS) if wm else None
        if since:
            mark_new(name, arts)
        print(f"[{name}] {len(arts)} artists, since={since}")
        rows = mod.fetch(arts, since)
        run["rows_fetched"] = len(rows)
        if dry_run:
            for r in rows[:15]:
                print(f"  {r['type']:<12} {str(r['published_at'])[:10]}  {r['title'][:80]}")
            print(f"[{name}] dry run: {len(rows)} rows fetched (not written)")
            out = config.CACHE_DIR / f"dryrun_{name}.json"
            out.write_text(json.dumps(rows, default=str, ensure_ascii=False, indent=1), encoding="utf-8")
        else:
            if rows:
                run["rows_new"] = db.insert_events(rows)
            if hasattr(mod, "settle"):
                mod.settle()
        run.update(status="ok", watermark=started)
    except Exception as e:
        log.error("%s: run failed: %s", name, reason(e), exc_info=True)
        run.update(status="error", error=describe(e))
    notes = getattr(mod, "warnings", [])
    if notes:
        if run["status"] == "ok":
            run.update(status="partial", watermark=None)
        run["error"] = "; ".join(filter(None, [run["error"], *notes]))[:2000]
        notes.clear()
    print(f"[{name}] {run['status']}: fetched={run['rows_fetched']} new={run['rows_new']}")
    if run["error"]:
        log.log(logging.ERROR if run["status"] == "error" else logging.WARNING, "%s: run %s %s: %s",
                name, run["run_id"], run["status"], run["error"])
    if not dry_run:
        run["finished_at"] = db.now()
        try:
            db.record_run(**run)
        except Exception as e:
            log.error("%s: could not record run %s: %s", name, run["run_id"], reason(e), exc_info=True)
            return False
    return run["status"] == "ok"
