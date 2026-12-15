from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from uuid import uuid4


class Status(StrEnum):
    READY = "Hazır"
    QUEUED = "Kuyrukta"
    RUNNING = "İndiriliyor"
    PROCESSING = "Dönüştürülüyor"
    DONE = "Tamamlandı"
    ERROR = "Hata"
    CANCELLED = "İptal edildi"
    SKIPPED = "Önceden indirildi"


ACTIVE = {Status.RUNNING, Status.PROCESSING}
TERMINAL = {Status.DONE, Status.ERROR, Status.CANCELLED, Status.SKIPPED}
MP3_QUALITIES = ("128", "192", "256", "320")
MP4_QUALITIES = ("360", "480", "720", "1080", "best")
QUALITY_LADDER = (144, 240, 360, 480, 720, 1080, 1440, 2160, 4320)
DEVICE_PROFILES = {
    'Genel MP3': '192',
    'Telefon / MP3 çalar': '128',
    'Araç multimedya': '192',
    'Yüksek kaliteli ses': '320',
}


def video_quality(fmt: dict) -> int:
    """Nominal quality (1080 for "1080p") of a format, or 0 when it has no video.

    Like YouTube's own labels, this is the smallest 16:9 box holding the frame
    in either orientation: 1080x1920 Shorts and 1920x800 films are both 1080p.
    """
    if not fmt.get("height") or fmt.get("vcodec") == "none":
        return 0
    short, long = sorted((int(fmt.get("width") or 0), int(fmt["height"])))
    if not short:
        short, long = long, 0
    for quality in QUALITY_LADDER:
        # Encoders round dimensions, e.g. 854x480.
        if short <= quality * 1.02 and long <= quality * 16 / 9 * 1.02:
            return quality
    return short


@dataclass
class DownloadOptions:
    format: str = "MP3"
    quality: str = "192"
    folder: str = field(default_factory=lambda: str(Path.home() / "Downloads" / "KecLoad"))
    organize: bool = True
    playlist_folder: bool = True
    skip_duplicates: bool = True
    compatible: bool = False
    device: bool = False
    device_profile: str = 'Genel MP3'
    artist_folders: bool = True
    category: str = ""
    template: str = "{title} - {artist}"
    clean_music_names: bool = True
    retries: int = 3

    def validate(self):
        if self.format not in ("MP3", "MP4"):
            raise ValueError("MP3 veya MP4 formatını seçin.")
        choices = MP3_QUALITIES if self.format == "MP3" else MP4_QUALITIES
        if self.quality not in choices:
            raise ValueError("Seçilen kalite bu format için geçerli değil.")
        if self.device and self.format != "MP3":
            raise ValueError("SD kart profili MP3 formatı kullanır.")
        if self.device_profile not in DEVICE_PROFILES:
            raise ValueError('Geçerli bir cihaz profili seçin.')
        if not self.folder.strip():
            raise ValueError("Bir kayıt klasörü seçin.")
        if not 0 <= self.retries <= 10:
            raise ValueError("Tekrar deneme sayısı 0–10 arasında olmalı.")
        # Only a small, explicit template language; never evaluate expressions.
        from string import Formatter
        try:
            fields = list(Formatter().parse(self.template))
        except ValueError as exc:
            raise ValueError("Dosya adı şablonu geçersiz.") from exc
        for _, name, spec, conversion in fields:
            if name is not None and (name not in {"artist", "title", "id"} or spec or conversion):
                raise ValueError("Şablonda yalnızca {artist}, {title}, {id} kullanılabilir.")
        if "{title}" not in self.template:
            raise ValueError("Dosya adı şablonu {title} içermeli.")


@dataclass
class Media:
    id: str
    url: str
    title: str
    channel: str = ""
    duration: float | None = None
    thumbnail: str = ""
    artist: str = ""
    album: str = ""
    year: str = ""
    playlist: str = ""
    index: int = 0
    heights: list[int] = field(default_factory=list)
    formats: list[dict] = field(default_factory=list)
    estimated_size: int = 0
    full: bool = False
    track: str = ""
    metadata_edited: bool = False

    @classmethod
    def from_info(cls, info: dict, playlist="", index=0):
        video_id = str(info["id"])
        formats = [{k: f.get(k) for k in
                    ("format_id", "ext", "width", "height", "abr", "filesize", "filesize_approx", "vcodec", "acodec")}
                   for f in info.get("formats", [])]
        return cls(
            id=video_id, url=f"https://www.youtube.com/watch?v={video_id}",
            title=info.get("title") or video_id, channel=info.get("channel") or info.get("uploader") or "",
            duration=info.get("duration"), thumbnail=info.get("thumbnail") or "",
            artist=info.get("artist") or ", ".join(info.get("artists") or []) or "", album=info.get("album") or "",
            track=info.get("track") or "",
            year=str(info.get("release_year") or ""), playlist=playlist, index=index,
            heights=sorted({video_quality(f) for f in formats} - {0}),
            formats=formats, full=bool(formats),
            estimated_size=int(info.get("filesize") or info.get("filesize_approx") or 0))


@dataclass
class Job:
    media: Media
    options: DownloadOptions
    source: Media | None = None  # As analyzed, before music-name cleanup.
    uid: str = field(default_factory=lambda: uuid4().hex)
    selected: bool = True
    status: Status = Status.READY
    progress: float = 0
    downloaded: int = 0
    total: int = 0
    speed: float = 0
    eta: float | None = None
    filename: str = ""
    error: str = ""
    warning: str = ""

    def snapshot(self):
        result = {key: value for key, value in vars(self).items() if key not in {"media", "options", "source"}}
        result["media"] = {key: value for key, value in vars(self.media).items() if key != "formats"}
        result["options"] = dict(vars(self.options))
        return result
