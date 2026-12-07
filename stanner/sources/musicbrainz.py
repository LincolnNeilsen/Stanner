import logging
import re
import time
from functools import lru_cache

import requests

from .. import config
from ..http import RateLimiter, get
from ..log import reason
from . import MAX_FAILURES_IN_A_ROW, describe, each, event, parse_date

NAME = "musicbrainz"
API = "https://musicbrainz.org/ws/2"
_limit = RateLimiter(1.1)

CHILD_RELATIONS = {"member of band": "member", "subgroup": "subgroup"}
_CHANNEL_RX = re.compile(r"youtube\.com/channel/(UC[\w-]{22})")
_HANDLE_RX = re.compile(r"youtube\.com/(@[\w.\-]+|user/[\w.\-]+|c/[\w.\-]+)")


_RETRY = {"retries": 8, "backoff": 3}
SEARCH_RETRIES, RETRY_PAUSE = 3, 1.0
_LUCENE = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')
warnings: list[str] = []
log = logging.getLogger(__name__)


def _get(url, params):
    return get(url, params=params, limiter=_limit, **_RETRY)


def lookup(mbid: str) -> dict:
    return _get(f"{API}/artist/{mbid}", {"inc": "artist-rels+url-rels+aliases+genres", "fmt": "json"}).json()


def _english_name(a: dict) -> str:
    for al in a.get("aliases") or []:
        if al.get("locale") == "en" and al.get("primary"):
            return al["name"]
    return a["name"]


def _kind(a: dict) -> str:
    kind = (a.get("type") or "other").lower()
    return kind if kind in ("group", "person") else "other"


def _summary(a: dict) -> dict:
    area = (a.get("area") or {}).get("name")
    return {"mbid": a["id"], "name": _english_name(a), "kind": _kind(a),
            "detail": ", ".join(x for x in (a.get("disambiguation"), area) if x),
            "genres": _top_genres(a.get("genres") or [])}


def _quick(url: str, params: dict, **options):
    for attempt in range(SEARCH_RETRIES + 1):
        try:
            return get(url, params=params, limiter=_limit, retries=0, timeout=10, **options)
        except requests.RequestException as e:
            status = getattr(e.response, "status_code", None)
            if attempt == SEARCH_RETRIES or (status and status < 500 and status != 429):
                raise
            log.warning("musicbrainz: attempt %s failed, trying again: %s", attempt + 1, reason(e))
            time.sleep(RETRY_PAUSE * (attempt + 1))


@lru_cache(maxsize=1)
def genre_names() -> frozenset:
    r = _quick(f"{API}/genre/all", {"fmt": "txt"})
    return frozenset(r.text.splitlines())


def _top_genres(tags: list, known: frozenset | None = None) -> list[str]:
    ranked = sorted(tags, key=lambda t: (-t["count"], t["name"]))
    return [t["name"] for t in ranked if t["count"] > 0 and (known is None or t["name"] in known)][:2]


@lru_cache(maxsize=256)
def _matches(text: str) -> tuple[dict, ...]:
    query = _LUCENE.sub(r"\\\1", text.lower())
    d = _quick(f"{API}/artist", {"query": query, "limit": 15, "fmt": "json"}).json()
    return tuple({**_summary(a), "tags": a.get("tags") or []} for a in d.get("artists", []))


def search(text: str) -> tuple[dict, ...]:
    found = _matches(text)
    try:
        known = genre_names()
    except requests.RequestException as e:
        log.warning("musicbrainz: genre list unavailable, showing results without genres: %s", reason(e))
        known = frozenset()
    return tuple({**{k: v for k, v in a.items() if k != "tags"}, "genres": _top_genres(a["tags"], known)}
                 for a in found)


def find(mbid: str) -> dict | None:
    r = _quick(f"{API}/artist/{mbid}", {"inc": "aliases+genres", "fmt": "json"}, ok404=True)
    return _summary(r.json()) if r is not None else None


def _youtube_channel(a: dict) -> str | None:
    handle = None
    for r in a.get("relations") or []:
        res = (r.get("url") or {}).get("resource", "")
        if r.get("type") != "youtube" or r.get("ended"):
            continue
        if m := _CHANNEL_RX.search(res):
            return m.group(1)
        if (m := _HANDLE_RX.search(res)) and not handle:
            handle = m.group(1)
    if handle:
        from .youtube import resolve_handle

        return resolve_handle(handle)
    return None


