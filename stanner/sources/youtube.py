import logging
from datetime import datetime

from .. import config
from ..classify import classify_video
from ..http import RateLimiter, get
from ..log import reason
from . import describe, each, event

NAME = "youtube"
REFRESH_AFTER_DAYS = 20
API = "https://www.googleapis.com/youtube/v3"
_limit = RateLimiter(0.5)
warnings: list[str] = []
log = logging.getLogger(__name__)


def _auth() -> dict:
    return {"X-Goog-Api-Key": config.YOUTUBE_API_KEY}


def resolve_handle(handle: str) -> str | None:
    if not config.YOUTUBE_API_KEY:
        raise RuntimeError("YOUTUBE_API_KEY is not set")
    if handle.startswith("@"):
        params = {"forHandle": handle}
    elif handle.startswith("user/"):
        params = {"forUsername": handle[5:]}
    else:
        params = {"forHandle": "@" + handle.split("/", 1)[1]}
    d = get(f"{API}/channels", params={"part": "id", **params},
            headers=_auth(), limiter=_limit).json()
    items = d.get("items") or []
    return items[0]["id"] if items else None


def _event(video_id, title, published: datetime, artist_id, channel_id):
    from ..db import now

    return event(NAME, video_id, artist_id, classify_video(title), title,
                 f"https://www.youtube.com/watch?v={video_id}", published_at=published,
                 payload={"channel_id": channel_id, "fetched_at": now().isoformat()})


def _published(item: dict) -> datetime:
    return datetime.fromisoformat(item["snippet"]["publishedAt"].replace("Z", "+00:00"))


def _uploads(channel_id: str):
    if not config.YOUTUBE_API_KEY:
        raise RuntimeError("YOUTUBE_API_KEY is not set")
    params = {"part": "snippet", "playlistId": "UU" + channel_id[2:], "maxResults": 50}
    while True:
        r = get(f"{API}/playlistItems", params=params, headers=_auth(), limiter=_limit, ok404=True)
        if r is None:
            log.warning("youtube: no uploads found for channel %s", channel_id)
            return
        d = r.json()
        yield d.get("items", [])
        if not d.get("nextPageToken"):
            return
        params["pageToken"] = d["nextPageToken"]


def _recent(artist: dict, since) -> list[dict]:
    channel, rows = artist["youtube_channel_id"], []
    cutoff = None if artist.get("backfill") else since
    for items in _uploads(channel):
        new = [i for i in items if not cutoff or _published(i) >= cutoff]
        rows += seed_events(new, artist["id"], channel)
        if not cutoff or len(new) < len(items):
            break
    return rows


def fetch(artists: list[dict], since) -> list[dict]:
    return each([a for a in artists if a.get("youtube_channel_id")], lambda a: _recent(a, since), warnings)


def refresh(stored: list[dict]) -> list[dict]:
    if not config.YOUTUBE_API_KEY:
        raise RuntimeError("YOUTUBE_API_KEY is not set")
    known = {r["source_id"]: r for r in stored}
    d = get(f"{API}/videos", params={"part": "snippet", "id": ",".join(known), "maxResults": 50},
            headers=_auth(), limiter=_limit).json()
    return [_event(i["id"], i["snippet"]["title"], known[i["id"]]["published_at"], known[i["id"]]["artist_id"],
                   known[i["id"]]["channel_id"]) for i in d["items"]]


def update_pictures(days: int = REFRESH_AFTER_DAYS):
    from .. import db

    db.expire_pictures()
    due = db.pictures_due(days)
    for start in range(0, len(due), 50):
        batch = due[start:start + 50]
        if not config.YOUTUBE_API_KEY:
            raise RuntimeError("YOUTUBE_API_KEY is not set")
        d = get(f"{API}/channels", params={"part": "snippet", "id": ",".join(batch), "maxResults": 50},
                headers=_auth(), limiter=_limit).json()
        found = {i["id"]: i["snippet"].get("thumbnails", {}) for i in d.get("items", [])}
        db.store_pictures({c: (found.get(c, {}).get("medium") or found.get(c, {}).get("default") or {}).get("url")
                           for c in batch})


def settle():
    try:
        update_pictures()
    except Exception as e:
        log.warning("youtube: channel pictures not updated: %s", reason(e), exc_info=True)
        warnings.append(f"channel pictures not updated; {describe(e)}")


def seed_fetch(channel_id: str) -> list[dict]:
    return [i for page in _uploads(channel_id) for i in page]


def seed_events(items: list[dict], artist_id: str, channel_id: str) -> list[dict]:
    return [_event(i["snippet"]["resourceId"]["videoId"], i["snippet"]["title"], _published(i),
                   artist_id, channel_id)
            for i in items if i["snippet"]["title"] not in ("Private video", "Deleted video")]
