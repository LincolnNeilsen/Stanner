import json
import traceback
import uuid
from datetime import timedelta

from . import artists as artists_mod
from . import config, db
from .sources import jambase, musicbrainz, setlistfm, ticketmaster, youtube

SOURCES = {m.NAME: m for m in (youtube, ticketmaster, jambase, musicbrainz, setlistfm)}


def refresh_artist_tree(dry_run: bool) -> list[dict]:
    f = config.load_follows()
    if not dry_run:
        extra = db.query("SELECT DISTINCT mbid FROM user_follows ORDER BY mbid")
        f["follow"] = list(dict.fromkeys(f["follow"] + [r["mbid"] for r in extra]))
    if not f["follow"]:
        raise RuntimeError("no followed artists in config/follows.toml or user accounts")
    print("Walking MusicBrainz tree...")
    try:
        arts, links, _ = musicbrainz.crawl(f["follow"], f["overrides"])
    except Exception as e:
        if dry_run:
            raise
        musicbrainz.warnings.append(f"tree walk failed ({type(e).__name__}); kept existing artist tree")
        print(f"  tree walk failed: {e}; using the artist tree already in the database")
        return artists_mod.followed()
    tree = artists_mod.write_cache(arts, links, f["follow"])
    if not dry_run:
        ts = db.now()
        db.load_rows("artists", [{**a, "updated_at": ts} for a in arts.values()], db.ARTIST_FIELDS, truncate=True)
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
            return True
        if rows:
            run["rows_new"] = db.insert_events(rows)
        if hasattr(mod, "settle"):
            mod.settle()
        run.update(status="ok", watermark=started)
        notes = getattr(mod, "warnings", None)
        if notes:
            run["error"] = "; ".join(notes)[:2000]
            notes.clear()
        print(f"[{name}] fetched={len(rows)} new={run['rows_new']}")
        return True
    except Exception as e:
        traceback.print_exc()
        run.update(status="error", error=f"{type(e).__name__}: {e}"[:2000])
        return False
    finally:
        if not dry_run:
            run["finished_at"] = db.now()
            try:
                db.record_run(**run)
            except Exception:
                traceback.print_exc()
