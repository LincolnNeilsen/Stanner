import html
import re
from urllib.parse import unquote

from .. import db
from ..http import RateLimiter, get

NAME = "wikimedia"
SPARQL = "https://query.wikidata.org/sparql"
COMMONS = "https://commons.wikimedia.org/w/api.php"
REFRESH_AFTER_DAYS = 30
_limit = RateLimiter(1)
_TAGS = re.compile(r"<[^>]+>")


def _files(ids: list[str]) -> dict[str, str]:
    values = " ".join(f'"{i}"' for i in ids)
    query = f"SELECT ?mbid ?image WHERE {{ VALUES ?mbid {{ {values} }} ?item wdt:P434 ?mbid ; wdt:P18 ?image }}"
    found = get(SPARQL, params={"query": query, "format": "json"}, limiter=_limit).json()["results"]["bindings"]
    return {b["mbid"]["value"]: "File:" + unquote(b["image"]["value"].rsplit("/", 1)[1])
            for b in sorted(found, key=lambda b: b["image"]["value"], reverse=True)}


def _details(titles: list[str]) -> dict[str, dict]:
    found = get(COMMONS, limiter=_limit, params={
        "action": "query", "format": "json", "formatversion": 2, "titles": "|".join(titles), "prop": "imageinfo",
        "iiprop": "url|extmetadata", "iiurlwidth": 500,
        "iiextmetadatafilter": "Artist|LicenseShortName|LicenseUrl"}).json()["query"]
    asked = {n["to"]: n["from"] for n in found.get("normalized", [])}
    out = {}
    for page in found["pages"]:
        info = (page.get("imageinfo") or [{}])[0]
        meta = {k: v["value"] for k, v in info.get("extmetadata", {}).items()}
        if not info.get("thumburl") or not meta.get("LicenseShortName"):
            continue
        author = " ".join(html.unescape(_TAGS.sub("", meta.get("Artist", ""))).split())
        out[asked.get(page["title"], page["title"])] = {
            "url": info["thumburl"], "page": info["descriptionurl"], "author": author[:200] or None,
            "license": meta["LicenseShortName"], "license_url": meta.get("LicenseUrl")}
    return out


def fetch(artists: list[dict], since) -> list[dict]:
    return []


def settle():
    due = db.photos_due(REFRESH_AFTER_DAYS)
    shown = 0
    for start in range(0, len(due), 100):
        batch = due[start:start + 100]
        files = _files(batch)
        titles = sorted(set(files.values()))
        details = {}
        for at in range(0, len(titles), 25):
            details.update(_details(titles[at:at + 25]))
        found = {i: details.get(files.get(i)) for i in batch}
        db.store_photos(found)
        shown += sum(map(bool, found.values()))
    print(f"[{NAME}] looked up {len(due)} artists, {shown} with a photo")
