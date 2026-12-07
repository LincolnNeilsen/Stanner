import os
import tomllib
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
CACHE_DIR = DATA_DIR / "cache"
FOLLOWS_FILE = ROOT / "config" / "follows.toml"

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://stanner:stanner-local@localhost:5432/stanner")



def api_key(name: str) -> str:
    value = os.getenv(name, "").strip()
    return "" if value.startswith("your-") else value


YOUTUBE_API_KEY = api_key("YOUTUBE_API_KEY")
TICKETMASTER_API_KEY = api_key("TICKETMASTER_API_KEY")
SETLIST_FM_API_KEY = api_key("SETLIST_FM_API_KEY")
JAMBASE_API_KEY = api_key("JAMBASE_API_KEY")
JAMBASE_MONTHLY_CAP = int(os.getenv("JAMBASE_MONTHLY_CAP") or 900)
USER_AGENT = os.getenv("MUSICBRAINZ_USER_AGENT", "").strip() or "Stanner/0.1 (https://github.com/LincolnNeilsen/Stanner)"

OVERLAP_DAYS = 1
MAX_ARTISTS = int(os.getenv("MAX_ARTISTS", "600"))
MAX_DEPTH = 6


def load_follows() -> dict:
    if not FOLLOWS_FILE.exists():
        return {"follow": [], "overrides": {}}
    data = tomllib.loads(FOLLOWS_FILE.read_text(encoding="utf-8"))
    follow, overrides = [], {}
    for a in data.get("artist", []):
        mbid = a["mbid"].strip()
        if a.get("follow", True):
            follow.append(mbid)
        overrides[mbid] = {k: v for k, v in a.items() if k not in ("mbid", "follow")}
    return {"follow": follow, "overrides": overrides}
