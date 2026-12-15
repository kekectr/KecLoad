"""Conservative cleanup of music titles; explicit metadata takes precedence."""
from dataclasses import replace
import re
import unicodedata


def _is_promotion(text):
    folded = unicodedata.normalize('NFKD', text.casefold()).encode('ascii', 'ignore').decode()
    words = re.findall(r'[a-z0-9]+', folded)
    return bool(words) and all(word in {
        'official', 'music', 'video', 'audio', 'lyric', 'lyrics', 'resmi', 'klip',
        'orijinal', 'hd', 'hq', '4k', '8k', '1080p', '720p', '2160p', 'full',
    } for word in words)


def clean_title(value):
    value = re.sub(r'\s+', ' ', value).strip()
    value = re.sub(r'\(([^()]*)\)|\[([^\[\]]*)\]',
                   lambda match: '' if _is_promotion(match.group(1) or match.group(2)) else match.group(), value)
    pieces = re.split(r'\s+[-–—|]\s+', value)
    while len(pieces) > 1 and _is_promotion(pieces[-1]):
        pieces.pop()
    value = ' - '.join(pieces)
    value = re.sub(r'\s+(?:HD|HQ|4K|8K|1080p|720p)\s*$', '', value, flags=re.I)
    return re.sub(r'\s+', ' ', value).strip(' -–—|')


def music_metadata(media):
    if media.metadata_edited:
        return media
    title = clean_title(media.track or media.title)
    artist = clean_title(media.artist) if media.artist else ''
    pieces = re.split(r'\s+[-–—|]\s+', title, maxsplit=1)
    if len(pieces) == 2:
        left, right = pieces
        if artist:
            if left.casefold() == artist.casefold():
                title = right
            elif right.casefold() == artist.casefold():
                title = left
        elif not media.track and left and right and not _is_promotion(left):
            artist, title = left, right
    return replace(media, title=title or media.title, artist=artist)
