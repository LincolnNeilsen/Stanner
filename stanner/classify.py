"""Type rules.

Types come from the *source*:
  release / announcement  only official sources (MusicBrainz, the artist's own YouTube channel)
  concert                 only concert sources (setlist.fm, Ticketmaster)
"""

import re

_NOT_OFFICIAL_RX = re.compile(r"\b(behind( the scenes)?|making( film| of)?|reaction|reacts?|bts film|vlog|sketch)\b", re.I)
# Official uploads title-case or capitalize these ("MV Teaser", "SEASON'S GREETINGS TRAILER");
# lowercase use is conversational ("thought this was a movie trailer").
_ANNOUNCE_RX = re.compile(r"\b(Teaser|TEASER|Trailer|TRAILER|Highlight Medley|HIGHLIGHT MEDLEY|Concept Film|"
                          r"CONCEPT FILM|Coming Soon|COMING SOON|Spoiler|SPOILER|Schedule|SCHEDULE)\b")
_RELEASE_RX = re.compile(r"\b(m/?v|official (music )?video|official audio|lyric video|visualizer)\b", re.I)


def classify_video(title: str) -> str:
    """Official YouTube uploads: teasers are announcements, MVs/official audio are releases.

    Teasers are checked first so "MV Teaser" is an announcement, not a release.
    """
    t = title or ""
    if _NOT_OFFICIAL_RX.search(t):
        return "video"
    if _ANNOUNCE_RX.search(t):
        return "announcement"
    if _RELEASE_RX.search(t):
        return "release"
    return "video"
