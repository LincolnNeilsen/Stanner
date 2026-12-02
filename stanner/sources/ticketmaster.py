from datetime import datetime

from .. import config
from ..http import RateLimiter, get
from . import each, event, number

NAME = "ticketmaster"
API = "https://app.ticketmaster.com/discovery/v2"
_limit = RateLimiter(0.25)
warnings: list[str] = []


def _when(ev) -> datetime | None:
    start = (ev.get("dates") or {}).get("start") or {}
    if start.get("dateTime"):
        return datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00"))
    if start.get("localDate"):
        return datetime.fromisoformat(start["localDate"] + "T00:00:00+00:00")
    return None


def to_event(ev: dict, artist_id: str) -> dict:
    from ..db import now

    venue = ((ev.get("_embedded") or {}).get("venues") or [{}])[0]
    location = venue.get("location") or {}
    prices = [p for p in ev.get("priceRanges") or [] if number(p.get("min"))]
    price = min(prices, key=lambda p: number(p["min"])) if prices else {}
    dates = ev.get("dates") or {}
    return event(NAME, f"{artist_id}:{ev['id']}", artist_id, "concert", ev["name"], ev.get("url"),
                 event_time=_when(ev), published_at=now(), payload={
                     "venue": venue.get("name"),
                     "city": (venue.get("city") or {}).get("name"),
                     "country": (venue.get("country") or {}).get("countryCode"),
                     "status": (dates.get("status") or {}).get("code"),
                     "local_date": (dates.get("start") or {}).get("localDate"),
                     "lat": number(location.get("latitude")), "lon": number(location.get("longitude")),
                     "price_min": number(price.get("min")), "price_max": number(price.get("max")),
                     "currency": price.get("currency"),
                 })


def _shows(a: dict) -> list[dict]:
    d = get(f"{API}/events.json", limiter=_limit, params={
        "apikey": config.TICKETMASTER_API_KEY, "keyword": a["name"],
        "classificationName": "music", "size": 200, "sort": "date,asc",
    }).json()
    rows = []
    for ev in (d.get("_embedded") or {}).get("events", []):
        names = {x["name"].casefold() for x in (ev.get("_embedded") or {}).get("attractions", [])}
        if a["name"].casefold() not in names:
            continue
        rows.append(to_event(ev, a["id"]))
    return rows


def fetch(artists: list[dict], since) -> list[dict]:
    if not config.TICKETMASTER_API_KEY:
        raise RuntimeError("TICKETMASTER_API_KEY is not set")
    return each(artists, _shows, warnings)
