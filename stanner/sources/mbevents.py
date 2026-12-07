from .. import db
from . import each, parse_date
from .musicbrainz import API, _get

NAME = "mbevents"
KINDS = {"Award ceremony": "award show", "Festival": "festival"}
warnings: list[str] = []


def _events(mbid: str) -> list[dict]:
    out, offset = [], 0
    while True:
        d = _get(f"{API}/event", {"artist": mbid, "limit": 100, "offset": offset, "fmt": "json"}).json()
        out += d["events"]
        offset += len(d["events"])
        if not d["events"] or offset >= d["event-count"]:
            return out


def _rows(artist: dict) -> list[dict]:
    return [{"source": NAME, "source_id": e["id"], "artist_id": artist["id"], "kind": KINDS[e["type"]],
             "title": e["name"][:300], "url": f"https://musicbrainz.org/event/{e['id']}",
             "happened_on": (when.date() if (when := parse_date((e.get("life-span") or {}).get("begin"))) else None)}
            for e in _events(artist["id"]) if e.get("type") in KINDS]


def fetch(artists: list[dict], since) -> list[dict]:
    return []


def settle():
    rows = each(db.query("SELECT id, name FROM artists ORDER BY 1"), _rows, warnings)
    db.store_activities(NAME, rows)
    print(f"[{NAME}] {len(rows)} award shows and festivals")
