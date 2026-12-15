"""Strict YouTube URL validation, normalization and stable deduplication."""
import re
from urllib.parse import parse_qs, urlsplit

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
PLAYLIST_ID = re.compile(r"^[A-Za-z0-9_-]{10,150}$")
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}


def normalize_url(value: str, allow_playlist=True) -> str:
    value = value.strip()
    if value.startswith(("youtube.com/", "www.youtube.com/", "youtu.be/", "music.youtube.com/", "m.youtube.com/")):
        value = "https://" + value
    try:
        p = urlsplit(value)
        if p.scheme not in {"http", "https"} or p.hostname not in HOSTS or p.username or p.password or p.port not in {None, 80, 443}:
            raise ValueError
        query = parse_qs(p.query)
        if p.path.rstrip("/") == "/playlist" and allow_playlist:
            pid = query.get("list", [""])[0]
            if PLAYLIST_ID.fullmatch(pid):
                return "https://www.youtube.com/playlist?list=" + pid
        if p.hostname in {"youtu.be", "www.youtu.be"}:
            vid = p.path.strip("/")
        elif p.path == "/watch":
            vid = query.get("v", [""])[0]
        elif re.fullmatch(r"/(shorts|live|embed)/[^/]+/?", p.path):
            vid = p.path.strip("/").split("/")[1]
        else:
            raise ValueError
        if VIDEO_ID.fullmatch(vid):
            return "https://www.youtube.com/watch?v=" + vid
    except (ValueError, TypeError):
        pass
    raise ValueError("Geçerli bir YouTube video veya oynatma listesi bağlantısı girin.")


def parse_urls(text: str):
    valid, invalid, seen = [], [], set()
    for value in re.split(r"[\s,;]+", text.strip()):
        if not value or value.startswith("#"):
            continue
        try:
            url = normalize_url(value)
            if url not in seen:
                valid.append(url)
                seen.add(url)
        except ValueError:
            invalid.append(value)
    return valid, invalid


def remove_completed_urls(text: str, completed: set[str]) -> str:
    """Remove only completed canonical links, preserving newly entered URLs."""
    changed = False
    def remove(match):
        nonlocal changed
        try:
            if normalize_url(match.group()) in completed:
                changed = True
                return ''
        except ValueError:
            pass
        return match.group()
    result = re.sub(r'[^\s,;]+', remove, text)
    if not changed:
        return text
    return '\n'.join(line.strip(' ,;\t') for line in result.splitlines() if line.strip(' ,;\t')).strip()
