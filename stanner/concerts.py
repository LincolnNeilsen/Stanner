import math
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone

PREFERENCE = ("ticketmaster", "jambase", "setlistfm")
KM_PER_POINT, DAYS_PER_POINT, PRICE_PER_POINT = 50, 365, 100


def _norm(text) -> str:
    return "".join(c for c in str(text or "").casefold() if c.isalnum())


def _when(row: dict) -> datetime:
    return row["event_time"] or row["published_at"]


def _preference(row: dict) -> int:
    return PREFERENCE.index(row["source"]) if row["source"] in PREFERENCE else len(PREFERENCE)


def merge(rows: list[dict]) -> list[dict]:
    kept, index = [], {}
    for row in sorted(rows, key=_preference):
        payload = row["payload"]
        date = payload.get("local_date") or _when(row).date().isoformat()
        keys = [(row["artist_id"], date, field, _norm(payload.get(field)))
                for field in ("venue", "city") if _norm(payload.get(field))]
        match = next((g for k in keys for g in index.get(k, []) if row["source"] not in g["sources"]), None)
        if match is None:
            match = {"row": {**row, "payload": dict(payload), "also": []}, "sources": {row["source"]}}
            kept.append(match)
        else:
            match["sources"].add(row["source"])
            match["row"]["also"].append({"source": row["source"], "url": row["url"]})
            for field, value in payload.items():
                if match["row"]["payload"].get(field) is None:
                    match["row"]["payload"][field] = value
        for k in keys:
            index.setdefault(k, []).append(match)
    return sorted((g["row"] for g in kept), key=lambda r: (_when(r), r["source"], r["source_id"]))


def _km(a: tuple, b: tuple) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def rank(rows: list[dict], home: tuple | None, now: datetime) -> list[dict]:
    prices = [r["payload"] for r in rows if r["payload"].get("price_min") is not None]
    currency = Counter(p.get("currency") for p in prices).most_common(1)[0][0] if prices else None
    distance, wait, price = [], [], []
    for r in rows:
        p = r["payload"]
        here = (p.get("lat"), p.get("lon"))
        km = _km(home, here) if home and None not in here else None
        r["km"] = None if km is None else round(km)
        distance.append(None if km is None else km / KM_PER_POINT)
        wait.append(max((_when(r) - now).total_seconds(), 0) / 86400 / DAYS_PER_POINT)
        known = p.get("price_min") is not None and p.get("currency") == currency
        price.append(p["price_min"] / PRICE_PER_POINT if known else None)
    scores = [0.0] * len(rows)
    for term in (distance, wait, price):
        values = [v for v in term if v is not None]
        neutral = statistics.median(values) if values else 0
        scores = [s + (neutral if v is None else v) for s, v in zip(scores, term)]
    order = sorted(range(len(rows)),
                   key=lambda i: (rows[i]["payload"].get("status") == "cancelled", scores[i], _when(rows[i])))
    for position, i in enumerate(order):
        rows[i]["best"] = position
    return rows


def _escape(text) -> str:
    return (str(text).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r", "").replace("\n", "\\n"))


def _fold(line: str) -> str:
    parts, part, size = [], "", 0
    for char in line:
        width = len(char.encode())
        if size + width > 73:
            parts.append(part)
            part, size = "", 0
        part, size = part + char, size + width
    return "\r\n ".join(parts + [part])


def ics(rows: list[dict], names: dict, now: datetime) -> str:
    stamp = "%Y%m%dT%H%M%SZ"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Stanner//Concerts//EN", "CALSCALE:GREGORIAN"]
    for r in rows:
        if not r["event_time"]:
            continue
        p, when = r["payload"], r["event_time"].astimezone(timezone.utc)
        artist = names.get(r["artist_id"])
        title = f"{artist}: {r['title']}" if artist and artist.casefold() not in r["title"].casefold() else r["title"]
        lines += ["BEGIN:VEVENT", f"UID:{_escape(r['source'])}-{_escape(r['source_id'])}@stanner",
                  f"DTSTAMP:{now.strftime(stamp)}"]
        if when == when.replace(hour=0, minute=0, second=0, microsecond=0):
            lines += [f"DTSTART;VALUE=DATE:{when:%Y%m%d}", f"DTEND;VALUE=DATE:{when + timedelta(days=1):%Y%m%d}"]
        else:
            lines += [f"DTSTART:{when.strftime(stamp)}", "DURATION:PT3H"]
        lines.append(f"SUMMARY:{_escape(title)}")
        place = ", ".join(str(p[k]) for k in ("venue", "city", "country") if p.get(k))
        if place:
            lines.append(f"LOCATION:{_escape(place)}")
        url = "".join(str(r["url"] or "").split())
        notes = [url] if url else []
        if "jambase" in [r["source"], *(a["source"] for a in r.get("also", []))]:
            notes.append("Concert data by JamBase: https://www.jambase.com")
        if url:
            lines.append(f"URL:{url}")
        if notes:
            lines.append(f"DESCRIPTION:{_escape(chr(10).join(notes))}")
        if p.get("status") == "cancelled":
            lines.append("STATUS:CANCELLED")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)
