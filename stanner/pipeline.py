"""Live (scheduled) run: fetch since watermark -> insert new events -> log run."""

import json
import traceback
import uuid
from datetime import timedelta

from . import artists as artists_mod
from . import config, db
from .sources import musicbrainz, setlistfm, ticketmaster, youtube

SOURCES = {m.NAME: m for m in (youtube, ticketmaster, musicbrainz, setlistfm)}


def refresh_artist_tree(dry_run: bool) -> list[dict]:
    """Daily: re-walk the MusicBrainz tree and snapshot artists / links / follows.

    If the walk fails partway (MusicBrainz throttling), keep the tree already in the database:
    writing a partial walk would silently drop artists from the followed tree.
    """
    f = config.load_follows()
    if not f["follow"]:
        raise RuntimeError("config/follows.toml has no followed artists")
    print("Walking MusicBrainz tree...")
    try:
        arts, links, _ = musicbrainz.crawl(f["follow"], f["overrides"])
    except Exception as e:  # noqa: BLE001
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


def run_source(name: str, dry_run: bool = False, full: bool = False) -> bool:
    """full=True ignores the watermark (re-fetch everything the source still exposes)."""
    mod = SOURCES[name]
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
        # Watermark = start of this run: everything published before it has now been seen.
        run.update(status="ok", watermark=started)
        notes = getattr(mod, "warnings", None)
        if notes:  # partial success: recorded for the dashboard, not a failure
            run["error"] = "; ".join(notes)[:2000]
            notes.clear()
        print(f"[{name}] fetched={len(rows)} new={run['rows_new']}")
        return True
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        # Watermark stays at the last good run, so the next run backfills this gap.
        run.update(status="error", error=f"{type(e).__name__}: {e}"[:2000])
        return False
    finally:
        if not dry_run:
            run["finished_at"] = db.now()
            try:
                db.record_run(**run)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
