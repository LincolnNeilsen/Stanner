"""The list of followed artists that every fetcher iterates over."""

import json

from . import config, db

CACHE = config.CACHE_DIR / "followed_artists.json"


def followed(offline: bool = False) -> list[dict]:
    """Followed tree from the database, or the local cache written by the MusicBrainz crawl."""
    if offline:
        if not CACHE.exists():
            raise RuntimeError("No local artist cache. Run: python -m stanner run musicbrainz --dry-run")
        return json.loads(CACHE.read_text(encoding="utf-8"))
    return db.query("""
        SELECT a.id, a.name, a.mb_name, a.kind, a.youtube_channel_id, f.depth,
               p.name AS parent_name, COALESCE(pl.parent_ids, '{}') AS parent_ids
        FROM followed_artists f
        JOIN artists a ON a.id = f.id
        LEFT JOIN artists p ON p.id = f.parent_id
        LEFT JOIN (SELECT child_id, array_agg(DISTINCT parent_id) AS parent_ids
                   FROM artist_links GROUP BY child_id) pl ON pl.child_id = a.id
    """)


def write_cache(artists: dict, links: list, follows: list[str]):
    """Mirror of the followed_artists view, computed locally (used by --dry-run and seeding)."""
    children, parents = {}, {}
    for l in links:
        children.setdefault(l["parent_id"], []).append(l["child_id"])
        parents.setdefault(l["child_id"], []).append(l["parent_id"])
    out, seen = [], {}
    frontier = [(m, None, 0) for m in follows]
    while frontier:
        aid, parent, depth = frontier.pop(0)
        if aid in seen or aid not in artists:
            continue
        seen[aid] = True
        a = artists[aid]
        out.append({
            "id": aid, "name": a["name"], "mb_name": a.get("mb_name"), "kind": a["kind"],
            "youtube_channel_id": a.get("youtube_channel_id"),
            "depth": depth, "parent_name": artists[parent]["name"] if parent else None,
            "parent_ids": sorted(set(parents.get(aid, []))),
        })
        frontier += [(c, aid, depth + 1) for c in children.get(aid, [])]
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out
