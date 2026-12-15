from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import unicodedata

RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)


def safe_name(value: str, simple=False, limit=95) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value))
    if simple:
        value = value.translate(str.maketrans("ıİşŞğĞüÜöÖçÇ", "iIsSgGuUoOcC"))
        value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
        value = re.sub(r"[^a-zA-Z0-9 _.-]", "", value)
    value = re.sub(r"\s+", " ", value).strip(" .")[:limit].rstrip(" .") or "Adsız"
    if RESERVED.match(value):
        value = "_" + value
    return value


def destination(media, options) -> tuple[Path, str]:
    options.validate()
    if options.format == 'MP3' and options.clean_music_names:
        from .music import music_metadata
        media = music_metadata(media)
    folder = Path(options.folder).expanduser().resolve()
    if options.organize:
        folder /= options.format
    if media.playlist and options.playlist_folder:
        folder /= "Oynatma Listeleri"
        folder /= safe_name(media.playlist, options.device, 55)
    if options.device:
        if options.category.strip():
            folder /= safe_name(options.category, True, 35)
        if options.artist_folders:
            folder /= safe_name(media.artist or media.channel or "Bilinmeyen Sanatçı", True, 45)
    if options.format == "MP3":
        artist = media.artist or media.channel
        name = options.template.format(artist=artist, title=media.title, id=media.id).strip(" -")
    else:
        name = media.title
    name = safe_name(name, options.device, 80)
    # Stable media ID prevents two different videos with identical titles colliding.
    if options.format != 'MP3' or not options.clean_music_names:
        name += f" [{safe_name(media.id, limit=20)}]"
    if len(str(folder / (name + ".mp4"))) > 235 and os.name == "nt":
        raise ValueError("Kayıt yolu çok uzun. Daha kısa bir ana klasör seçin.")
    return folder, name


def prepare_folder(folder: Path, estimate=0, factor=3):
    folder.mkdir(parents=True, exist_ok=True)
    # A private write probe; never touch existing user files.
    import tempfile
    with tempfile.NamedTemporaryFile(prefix=".kecload-check-", dir=folder):
        pass
    free = shutil.disk_usage(folder).free
    required = max(64 * 1024 * 1024, int(estimate * factor))
    if free < required:
        raise OSError(28, "İndirme ve dönüştürme için yeterli boş alan yok.")


def publish_file(source: Path, folder: Path, name: str, extension: str) -> Path:
    """Copy privately on destination volume, then publish without replacement."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix=".kecload-publish-", dir=folder) as temporary:
        staging = Path(temporary) / ("ready." + extension)
        shutil.copyfile(source, staging)
        return publish_staged(staging, folder, name, extension)


def publish_staged(staging: Path, folder: Path, name: str, extension: str) -> Path:
    """Publish a complete file already staged on the destination volume."""
    for number in range(1, 10000):
        suffix = "" if number == 1 else f" ({number})"
        target = folder / f"{name}{suffix}.{extension}"
        try:
            if os.name == "nt":
                # Windows MoveFile refuses replacement, including on FAT/exFAT.
                staging.rename(target)
            else:
                os.link(staging, target)
            return target
        except FileExistsError:
            continue
    raise FileExistsError("Aynı adlı çok fazla dosya var.")


def human_bytes(value):
    if value is None:
        return "—"
    value = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024


def duration_text(seconds):
    if seconds is None:
        return "Süre bilinmiyor"
    seconds = max(0, int(seconds))
    h, r = divmod(seconds, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"
