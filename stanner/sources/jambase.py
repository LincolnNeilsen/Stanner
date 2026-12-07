import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from .. import config, db
from ..http import RateLimiter, get
from ..log import reason
from . import describe, event, number

NAME = "jambase"
METERED = True
API = "https://api.data.jambase.com/v3"
REFRESH = timedelta(days=7)
WINDOW = timedelta(days=31)
_limit = RateLimiter(1.1)
_UNKNOWN = {"identifier_invalid", "no_lookup_results"}
_seen: dict[str, list[str]] = {}
_direct: list[str] = []
warnings: list[str] = []
log = logging.getLogger(__name__)


def _when(text: str | None, zone: str | None) -> datetime | None:
    if not text:
        return None
    when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if when.tzinfo:
        return when
    if "T" in text and zone:
        try:
            return when.replace(tzinfo=ZoneInfo(zone))
        except (KeyError, ValueError):
            pass
    return when.replace(tzinfo=timezone.utc)


def _code(value):
    return value.get("identifier") or value.get("name") if isinstance(value, dict) else value


def _price(offers: list) -> dict:
    found = []
    for offer in offers:
        spec = offer.get("priceSpecification") or {}
        low = number(spec.get("minPrice") or spec.get("price"))
        if low:
            found.append((low, number(spec.get("maxPrice") or spec.get("price")), spec.get("priceCurrency")))
    if not found:
        return {}
    low, high, currency = min(found, key=lambda f: f[0])
    return {"price_min": low, "price_max": high, "currency": currency}


def to_event(ev: dict, artist_id: str) -> dict:
    venue = ev.get("location") or {}
    address = venue.get("address") or {}
    geo = venue.get("geo") or {}
    offers = ev.get("offers") or []
    ticket = next((o["url"] for o in offers if o.get("url")), None)
    return event(NAME, f"{artist_id}:{ev['identifier']}", artist_id, "concert", ev["name"], ticket or ev.get("url"),
                 event_time=_when(ev.get("startDate"), address.get("x-timezone")), published_at=db.now(), payload={
                     "venue": venue.get("name"), "city": address.get("addressLocality"),
                     "country": _code(address.get("addressCountry")),
                     "status": ev.get("eventStatus"),
                     "local_date": (ev.get("startDate") or "")[:10] or None,
                     "lat": number(geo.get("latitude")), "lon": number(geo.get("longitude")), **_price(offers)})


def _upcoming(mbid: str) -> list[dict]:
    try:
        r = get(f"{API}/artists/id/musicbrainz:{mbid}", params={"expandUpcomingEvents": "true"},
                headers={"Authorization": f"Bearer {config.JAMBASE_API_KEY}", "Accept": "application/json"},
                limiter=_limit, retries=0)
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code in (400, 404):
            try:
                codes = {x.get("code") for x in e.response.json().get("errors", [])}
            except ValueError:
                codes = set()
            if codes & _UNKNOWN:
                return []
        raise
    return r.json()["artist"].get("events") or []


def _calls_in_window() -> int:
    return db.query("SELECT COUNT(*) AS n FROM api_calls WHERE source = %(s)s AND called_at > %(t)s",
                    {"s": NAME, "t": db.now() - WINDOW})[0]["n"]


def fetch(artists: list[dict], since) -> list[dict]:
    if not config.JAMBASE_API_KEY:
        raise RuntimeError("JAMBASE_API_KEY is not set")
    _seen.clear()
    _direct[:] = [a["id"] for a in artists if a["depth"] == 0]
    checked = {r["artist_id"]: r["last"] for r in db.query(
        "SELECT artist_id, MAX(called_at) AS last FROM api_calls WHERE source = %(s)s AND ok GROUP BY artist_id",
        {"s": NAME})}
    never = datetime.min.replace(tzinfo=timezone.utc)
    due = sorted((i for i in _direct if checked.get(i, never) < db.now() - REFRESH),
                 key=lambda i: checked.get(i, never))
    room = max(config.JAMBASE_MONTHLY_CAP - _calls_in_window(), 0)
    if len(due) > room:
        warnings.append(f"call cap of {config.JAMBASE_MONTHLY_CAP} per 31 days reached; "
                        f"{len(due) - room} artists not refreshed")
    rows, failed = [], []
    for mbid in due[:room]:
        db.query("INSERT INTO api_calls (source, artist_id) VALUES (%(s)s, %(a)s) RETURNING artist_id",
                 {"s": NAME, "a": mbid})
        try:
            found = [to_event(ev, mbid) for ev in _upcoming(mbid)]
        except (requests.RequestException, KeyError, ValueError) as e:
            failed.append(e)
            log.warning("jambase: failed for artist %s: %s", mbid, reason(e),
                        exc_info=not isinstance(e, requests.RequestException))
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status in (401, 403, 429):
                break
            continue
        rows += found
        _seen[mbid] = [r["source_id"] for r in found]
    if failed:
        untried = len(due[:room]) - len(_seen) - len(failed)
        summary = f"{len(failed)} artists failed; first error: {describe(failed[0])}"
        if untried:
            summary += f"; stopped early, {untried} not tried"
        if not _seen:
            raise RuntimeError(summary)
        warnings.append(summary)
    return rows


def settle():
    with db.connect() as c, c.transaction():
        c.execute("DELETE FROM events WHERE source = %s AND event_time >= now() AND NOT artist_id = ANY(%s::text[])",
                  [NAME, _direct])
        for mbid, ids in _seen.items():
            c.execute("DELETE FROM events WHERE source = %s AND artist_id = %s AND event_time >= now() "
                      "AND NOT source_id = ANY(%s::text[])", [NAME, mbid, ids])
            c.execute("UPDATE api_calls SET ok = true WHERE source = %s AND artist_id = %s "
                      "AND called_at > now() - interval '1 hour'", [NAME, mbid])
