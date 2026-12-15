"""FFmpeg planning, execution and verification for local media files."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time

from .files import publish_staged, safe_name
from .process import Cancelled


VIDEO_ENCODERS = {
    "h264": ("libx264", "libopenh264"),
    "hevc": ("libx265",),
    "av1": ("libsvtav1", "libaom-av1", "librav1e"),
    "mpeg2video": ("mpeg2video",),
    "vp9": ("libvpx-vp9",),
    "mpeg4": ("mpeg4",),
    "wmv2": ("wmv2",),
    "flv1": ("flv",),
    "gif": ("gif",),
}
AUDIO_ENCODERS = {
    "aac": ("aac", "libfdk_aac"), "mp3": ("libmp3lame", "libshine"),
    "mp2": ("mp2", "libtwolame"), "opus": ("libopus",),
    "vorbis": ("libvorbis",), "wmav2": ("wmav2",), "flac": ("flac",),
    **{f"pcm_{sample}{order}": (f"pcm_{sample}{order}",)
       for order in ("le", "be") for sample in ("s16", "s24", "s32", "f32", "f64")},
}
GPU_ENCODERS = {
    codec: tuple(f"{codec}_{vendor}" for vendor in ("nvenc", "qsv", "amf"))
    for codec in ("h264", "hevc", "av1")
}
LOSSLESS = {"WAV", "FLAC", "AIFF"}
ISO_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2"


@dataclass(frozen=True)
class Format:
    muxer: str
    demuxer: str
    video: tuple[str, ...] = ()
    audio: tuple[str, ...] = ()
    brand: str = ""
    audio_copy: tuple[str, ...] = ()
    video_copy: tuple[str, ...] = ()


FORMATS = {
    "MP4": Format("mp4", ISO_FORMATS, ("h264", "hevc", "av1", "vp9", "mpeg4"), ("aac", "mp3"), "mp42",
                  ("alac", "ac3", "eac3")),
    "MPEG": Format("vob", "mpeg", ("mpeg2video",), ("mp2",), audio_copy=("mp3", "ac3"), video_copy=("mpeg1video",)),
    "MPG": Format("vob", "mpeg", ("mpeg2video",), ("mp2",), audio_copy=("mp3", "ac3"), video_copy=("mpeg1video",)),
    "AVI": Format("avi", "avi", ("mpeg4", "h264", "mpeg2video"), ("mp3", "pcm_s16le", "mp2"),
                  video_copy=("mjpeg", "ffv1", "mpeg1video")),
    "MKV": Format("matroska", "matroska,webm", ("h264", "hevc", "av1", "vp9", "mpeg2video", "mpeg4"),
                  ("aac", "opus", "vorbis", "mp3", "flac", "pcm_s16le"),
                  audio_copy=("ac3", "eac3", "dts", "alac", "pcm_s24le", "pcm_s32le"),
                  video_copy=("vp8", "ffv1", "theora", "mjpeg", "mpeg1video", "vc1", "prores")),
    "MOV": Format("mov", ISO_FORMATS, ("h264", "hevc", "mpeg4", "mpeg2video"), ("aac", "pcm_s16le"), "qt  ",
                  ("alac", "pcm_s16be", "pcm_s24le", "pcm_s24be"), ("prores", "dnxhd", "qtrle", "mjpeg")),
    "WEBM": Format("webm", "matroska,webm", ("vp9", "av1"), ("opus", "vorbis"), video_copy=("vp8",)),
    "WMV": Format("asf", "asf", ("wmv2",), ("wmav2",), audio_copy=("wmav1", "wmapro", "wmalossless"),
                  video_copy=("wmv1", "wmv3", "vc1")),
    "FLV": Format("flv", "flv", ("h264", "flv1"), ("aac", "mp3")),
    "3GP": Format("3gp", ISO_FORMATS, ("mpeg4", "h264"), ("aac",), "3gp6", ("amr_nb", "amr_wb"), ("h263",)),
    "M4V": Format("ipod", ISO_FORMATS, ("h264", "mpeg4"), ("aac",), "M4V "),
    "TS": Format("mpegts", "mpegts", ("h264", "hevc", "mpeg2video"), ("aac", "mp2", "mp3"),
                 audio_copy=("ac3", "eac3"), video_copy=("mpeg1video",)),
    "GIF": Format("gif", "gif", ("gif",)),
    "MP3": Format("mp3", "mp3", audio=("mp3",)),
    "WAV": Format("wav", "wav", audio=("pcm_s16le",),
                  audio_copy=("pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_f64le", "pcm_u8")),
    "FLAC": Format("flac", "flac", audio=("flac",)),
    "AAC": Format("adts", "aac", audio=("aac",)),
    "M4A": Format("ipod", ISO_FORMATS, audio=("aac",), brand="M4A ", audio_copy=("alac",)),
    "OGG": Format("ogg", "ogg", audio=("vorbis",)),
    "OPUS": Format("opus", "ogg", audio=("opus",)),
    "WMA": Format("asf", "asf", audio=("wmav2",), audio_copy=("wmav1", "wmapro", "wmalossless")),
    "AIFF": Format("aiff", "aiff", audio=("pcm_s16be",),
                   audio_copy=("pcm_s24be", "pcm_s32be", "pcm_f32be", "pcm_f64be", "pcm_s8")),
}
VIDEO_FORMATS = tuple(name for name, fmt in FORMATS.items() if fmt.video)
AUDIO_FORMATS = tuple(name for name, fmt in FORMATS.items() if not fmt.video)
INPUT_DEMUXERS = ",".join(sorted({
    alias for fmt in FORMATS.values() for alias in fmt.demuxer.split(",")
} | {"m4v", "mpegvideo", "mpegtsraw", "ac3", "aiff", "amr", "ape", "au", "caf", "eac3", "flac", "wv"}))
BITRATES = (64, 96, 128, 192, 256, 320)


@dataclass(frozen=True)
class Stream:
    index: int
    codec: str
    duration: float | None
    packets: int = 0
    width: int = 0
    height: int = 0
    fps: float | None = None
    start: float | None = None
    sample_fmt: str = ""
    sample_rate: int | None = None
    bits: int = 0


@dataclass(frozen=True)
class MediaInfo:
    path: Path
    formats: str
    label: str
    size: int
    duration: float | None
    video: Stream | None
    audio: Stream | None
    brand: str = ""


@dataclass(frozen=True)
class ConversionOptions:
    video_codec: str = "auto"
    resolution: tuple[int, int] | None = None
    quality: str = "auto"
    video_kbps: int | None = None
    fps: float | None = None
    audio_kbps: int | None = None
    sample_rate: int | None = None
    channels: int | None = None
    volume: float = 1
    start: float = 0
    end: float | None = None
    fade_in: float = 0
    fade_out: float = 0
    rotation: int = 0
    mute: bool = False
    compress: bool = False
    gpu: bool = False
    web: bool = False
    lossless: bool = False

    def validate(self):
        if self.video_codec not in {"auto", "copy", *VIDEO_ENCODERS}:
            raise ValueError("Geçerli bir video codec'i seçin.")
        if self.quality not in {"auto", "small", "balanced", "high", "max", "custom"}:
            raise ValueError("Geçerli bir kalite seçin.")
        if self.resolution is not None and (
            len(self.resolution) != 2 or any(type(n) is not int or not 2 <= n <= 8192 for n in self.resolution)
        ):
            raise ValueError("Çözünürlük değerleri 2–8192 piksel aralığında olmalı.")
        limits = {
            "Video bit hızı": (self.video_kbps, 10, 200_000),
            "Kare hızı": (self.fps, 1, 240),
            "Örnekleme hızı": (self.sample_rate, 8000, 192000),
            "Ses seviyesi": (self.volume, 0, 5),
            "Başlangıç": (self.start, 0, 1e8),
            "Bitiş": (self.end, 0, 1e8),
            "Ses geçişi": (self.fade_in, 0, 60),
            "Bitiş geçişi": (self.fade_out, 0, 60),
        }
        for label, (value, minimum, maximum) in limits.items():
            if value is not None and not minimum <= value <= maximum:
                raise ValueError(f"{label} {minimum:g}–{maximum:g} aralığında olmalı.")
        if self.end is not None and self.end <= self.start:
            raise ValueError("Bitiş zamanı başlangıçtan sonra olmalı.")
        if self.audio_kbps not in (None, *BITRATES) or self.channels not in (None, 1, 2):
            raise ValueError("Geçerli bir ses bit hızı ve kanal sayısı seçin.")
        if self.rotation not in (0, 90, 180, 270):
            raise ValueError("Geçerli bir döndürme açısı seçin.")


@dataclass(frozen=True)
class Capabilities:
    muxers: frozenset[str]
    encoders: frozenset[str]

    def encoder(self, codec, table):
        return next((name for name in table.get(codec, ()) if name in self.encoders), None)


@dataclass(frozen=True)
class Plan:
    format: Format
    video_codec: str | None
    video_encoder: str | None
    audio_codec: str | None
    audio_encoder: str | None
    audio_kbps: int | None
    duration: float | None


@dataclass(frozen=True)
class Progress:
    percent: float | None
    elapsed: float
    eta: float | None = None
    speed: float | None = None
    phase: str = "Dönüştürülüyor"


def _number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _fps(value):
    numerator, _, denominator = str(value).partition("/")
    numerator, denominator = _number(numerator), _number(denominator)
    return numerator / denominator if numerator and denominator else None


def _stream(raw):
    bits = _number(raw.get("bits_per_raw_sample")) or _number(raw.get("bits_per_sample")) or 0
    packets = _number(raw.get("nb_read_packets")) or 0
    sample_rate = _number(raw.get("sample_rate"))
    return Stream(raw["index"], raw.get("codec_name", "?"), _number(raw.get("duration")),
                  int(packets),
                  raw.get("width", 0), raw.get("height", 0), _fps(raw.get("avg_frame_rate")),
                  _number(raw.get("start_time")), raw.get("sample_fmt", ""),
                  int(sample_rate) if sample_rate else None, int(bits))


def _ebml_type(path):
    with path.open("rb") as source:
        header = source.read(256)
    match = re.search(rb"\x42\x82(?:\x84(webm)|\x88(matroska))", header)
    return "WEBM" if match and match[1] else "MKV" if match else ""


def _label(path, format_name, brand, video, audio):
    if format_name == ISO_FORMATS:
        if brand.startswith("3g"):
            return "3GP"
        return {"qt": "MOV", "M4V": "M4V", "M4A": "M4A"}.get(brand.strip(), "MP4" if video else "M4A")
    if format_name == "matroska,webm":
        return _ebml_type(path) or "Matroska / WebM"
    if format_name == "asf":
        return "WMV" if video else "WMA"
    if format_name == "ogg":
        return "OPUS" if audio and audio.codec == "opus" else "OGG"
    return "TS" if format_name == "mpegts" else format_name.upper()


def _duration(info, video, audio):
    # Prefer the streams we will actually map over unrelated tracks/container duration.
    streams = [stream for stream in (info.video if video else None, info.audio if audio else None) if stream]
    lengths = [stream.duration for stream in streams if stream.duration and stream.duration > 0]
    if lengths and len(lengths) == len(streams):
        starts = [stream.start or 0 for stream in streams]
        return max(start + stream.duration for start, stream in zip(starts, streams)) - min(starts)
    return info.duration


def _check_cancel(cancel):
    if cancel.is_set():
        raise Cancelled()


def _error(raw):
    lines = raw.decode("utf-8", errors="replace").splitlines()
    return "\n".join(line.strip() for line in lines if line.strip())[-1800:]


def _run(args, cancel, timeout, on_line=None):
    _check_cancel(cancel)
    deadline = time.monotonic() + timeout if timeout is not None else None
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    # Files let us poll cancellation without a blocked pipe or Windows console.
    with tempfile.TemporaryFile() as stderr, tempfile.TemporaryFile() as stdout:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, **flags)
        job = None
        try:
            if os.name == "nt":
                from .windows_job import WindowsJob
                job = WindowsJob()
                try:
                    job.assign(process)
                except OSError:
                    if process.poll() is None:
                        raise
            offset, pending = 0, b""
            # Progress has its own file. Read captured stdout only after exit.
            while True:
                _check_cancel(cancel)
                done = process.poll() is not None
                if on_line is not None:
                    offset, pending = on_line(offset, pending)
                if done:
                    break
                if deadline is not None and time.monotonic() > deadline:
                    raise ValueError("FFmpeg / FFprobe işlem süresini aştı.")
                cancel.wait(.10)
            stdout.seek(0)
            stderr.seek(0)
            return process.returncode, stdout.read(), stderr.read()
        finally:
            try:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)
            finally:
                if job is not None:
                    job.close()


class Converter:
    def __init__(self, ffmpeg=None, ffprobe=None):
        self.ffmpeg = ffmpeg or shutil.which("ffmpeg")
        self.ffprobe = ffprobe or shutil.which("ffprobe")
        self.capabilities = None
        self._gpu = {}

    def discover(self, cancel=None):
        if not self.ffmpeg or not self.ffprobe:
            raise ValueError("FFmpeg ve FFprobe bulunamadı. Ayarlar → FFmpeg kurulum yardımı bölümünü açın.")
        cancel = cancel if cancel is not None else threading.Event()
        listing = []
        for flag in ("-muxers", "-encoders"):
            code, output, error = _run([self.ffmpeg, "-hide_banner", flag], cancel, 20)
            if code:
                raise ValueError("FFmpeg özellikleri okunamadı. " + _error(error))
            listing.append(output.decode("utf-8", "replace"))
        self.capabilities = Capabilities(
            frozenset(re.findall(r"^\s*E\s+(\S+)", listing[0], re.M)),
            frozenset(re.findall(r"^\s*[VA][A-Z.]{5}\s+(\S+)", listing[1], re.M)),
        )
        if not self.capabilities.muxers or not self.capabilities.encoders:
            raise ValueError("FFmpeg kapsayıcı veya kodlayıcı listesi boş.")
        return self.capabilities

    def probe(self, path, cancel=None, *, verify=False):
        cancel = cancel if cancel is not None else threading.Event()
        if not self.ffprobe:
            raise ValueError("FFprobe bulunamadı.")
        path = Path(path).resolve(strict=True)
        if not path.is_file():
            raise ValueError("Yerel bir medya dosyası seçin.")
        args = [self.ffprobe, "-v", "error", "-protocol_whitelist", "file",
                "-format_whitelist", INPUT_DEMUXERS, "-show_format", "-show_streams", "-of", "json"]
        if verify:
            args.append("-count_packets")
        code, output, error = _run([*args, "-i", str(path)], cancel, None if verify else 25)
        if code or (verify and error.strip()):
            raise ValueError("Medya okunamadı veya bozuk. " + _error(error))
        raw = json.loads(output)
        fmt = raw.get("format", {})
        streams = raw.get("streams", [])
        video = next((_stream(s) for s in streams if s["codec_type"] == "video"
                      and not s.get("disposition", {}).get("attached_pic")), None)
        audio = next((_stream(s) for s in streams if s["codec_type"] == "audio"), None)
        if not (video or audio):
            raise ValueError("Dosyada oynatılabilir ses veya video akışı bulunamadı.")
        format_name = fmt.get("format_name", "")
        brand = fmt.get("tags", {}).get("major_brand", "")
        duration = _number(fmt.get("duration"))
        return MediaInfo(path, format_name, _label(path, format_name, brand, video, audio),
                         path.stat().st_size, duration if duration and duration > 0 else None, video, audio, brand)

    def plan(self, target, options, media=None):
        options.validate()
        fmt = FORMATS[target]
        caps = self.capabilities
        if not caps:
            raise ValueError("FFmpeg özellikleri henüz okunmadı.")
        if fmt.muxer not in caps.muxers:
            raise ValueError(f"FFmpeg'de {fmt.muxer} kapsayıcısı yok.")
        video = bool(fmt.video)
        audio = bool(fmt.audio) and (not video or not options.mute) and (media is None or media.audio is not None)
        if media and video and not media.video:
            raise ValueError("Kaynakta video akışı yok.")
        if media and not video and not audio:
            raise ValueError("Kaynakta ses akışı yok.")
        if audio and options.lossless and target not in LOSSLESS:
            raise ValueError("Kayıpsız çıktı için WAV, FLAC veya AIFF seçin.")
        length = _duration(media, video, audio) if media else None
        if length is not None and (options.start >= length or (options.end or 0) > length + .05):
            raise ValueError("Kesme aralığı kaynak süresini aşıyor.")
        duration = options.end - options.start if options.end is not None else (
            length - options.start if length is not None else None)
        trim = bool(options.start or options.end is not None)
        vcodec = venc = acodec = aenc = audio_rate = None
        if video:
            source = media.video.codec if media else None
            codec = options.video_codec
            editing = bool(trim or options.resolution or options.rotation or options.fps or options.video_kbps
                           or options.quality != "auto" or options.compress)
            compatible = source in (*fmt.video, *fmt.video_copy)
            if codec == "copy" and (editing or (media and not compatible)):
                raise ValueError("Video kopyalama bu kapsayıcı veya düzenleme ayarlarıyla uyumsuz.")
            if codec in ("auto", "copy") and compatible and not editing:
                vcodec, venc = source, "copy"
            else:
                choices = fmt.video if codec in ("auto", "copy") else (codec,)
                if any(choice not in fmt.video for choice in choices):
                    raise ValueError(f"{codec} video codec'i {target} ile uyumlu değil.")
                vcodec, venc = self._encoder(choices, VIDEO_ENCODERS, options.gpu)
        if audio:
            source = media.audio.codec if media else None
            if options.fade_out and duration is None and media:
                raise ValueError("Bitiş geçişi için bitiş zamanı veya bilinen medya süresi gerekli.")
            if duration is not None and options.fade_in + options.fade_out > duration:
                raise ValueError("Ses geçişlerinin toplam süresi seçili aralığı aşıyor.")
            audio_rate = None if target in LOSSLESS else options.audio_kbps or (96 if options.compress else None)
            if target == "MP3" and audio_rate and options.sample_rate and options.sample_rate < 32000 and audio_rate > 128:
                raise ValueError("Bu MP3 bit hızı için 32 kHz, 44,1 kHz veya 48 kHz seçin.")
            editing = bool(trim or audio_rate or options.sample_rate or options.channels
                           or options.volume != 1 or options.fade_in or options.fade_out)
            copy_codecs = (*fmt.audio, *fmt.audio_copy)
            if source in copy_codecs and not editing:
                acodec, aenc = source, "copy"
            else:
                choices = self._audio_choices(target, options, media) if target in LOSSLESS else fmt.audio
                acodec, aenc = self._encoder(choices, AUDIO_ENCODERS)
                if acodec == "flac" or acodec.startswith("pcm_"):
                    audio_rate = None
        return Plan(fmt, vcodec, venc, acodec, aenc, audio_rate, duration)

    def _audio_choices(self, target, options, media):
        stream = media.audio if media else None
        if not stream:
            return FORMATS[target].audio
        sample = stream.sample_fmt.rstrip("p")
        if target == "FLAC":
            if options.lossless and sample in ("flt", "dbl") and stream.codec.startswith("pcm_"):
                raise ValueError("Kayan noktalı PCM sesi aynı hassasiyetle saklamak için WAV veya AIFF seçin.")
            return ("flac",)
        precision = {"flt": "f32", "dbl": "f64", "s32": "s24" if 16 < stream.bits <= 24 else "s32"}
        # Keep PCM precision for archival and uncompressed output. A decoder's
        # float intermediate for a lossy source needn't inflate a normal WAV.
        name = precision.get(sample, "s16") if options.lossless or sample == "s32" else "s16"
        order = "le" if target == "WAV" else "be"
        return (f"pcm_{name}{order}",)

    def _encoder(self, codecs, table, gpu=False):
        for codec in codecs:
            encoder = self.capabilities.encoder(codec, table)
            if encoder or (gpu and self.capabilities.encoder(codec, GPU_ENCODERS)):
                return codec, encoder
        raise ValueError(f"FFmpeg'de uygun kodlayıcı yok ({', '.join(codecs)}).")

    def availability(self, target, options=None, media=None):
        try:
            self.plan(target, options or ConversionOptions(), media)
        except ValueError as exc:
            return str(exc)
        return ""

    def estimate(self, target, options, media):
        plan = self.plan(target, options, media)
        # Fixed-rate audio with a known duration is the only estimate we show.
        if (plan.duration and not plan.video_codec and plan.audio_kbps
                and plan.audio_codec == "mp3"):
            return int(plan.duration * plan.audio_kbps * 1000 / 8)
        return None

    def _gpu_encoders(self, codec, cancel):
        if codec not in self._gpu:
            usable = []
            for encoder in GPU_ENCODERS.get(codec, ()):
                if encoder not in self.capabilities.encoders:
                    continue
                try:
                    code, _, _ = _run([self.ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-f", "lavfi",
                                       "-i", "color=size=256x144:rate=30", "-frames:v", "1", "-pix_fmt", "yuv420p",
                                       "-c:v", encoder, "-f", "null", "-"], cancel, 10)
                except ValueError:
                    continue
                if not code:
                    usable.append(encoder)
            self._gpu[codec] = usable
        return self._gpu[codec]

    def _arguments(self, media, target, plan, options, encoder):
        fmt = plan.format
        args = ["-protocol_whitelist", "file", "-format_whitelist", INPUT_DEMUXERS, "-i", str(media.path)]
        if options.start:
            args += ["-ss", str(options.start)]
        if options.end is not None:
            args += ["-t", str(options.end - options.start)]
        if plan.video_codec:
            args += ["-map", f"0:{media.video.index}", "-c:v", encoder]
            if encoder != "copy":
                args += self._video_arguments(target, plan, options, encoder, media.video.fps)
        else:
            args += ["-vn"]
        if plan.audio_codec:
            args += ["-map", f"0:{media.audio.index}", "-c:a", plan.audio_encoder]
            if plan.audio_encoder != "copy":
                args += self._audio_arguments(plan, options, media.audio)
        else:
            args += ["-an"]
        if fmt.brand:
            args += ["-brand", fmt.brand]
        if options.web and target == "MP4":
            args += ["-movflags", "+faststart"]
        return [*args, "-sn", "-dn", "-f", fmt.muxer]

    def _video_arguments(self, target, plan, options, encoder, source_fps):
        filters = {0: [], 90: ["transpose=clock"], 180: ["hflip", "vflip"], 270: ["transpose=cclock"]}[options.rotation]
        if options.resolution:
            width, height = options.resolution
            # DAR includes non-square input pixels. Fit inside the requested box
            # using even output dimensions and square pixels.
            filters += [f"scale=w='max(2,trunc(min({width},{height}*dar)/2)*2)':"
                        f"h='max(2,trunc(min({height},{width}/dar)/2)*2)'", "setsar=1"]
        elif target != "GIF":
            filters += ["pad=ceil(iw/2)*2:ceil(ih/2)*2"]
        fps = options.fps
        if fps is None and target == "GIF":
            fps = 12
        if fps is None and plan.video_codec == "mpeg2video":
            allowed = (23.976, 24, 25, 29.97, 30, 50, 59.94, 60)
            fps = min(allowed, key=lambda rate: abs(rate - (source_fps or 25)))
        if fps:
            rate = {23.976: "24000/1001", 29.97: "30000/1001", 59.94: "60000/1001"}.get(fps, fps)
            filters.append(f"fps={rate}")
        args = ["-vf", ",".join(filters)] if filters else []
        if target == "GIF":
            return args
        args += ["-pix_fmt", "yuv420p"]
        if plan.video_codec == "hevc" and target in ("MP4", "MOV"):
            args += ["-tag:v", "hvc1"]
        tier = options.quality if options.quality in ("small", "balanced", "high", "max") else (
            "small" if options.compress else "balanced")
        quality = {"small": 30, "balanced": 23, "high": 18, "max": 14}[tier]
        if options.video_kbps:
            args += ["-b:v", f"{options.video_kbps}k"]
        elif encoder.endswith(("_nvenc", "_qsv", "_amf")):
            if encoder.endswith("_nvenc"):
                args += ["-rc", "constqp", "-qp", str(quality)]
            elif encoder.endswith("_qsv"):
                args += ["-global_quality", str(quality)]
            else:
                args += ["-rc", "cqp", "-qp_i", str(quality), "-qp_p", str(quality)]
        elif encoder in ("libx264", "libx265", "libsvtav1", "libaom-av1", "libvpx-vp9", "librav1e"):
            args += ["-qp" if encoder == "librav1e" else "-crf", str(quality)]
            if encoder in ("libaom-av1", "libvpx-vp9"):
                args += ["-b:v", "0"]
        elif encoder == "libopenh264":
            args += ["-b:v", {"small": "600k", "balanced": "1500k", "high": "3000k", "max": "5000k"}[tier]]
        else:
            args += ["-q:v", {"small": "8", "balanced": "4", "high": "2", "max": "1"}[tier]]
        if encoder in ("libx264", "libx265"):
            args += ["-preset", "fast"]
        return args

    def _audio_arguments(self, plan, options, source):
        filters = []
        if options.volume != 1:
            filters += [f"volume={options.volume}"]
        # Output -ss trims after filtering. Align fade timestamps with the
        # selected portion of the decoded audio.
        if options.fade_in:
            filters += [f"afade=t=in:st={options.start}:d={options.fade_in}"]
        if options.fade_out:
            start = options.start + plan.duration - options.fade_out
            filters += [f"afade=t=out:st={max(0, start)}:d={options.fade_out}"]
        args = ["-af", ",".join(filters)] if filters else []
        if plan.audio_kbps:
            args += ["-b:a", f"{plan.audio_kbps}k"]
        rate = options.sample_rate
        if rate is None and plan.audio_codec == "mp3" and plan.audio_kbps and plan.audio_kbps > 128:
            if source.sample_rate and source.sample_rate < 32000:
                rate = 32000
        if rate:
            args += ["-ar", str(rate)]
        if options.channels:
            args += ["-ac", str(options.channels)]
        return args

    def _verify(self, path, target, plan, cancel):
        result = self.probe(path, cancel, verify=True)
        fmt = plan.format
        if (result.formats != fmt.demuxer or (fmt.brand and result.brand != fmt.brand)
                or (target in ("WEBM", "MKV") and result.label != target)):
            raise ValueError(f"FFprobe çıktıyı {target} olarak doğrulamadı.")
        for stream, codec in ((result.video, plan.video_codec), (result.audio, plan.audio_codec)):
            if codec is None and stream is None:
                continue
            if stream is None or stream.codec != codec or not stream.packets:
                raise ValueError("Çıkışta beklenen codec veya geçerli medya paketleri bulunamadı.")
        length = _duration(result, plan.video_codec, plan.audio_codec)
        # Some muxers (notably MPEG PS) estimate duration from timestamps.
        if plan.duration and length and length < plan.duration - max(.75, plan.duration * .03):
            raise ValueError("Çıkış süresi beklenenden kısa. Dosya eksik olabilir.")

    def convert(self, media, target, options, folder, cancel=None, progress=lambda event: None):
        cancel = cancel if cancel is not None else threading.Event()
        _check_cancel(cancel)
        if self.capabilities is None:
            self.discover(cancel)
        plan = self.plan(target, options, media)
        folder = Path(folder).expanduser().resolve()
        if folder == media.path.parent:
            raise ValueError("Çıkış için kaynak dosyanın bulunduğu klasörden farklı bir klasör seçin.")
        folder.mkdir(parents=True, exist_ok=True)
        stem = safe_name(media.path.stem)
        if os.name == "nt" and len(str(folder / f"{stem} (9999).{target.lower()}")) > 235:
            raise ValueError("Çıkış yolu çok uzun. Daha kısa bir klasör seçin.")
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix=".kecload-convert-", dir=folder) as work:
            path = Path(work) / ("output." + target.lower())
            progress_path = Path(work) / "progress.txt"
            progress(Progress(0 if plan.duration else None, 0, phase="Hazırlanıyor"))
            attempts = []
            if options.gpu and plan.video_codec and plan.video_encoder != "copy":
                attempts.extend(self._gpu_encoders(plan.video_codec, cancel))
            if not plan.video_codec or plan.video_encoder:
                attempts.append(plan.video_encoder)
            errors = []
            for index, encoder in enumerate(attempts):
                _check_cancel(cancel)
                if index:
                    progress(Progress(0 if plan.duration else None, time.monotonic() - started,
                                      phase="Kodlayıcı yeniden deneniyor"))
                progress_path.write_bytes(b"")
                path.unlink(missing_ok=True)
                fields = {}

                def consume(offset, pending):
                    with progress_path.open("rb") as stream:
                        stream.seek(offset)
                        pending += stream.read()
                        offset = stream.tell()
                    lines = pending.split(b"\n")
                    for line in lines[:-1]:
                        key, sep, value = line.decode("ascii", "replace").strip().partition("=")
                        if sep:
                            fields[key] = value
                        if key == "progress":
                            elapsed = time.monotonic() - started
                            timestamp = max(0, (_number(fields.get("out_time_us")) or 0) / 1e6)
                            speed = _number(fields.get("speed", "").rstrip("x"))
                            percent = min(99., timestamp * 100 / plan.duration) if plan.duration else None
                            eta = max(0, plan.duration - timestamp) / speed if plan.duration and speed and speed > 0 else None
                            progress(Progress(percent, elapsed, eta, speed))
                            fields.clear()
                    return offset, lines[-1]

                args = [self.ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-n",
                        "-nostats", "-stats_period", "0.5", "-progress", str(progress_path),
                        *self._arguments(media, target, plan, options, encoder), str(path)]
                code, _, error = _run(args, cancel, None, consume)
                if not code:
                    progress(Progress(99 if plan.duration else None, time.monotonic() - started, phase="Doğrulanıyor"))
                    try:
                        self._verify(path, target, plan, cancel)
                    except ValueError as exc:
                        errors.append(str(exc))
                        continue
                    _check_cancel(cancel)
                    return publish_staged(path, folder, stem, target.lower())
                errors.append(_error(error) or f"FFmpeg çıkış kodu: {code}")
            if not attempts:
                raise ValueError("Bu codec için kullanılabilir donanım veya CPU kodlayıcısı bulunamadı.")
            raise ValueError(errors[-1])
