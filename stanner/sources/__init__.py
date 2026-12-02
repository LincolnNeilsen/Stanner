import logging
from datetime import datetime

import requests

from ..http import redact
from ..log import reason

MAX_FAILURES_IN_A_ROW = 5
log = logging.getLogger(__name__)


def describe(error: Exception) -> str:
    return redact(f"{type(error).__name__}: {error}")[:300]


def each(artists: list[dict], fetch_one, warnings: list[str]) -> list[dict]:
    rows, failed, streak, tried = [], [], 0, 0
    for a in artists:
        tried += 1
        try:
            rows += fetch_one(a)
            streak = 0
        except Exception as e:
            name = a.get("name") or a["id"]
            log.warning("%s: failed for %s (%s): %s", fetch_one.__module__.rsplit(".", 1)[-1], name, a["id"],
                        reason(e), exc_info=not isinstance(e, requests.RequestException))
            failed.append((name, describe(e)))
            streak += 1
            if streak == MAX_FAILURES_IN_A_ROW:
                break
    if failed:
        summary = (f"{len(failed)} of {len(artists)} artists failed ({', '.join(n for n, _ in failed[:10])}); "
                   f"first error: {failed[0][1]}")
        if tried < len(artists):
            summary += f"; stopped after {streak} failures in a row, {len(artists) - tried} not tried"
        if len(failed) == tried:
            raise RuntimeError(summary)
        warnings.append(summary)
    return rows


def number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def event(source, source_id, artist_id, type_, title, url, *, published_at=None, event_time=None,
          payload=None) -> dict:
    from ..db import dumps, now

    return {
        "source": source,
        "source_id": str(source_id),
        "artist_id": artist_id,
        "type": type_,
        "title": (title or "")[:1000],
        "url": url,
        "event_time": event_time,
        "published_at": published_at,
        "ingested_at": now(),
        "payload": dumps(payload or {}),
    }


def parse_date(s: str | None) -> datetime | None:
    from datetime import timezone

    if not s:
        return None
    parts = (s.split("-") + ["01", "01"])[:3]
    try:
        return datetime(int(parts[0]), int(parts[1] or 1), int(parts[2] or 1), tzinfo=timezone.utc)
    except ValueError:
        return None
