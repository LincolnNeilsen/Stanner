"""YouTube Data API: playlistItems on each channel's uploads playlist (live and seed)."""

from datetime import datetime

from .. import config
from ..classify import classify_video
from ..http import RateLimiter, get
from . import event

NAME = "youtube"
API = "https://www.googleapis.com/youtube/v3"
_limit = RateLimiter(0.5)


def _auth() -> dict:
    """Key goes in a header so it never appears in URLs, error messages or logs."""
    return {"X-Goog-Api-Key": config.YOUTUBE_API_KEY}


def resolve_handle(handle: str) -> str | None:
    """'@name', 'user/name' or 'c/name' -> UC... channel id (needs YOUTUBE_API_KEY)."""
    if not config.YOUTUBE_API_KEY:
        return None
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
    return event(NAME, video_id, artist_id, classify_video(title), title,
                 f"https://www.youtube.com/watch?v={video_id}", published_at=published,
                 payload={"channel_id": channel_id})


def _published(item: dict) -> datetime:
    return datetime.fromisoformat(item["snippet"]["publishedAt"].replace("Z", "+00:00"))


def _uploads(channel_id: str):
    """Yield pages of a channel's uploads, newest first. 1 quota unit per page of 50 (10k/day)."""
    if not config.YOUTUBE_API_KEY:
        raise RuntimeError("YOUTUBE_API_KEY is not set")
    params = {"part": "snippet", "playlistId": "UU" + channel_id[2:], "maxResults": 50}
    while True:
        r = get(f"{API}/playlistItems", params=params, headers=_auth(), limiter=_limit, ok404=True)
        if r is None:
            print(f"  youtube: no uploads found for channel {channel_id}")
            return
        d = r.json()
        yield d.get("items", [])
        if not d.get("nextPageToken"):
            return
        params["pageToken"] = d["nextPageToken"]


def fetch(artists: list[dict], since) -> list[dict]:
    """Page back until the watermark. No watermark: newest page only (history comes from the seed)."""
    rows = []
    for a in artists:
        ch = a.get("youtube_channel_id")
        if not ch:
            continue
        for items in _uploads(ch):
            new = [i for i in items if not since or _published(i) >= since]
            rows += seed_events(new, a["id"], ch)
            if not since or len(new) < len(items):
                break
    return rows


# ---------- seed (back catalog) ----------
def seed_fetch(channel_id: str) -> list[dict]:
    return [i for page in _uploads(channel_id) for i in page]


def seed_events(items: list[dict], artist_id: str, channel_id: str) -> list[dict]:
    return [_event(i["snippet"]["resourceId"]["videoId"], i["snippet"]["title"], _published(i),
                   artist_id, channel_id)
            for i in items if i["snippet"]["title"] not in ("Private video", "Deleted video")]
