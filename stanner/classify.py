import re

_NOT_OFFICIAL_RX = re.compile(r"\b(behind( the scenes)?|making( film| of)?|reaction|reacts?|bts film|vlog|sketch)\b", re.I)
_ANNOUNCE_RX = re.compile(r"\b(Teaser|TEASER|Trailer|TRAILER|Highlight Medley|HIGHLIGHT MEDLEY|Concept Film|"
                          r"CONCEPT FILM|Coming Soon|COMING SOON|Spoiler|SPOILER|Schedule|SCHEDULE)\b")
_RELEASE_RX = re.compile(r"\b(m/?v|official (music )?video|official audio|lyric video|visualizer)\b", re.I)


def classify_video(title: str) -> str:
    t = title or ""
    if _NOT_OFFICIAL_RX.search(t):
        return "video"
    if _ANNOUNCE_RX.search(t):
        return "announcement"
    if _RELEASE_RX.search(t):
        return "release"
    return "video"
