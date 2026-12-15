"""Worker-side yt-dlp integration. No Tk imports and no UI calls."""
from __future__ import annotations

from dataclasses import asdict
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import urlopen

from .files import destination, prepare_folder
from .models import DownloadOptions, Media, video_quality
from .urls import normalize_url, VIDEO_ID

log = logging.getLogger(__name__)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def tools_status():
    return {name: shutil.which(name) for name in ("ffmpeg", "ffprobe", "deno", "node")}


def base_options(retries=3):
    runtimes = {}
    for name in ("deno", "node"):
        path = shutil.which(name)
        if path:
            runtimes[name] = {"path": path}
    return {"quiet": True, "no_warnings": True, "logger": log,
            "socket_timeout": 20, "retries": retries, "fragment_retries": retries,
            "extractor_retries": retries, "js_runtimes": runtimes,
            "remote_components": set(), "cachedir": False}


def is_live(info):
    # Unprocessed extractor results only carry live_status, not is_live.
    return bool(info.get("is_live")) or info.get("live_status") in {"is_live", "is_upcoming"}


def analyze(url: str, emit):
    from yt_dlp import YoutubeDL
    url = normalize_url(url)
    playlist = "/playlist?" in url
    opts = base_options()
    opts.update({"extract_flat": "in_playlist" if playlist else False,
                 "noplaylist": not playlist, "ignoreerrors": True if playlist else False,
                 "lazy_playlist": True})
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not info:
            raise ValueError("Video veya oynatma listesi okunamadı.")
        if info.get("_type") in {"playlist", "multi_video"}:
            title = info.get("title") or "Oynatma Listesi"
            emit({"type": "playlist", "title": title, "count": info.get("playlist_count")})
            count = 0
            skipped = 0
            for i, entry in enumerate(info.get("entries") or [], 1):
                if not entry or not VIDEO_ID.fullmatch(str(entry.get("id", ""))):
                    skipped += 1
                    continue
                if entry.get("availability") in {"private", "premium_only", "subscriber_only", "needs_auth"}:
                    skipped += 1
                    continue
                if is_live(entry):
                    skipped += 1
                    continue
                media = Media.from_info(entry, title, i)
                emit({"type": "media", "media": asdict(media)})
                count += 1
            emit({"type": "analysis_done", "count": count, "skipped": skipped, "title": title})
        else:
            if is_live(info):
                raise ValueError("Canlı yayın yerine tamamlanmış bir video seçin.")
            emit({"type": "media", "media": asdict(Media.from_info(info))})
            emit({"type": "analysis_done", "count": 1, "skipped": 0})


def matches_quality(fmt, options):
    return fmt.get("vcodec") != "none" and (options.quality == "best" or video_quality(fmt) == int(options.quality))


def format_selector(options: DownloadOptions, formats=()):
    """Select the requested quality; known formats resolve it to exact frame sizes."""
    options.validate()
    if options.format == "MP3":
        return "bestaudio/best"
    filters = [""]
    if options.quality != "best":
        sizes = {(int(f.get("width") or 0), int(f["height"])) for f in formats
                 if f.get("height") and matches_quality(f, options)}
        filters = [(f"[width={width}]" if width else "") + f"[height={height}]"
                   for width, height in sorted(sizes, key=lambda size: (size[0] * size[1], size), reverse=True)
                   ] or [f"[height={int(options.quality)}]"]
    # Every branch has an audio stream. The requested quality or a clear error.
    return "/".join([f"bestvideo{size}+bestaudio" for size in filters]
                    + [f"best{size}[vcodec!=none][acodec!=none]" for size in filters])


