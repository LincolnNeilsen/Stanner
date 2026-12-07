import re

from .. import db
from ..http import RateLimiter, get
from . import parse_date

NAME = "wikidata"
SPARQL = "https://query.wikidata.org/sparql"
ENTITY = "https://www.wikidata.org/wiki/"
_limit = RateLimiter(1)
_UNNAMED = re.compile(r"Q\d+")
warnings: list[str] = []


def _awards(ids: list[str]) -> list[dict]:
    values = " ".join(f'"{i}"' for i in ids)
    query = f"""SELECT ?mbid ?item ?itemLabel ?time WHERE {{
      VALUES ?mbid {{ {values} }} ?artist wdt:P434 ?mbid ; p:P166 ?award . ?award ps:P166 ?item .
      OPTIONAL {{ ?award pq:P585 ?time }}
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en" }} }}"""
    found = get(SPARQL, params={"query": query, "format": "json"}, limiter=_limit).json()["results"]["bindings"]
    rows = {}
    for b in found:
        qid, title, time = b["item"]["value"].rsplit("/", 1)[1], b["itemLabel"]["value"], b.get("time", {}).get("value")
        when = parse_date(time[:10]) if time else None
        if _UNNAMED.fullmatch(title):
            continue
        key = (b["mbid"]["value"], f"{qid}:{when.date() if when else ''}")
        rows[key] = {"source": NAME, "source_id": key[1], "artist_id": key[0], "kind": "award",
                     "title": title[:300], "url": ENTITY + qid, "happened_on": when.date() if when else None}
    return list(rows.values())


def fetch(artists: list[dict], since) -> list[dict]:
    return []


def settle():
    ids = [r["id"] for r in db.query("SELECT id, name FROM artists ORDER BY 1")]
    rows = [row for start in range(0, len(ids), 100) for row in _awards(ids[start:start + 100])]
    db.store_activities(NAME, rows)
    print(f"[{NAME}] {len(rows)} awards")
