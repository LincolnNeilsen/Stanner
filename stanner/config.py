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

# In Docker, compose.yaml sets this to the `db` service.
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://stanner:stanner-local@localhost:5432/stanner")

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "")
TICKETMASTER_API_KEY = os.getenv("TICKETMASTER_API_KEY", "")
SETLIST_FM_API_KEY = os.getenv("SETLIST_FM_API_KEY", "")
USER_AGENT = os.getenv(
    "MUSICBRAINZ_USER_AGENT", "Stanner/0.1 (https://github.com/LincolnNeilsen/Stanner)"
)

# Overlap applied to every watermark so late-arriving items are re-seen (dedupe makes this safe).
OVERLAP_DAYS = 1
# Safety cap on the MusicBrainz tree walk.
MAX_ARTISTS = int(os.getenv("MAX_ARTISTS", "600"))
MAX_DEPTH = 6


def load_follows() -> dict:
    """Returns {"follow": [mbid...], "overrides": {mbid: {...}}} from config/follows.toml."""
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