def source_size(formats, options, duration=None):
    """Estimated download size of the streams yt-dlp picks from its sorted formats."""
    def size(fmt):
        return fmt.get("filesize") or fmt.get("filesize_approx") or (fmt.get("tbr") or 0) * 125 * (duration or 0)

    def best(candidates):
        return next(iter([size(f) for f in candidates][::-1]), None)

    audio = best(f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none"))
    if options.format == "MP3":
        if audio is not None:
            return int(audio)
        return int(best(f for f in formats if f.get("acodec") != "none") or 0)
    wanted = [f for f in formats if matches_quality(f, options)]
    video = best(f for f in wanted if f.get("acodec") == "none")
    if video is not None and audio is not None:
        return int(video + audio)
    return int(best(f for f in wanted if f.get("acodec") != "none") or 0)


def download_options(options: DownloadOptions, work: Path, progress):
    opts = base_options(options.retries)
    opts.update({"format": format_selector(options), "noplaylist": True,
                 "outtmpl": str(work / "source.%(ext)s"), "windowsfilenames": True,
                 "overwrites": False, "continuedl": True, "nopart": False,
                 "progress_hooks": [progress], "concurrent_fragment_downloads": 1})
    # Conversion is owned by KecLoad so cancellation can kill its full process tree.
    if options.format == "MP4":
        opts["merge_output_format"] = "mkv"
    return opts


def probe(path: Path):
    result = subprocess.run([shutil.which("ffprobe") or "ffprobe", "-v", "error", "-show_entries",
                             "stream=codec_type,codec_name,height:format=duration", "-of", "json", str(path)],
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                            creationflags=NO_WINDOW, timeout=60, check=True)
    return json.loads(result.stdout)


def cover_bytes(url):
    # Thumbnails are the only optional network request outside yt-dlp.
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or not (p.hostname == "i.ytimg.com" or p.hostname.endswith(".ytimg.com")):
        return None
    with urlopen(url, timeout=10) as response:
        end = urlsplit(response.url)
        if end.scheme != "https" or not end.hostname or not end.hostname.endswith(".ytimg.com"):
            return None
        data = response.read(5 * 1024 * 1024 + 1)
        if len(data) > 5 * 1024 * 1024:
            return None
    from PIL import Image
    import io
    image = Image.open(io.BytesIO(data))
    image.thumbnail((900, 900))
    output = io.BytesIO()
    image.convert("RGB").save(output, format="JPEG", quality=88)
    return output.getvalue()


def write_tags(path: Path, media: Media, cover=None):
    from mutagen.id3 import ID3, ID3NoHeaderError, TIT2, TPE1, TALB, TDRC, APIC
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    for cls, value in ((TIT2, media.title), (TPE1, media.artist or media.channel),
                       (TALB, media.album), (TDRC, media.year)):
        if value:
            tags.add(cls(encoding=3, text=value))
        else:
            tags.delall(cls.__name__)
    if cover:
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover))
    # Car stereos and Windows read ID3v2.3 TYER, not the v2.4 TDRC frame.
    tags.update_to_v23()
    tags.save(path, v2_version=3)