def _links(a: dict, mbid: str, kind: str) -> list[dict]:
    out = []
    for r in a.get("relations") or []:
        other = r.get("artist")
        if not other:
            continue
        rel = None
        if r["type"] in CHILD_RELATIONS and r["direction"] == "backward":
            rel = CHILD_RELATIONS[r["type"]]
        elif r["type"] == "is person" and kind == "person":
            rel = "alias"
        if rel:
            out.append({"parent_id": mbid, "child_id": other["id"], "relation": rel,
                        "ended": bool(r.get("ended"))})
    return out


def crawl(follows: list[str], overrides: dict, known: dict | None = None,
          known_links: list | None = None) -> tuple[dict, list, dict]:
    known = known or {}
    artists, links, raw = {}, [], {}
    failed, channel_failed, streak = [], [], 0
    queue = [(m, 0) for m in follows]
    while queue and len(artists) < config.MAX_ARTISTS:
        mbid, depth = queue.pop(0)
        if mbid in artists:
            continue
        old = known.get(mbid)
        try:
            a = lookup(mbid)
            kind = _kind(a)
            found = {"id": mbid, "mbid": mbid, "mb_name": a["name"], "kind": kind,
                     "name": overrides.get(mbid, {}).get("name") or _english_name(a),
                     "genres": _top_genres(a.get("genres") or [])}
            children = _links(a, mbid, kind)
        except Exception as e:
            name = old["name"] if old else mbid
            log.warning("musicbrainz: lookup failed for %s (%s): %s", name, mbid, reason(e),
                        exc_info=not isinstance(e, requests.RequestException))
            failed.append((name, describe(e)))
            streak += 1
            if streak == MAX_FAILURES_IN_A_ROW:
                raise RuntimeError(f"{streak} MusicBrainz lookups failed in a row; last error: {describe(e)}")
            if not old:
                continue
            found, children = old, [l for l in known_links or [] if l["parent_id"] == mbid]
        else:
            streak = 0
            raw[mbid] = a
            try:
                channel = overrides.get(mbid, {}).get("youtube_channel_id") or _youtube_channel(a)
            except Exception as e:
                channel = old and old.get("youtube_channel_id")
                channel_failed.append((found["name"], describe(e)))
                log.warning("musicbrainz: YouTube channel lookup failed for %s (%s): %s", found["name"], mbid,
                            reason(e), exc_info=not isinstance(e, requests.RequestException))
            found["youtube_channel_id"] = channel
        artists[mbid] = found
        print(f"  [{depth}] {found['name']} ({found['kind']})")
        if depth < config.MAX_DEPTH:
            links += children
            queue += [(l["child_id"], depth + 1) for l in children]
    if failed and not raw:
        raise RuntimeError(f"every MusicBrainz lookup failed; first error: {failed[0][1]}")
    if failed:
        warnings.append(f"lookup failed for {len(failed)} artists, kept any earlier data "
                        f"({', '.join(n for n, _ in failed[:10])}); first error: {failed[0][1]}")
    if channel_failed:
        warnings.append(f"YouTube channel lookup failed for {len(channel_failed)} artists, kept any earlier channel "
                        f"({', '.join(n for n, _ in channel_failed[:10])}); first error: {channel_failed[0][1]}")
    if any(m not in artists for m, _ in queue):
        warnings.append(f"artist limit of {config.MAX_ARTISTS} reached; some artists were left out")
    return artists, links, raw


def release_groups(mbid: str) -> list[dict]:
    out, offset = [], 0
    while True:
        d = _get(f"{API}/release-group", {"artist": mbid, "limit": 100, "offset": offset, "fmt": "json"}).json()
        out += d["release-groups"]
        offset += len(d["release-groups"])
        if not d["release-groups"] or offset >= d["release-group-count"]:
            return out


def to_event(rg: dict, artist_id: str) -> dict:
    from ..db import now

    when = parse_date(rg.get("first-release-date"))
    type_ = "announcement" if when and when > now() else "release"
    kinds = [rg.get("primary-type")] + (rg.get("secondary-types") or [])
    return event(NAME, rg["id"], artist_id, type_, rg["title"],
                 f"https://musicbrainz.org/release-group/{rg['id']}",
                 published_at=when, event_time=when,
                 payload={"kinds": [k for k in kinds if k], "first_release_date": rg.get("first-release-date")})


def fetch(artists: list[dict], since) -> list[dict]:
    return each(artists, lambda a: [to_event(rg, a["id"]) for rg in release_groups(a["id"])], warnings)
