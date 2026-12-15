from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields

from .models import DownloadOptions


def data_directory() -> Path:
    override = os.environ.get("KECLOAD_DATA_DIR")
    base = Path(override) if override else Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")) / "KecLoad"
    base.mkdir(parents=True, exist_ok=True)
    return base


def setup_logging():
    handler = RotatingFileHandler(data_directory() / "kecload.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(process)d %(levelname)s %(name)s: %(message)s")


@dataclass
class Settings:
    theme: str = "Dark"
    concurrency: int = 2
    accepted_terms: bool = False
    options: DownloadOptions = field(default_factory=DownloadOptions)


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self.path = path or data_directory() / "settings.json"
        self.warning = ""

    def load(self) -> Settings:
        if not self.path.exists():
            return Settings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            opts = DownloadOptions(**{k: v for k, v in raw.get("options", {}).items() if k in {f.name for f in fields(DownloadOptions)}})
            if 'clean_music_names' not in raw.get('options', {}) and opts.template == '{artist} - {title}':
                opts.template = '{title} - {artist}'
            opts.validate()
            theme, concurrency = raw.get("theme", "Dark"), int(raw.get("concurrency", 2))
            if theme not in {"Dark", "Light", "System"} or not 1 <= concurrency <= 4:
                raise ValueError("Geçersiz tema veya eşzamanlılık")
            return Settings(theme, concurrency, raw.get("accepted_terms") is True, opts)
        except (ValueError, TypeError, AttributeError, OSError):
            logging.exception("Ayarlar okunamadı")
            self.warning = "Ayar dosyası okunamadı. Varsayılanlar yüklendi."
            # Closing the app saves settings again, so keep the unreadable file aside.
            backup = self.path.with_suffix(".bozuk.json")
            try:
                shutil.copy2(self.path, backup)
                self.warning += f" Eski dosya {backup.name} adıyla saklandı."
            except OSError:
                logging.exception("Bozuk ayar dosyası yedeklenemedi")
            return Settings()

    def save(self, settings: Settings):
        settings.options.validate()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(asdict(settings), ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path)


class History:
    def __init__(self, path: Path | None = None):
        self.path = path or data_directory() / "history.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        with self.connect() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS history (
                uid TEXT PRIMARY KEY, media_id TEXT, url TEXT, title TEXT,
                format TEXT, quality TEXT, status TEXT, path TEXT, error TEXT,
                size INTEGER, created TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')))""")
            if "compatible" not in {row[1] for row in con.execute("PRAGMA table_info(history)")}:
                con.execute("ALTER TABLE history ADD COLUMN compatible INTEGER NOT NULL DEFAULT 0")
            con.execute("CREATE INDEX IF NOT EXISTS media_lookup ON history(media_id, format, quality)")

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            with con:
                yield con
        finally:
            con.close()

    def record(self, job):
        size = 0
        if job.filename:
            try:
                size = Path(job.filename).stat().st_size
            except OSError:
                pass
        with self.lock, self.connect() as con:
            con.execute("""INSERT OR REPLACE INTO history
                (uid,media_id,url,title,format,quality,status,path,error,size,compatible)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (job.uid, job.media.id, job.media.url, job.media.title,
                job.options.format, job.options.quality, str(job.status), job.filename, job.error, size,
                int(job.options.format == "MP4" and job.options.compatible)))

    def find(self, media_id, options):
        """Existing output of the same media and settings inside the chosen folder."""
        folder = Path(options.folder).expanduser().resolve()
        compatible = int(options.format == "MP4" and options.compatible)
        with self.connect() as con:
            rows = con.execute("SELECT path FROM history WHERE media_id=? AND format=? AND quality=? AND status='Tamamlandı' AND compatible>=? ORDER BY created DESC",
                               (media_id, options.format, options.quality, compatible)).fetchall()
        return next((row["path"] for row in rows if Path(row["path"]).resolve().is_relative_to(folder)
                     and Path(row["path"]).is_file()), None)

    def list(self, limit=1000):
        with self.connect() as con:
            return [dict(r) for r in con.execute("SELECT * FROM history ORDER BY created DESC LIMIT ?", (limit,))]

    def clear(self):
        """Delete history rows only; never delete or rename downloaded media."""
        with self.lock, self.connect() as con:
            return con.execute('DELETE FROM history').rowcount