def download(payload: dict, emit):
    from yt_dlp import YoutubeDL
    media = Media(**payload["media"])
    options = DownloadOptions(**payload["options"])
    options.validate()
    if options.format == 'MP3' and options.clean_music_names:
        from .music import music_metadata
        media = music_metadata(media)
    normalize_url(media.url, allow_playlist=False)
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise ValueError("FFmpeg ve FFprobe gerekli. Ayarlar → FFmpeg kurulum yardımı bölümünü açın.")
    work = Path(payload["work"])
    work.mkdir(parents=True, exist_ok=True)
    last = [0.0]

    def progress(data):
        now = time.monotonic()
        if now - last[0] < .15 and data.get("status") != "finished":
            return
        last[0] = now
        if shutil.disk_usage(work).free < 16 * 1024 * 1024:
            raise OSError(28, "Geçici indirme alanı doldu.")
        total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
        downloaded = data.get("downloaded_bytes") or 0
        emit({"type": "progress", "downloaded": downloaded, "total": total,
              "progress": min(.85, downloaded / total * .85) if total else 0,
              "speed": data.get("speed") or 0, "eta": data.get("eta"),
              "filename": Path(data.get("filename") or "").name})

    with YoutubeDL(download_options(options, work, progress)) as ydl:
        # Extraction and transfer must share one session/cookie jar. Processing
        # already-selected info in a new instance loses extractor session state
        # and can cause HTTP 403 even when yt-dlp's normal download succeeds.
        info = ydl.extract_info(media.url, download=False, process=False)
        if not info or is_live(info):
            raise ValueError("İçerik kullanılamıyor veya canlı yayın henüz tamamlanmamış.")
        if info.get("has_drm"):
            raise ValueError("DRM korumalı içerikler desteklenmiyor.")
        resolved = Media.from_info(info, media.playlist, media.index)
        if options.format == 'MP3' and options.clean_music_names:
            from .music import music_metadata
            resolved = music_metadata(resolved)
        if media.full or media.metadata_edited:
            for key in ("title", "artist", "album", "year"):
                setattr(resolved, key, getattr(media, key))
            resolved.metadata_edited = media.metadata_edited
        else:
            for key in ("artist", "album", "year"):
                if getattr(media, key):
                    setattr(resolved, key, getattr(media, key))
            resolved.title = media.title
        if options.format == "MP4" and options.quality != "best" and int(options.quality) not in resolved.heights:
            raise ValueError("Seçilen çözünürlük mevcut değil. Başka bir kalite seçin.")
        formats = info.get("formats") or []
        if options.format == "MP4":
            ydl.format_selector = ydl.build_format_selector(format_selector(options, formats))
        folder, name = destination(resolved, options)
        if formats:
            ydl.sort_formats(info)
        estimated = source_size(formats, options, resolved.duration) or media.estimated_size
        if options.format == "MP3" and resolved.duration:
            estimated = max(estimated, int(resolved.duration * int(options.quality) * 1000 / 8))
        # The target only receives the finished file (re-encoding may enlarge it);
        # the work folder holds streams, the merged source and the output at once.
        prepare_folder(folder, estimated, 2 if options.compatible else 1.2)
        prepare_folder(work, estimated)
        result = ydl.process_ie_result(info, download=True)
        source = Path(result.get("filepath") or ydl.prepare_filename(result))
    if not source.is_file():
        files = [p for p in work.glob("source.*") if p.suffix not in {".part", ".ytdl", ".json"}]
        if len(files) != 1:
            raise ValueError("İndirilen kaynak dosya bulunamadı.")
        source = files[0]
    emit({"type": "processing", "progress": .88})
    # Convert inside this worker's private directory. Publication happens later
    # in the parent, with an atomic rename on the destination volume.
    with tempfile.TemporaryDirectory(prefix="convert-", dir=work) as convert_dir:
        output = Path(convert_dir) / ("converted." + options.format.lower())
        command = [shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-n", "-i", str(source)]
        if options.format == "MP3":
            command += ["-map", "0:a:0", "-vn", "-c:a", "libmp3lame", "-b:a", options.quality + "k", "-id3v2_version", "3"]
            if options.device:
                command += ['-ar', '44100', '-ac', '2']
        else:
            command += ["-map", "0:v:0", "-map", "0:a:0"]
            if options.compatible:
                command += ["-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"]
            else:
                command += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]
            command += ["-movflags", "+faststart"]
        command += [str(output)]
        result = subprocess.run(command, capture_output=True, creationflags=NO_WINDOW)
        if result.returncode:
            log.error("FFmpeg: %s", result.stderr.decode("utf-8", "replace"))
            raise ValueError("Dönüştürme başarısız. MP4 için H.264/AAC uyumluluk modunu deneyin; günlük dosyasını kontrol edin.")
        streams = probe(output).get("streams", [])
        if not any(s.get("codec_type") == "audio" for s in streams):
            raise ValueError("Çıktıda ses akışı doğrulanamadı; dosya kaydedilmedi.")
        if options.format == "MP4":
            if not any(s.get("codec_type") == "video" for s in streams):
                raise ValueError("Çıktıda video akışı yok.")
            if options.compatible and not {"h264", "aac"}.issubset({s.get("codec_name") for s in streams}):
                raise ValueError("H.264/AAC doğrulaması başarısız.")
        if options.format == "MP3":
            cover = None
            try:
                cover = cover_bytes(resolved.thumbnail)
            except Exception:
                log.warning("Kapak alınamadı; ses dosyası korunacak", exc_info=True)
                emit({"type": "warning", "message": "Kapak görseli alınamadı; ses ve metin etiketleri kaydedilecek."})
            write_tags(output, resolved, cover)
        emit({"type": "processing", "progress": .98})
        # Publication is done by the parent after worker success, so killing a
        # worker never leaves a truncated public media file.
        staged = work / ("final." + options.format.lower())
        output.rename(staged)
    emit({"type": "staged", "source": str(staged), "folder": str(folder),
          "name": name, "extension": options.format.lower()})
