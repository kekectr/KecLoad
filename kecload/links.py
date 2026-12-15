"""Persistent, deduplicated library of entered YouTube links."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import threading

from .storage import data_directory
from .urls import normalize_url


class SavedLinks:
    def __init__(self, path=None):
        self.path = Path(path) if path else data_directory() / 'links.sqlite3'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        with self.connect() as con:
            con.execute('''CREATE TABLE IF NOT EXISTS links (
                url TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
                created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
                updated TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')))''')
            con.execute('CREATE TABLE IF NOT EXISTS migrations (name TEXT PRIMARY KEY)')
            if 'standalone' not in {row[1] for row in con.execute('PRAGMA table_info(links)')}:
                con.execute('ALTER TABLE links ADD COLUMN standalone INTEGER NOT NULL DEFAULT 1')
            con.execute('''CREATE TABLE IF NOT EXISTS playlist_items (
                playlist_url TEXT NOT NULL REFERENCES links(url) ON DELETE CASCADE,
                video_url TEXT NOT NULL REFERENCES links(url) ON DELETE CASCADE,
                position INTEGER NOT NULL DEFAULT 0, duration REAL,
                PRIMARY KEY(playlist_url,video_url))''')

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA foreign_keys=ON')
        try:
            with con:
                yield con
        finally:
            con.close()

    def _save(self, con, url, title, standalone=True):
        con.execute('''INSERT INTO links(url,title,kind,standalone) VALUES (?,?,?,?)
            ON CONFLICT(url) DO UPDATE SET
                title=CASE WHEN excluded.title=excluded.url THEN links.title ELSE excluded.title END,
                standalone=MAX(links.standalone,excluded.standalone),
                updated=strftime('%Y-%m-%d %H:%M:%S','now','localtime')''',
            (url, str(title or url).strip(), 'Oynatma listesi' if '/playlist?' in url else 'Video / Shorts', int(standalone)))

    def save_many(self, entries):
        normalized = []
        for url, title in entries:
            url = normalize_url(url)
            normalized.append((url, title))
        with self.lock, self.connect() as con:
            for url, title in normalized:
                self._save(con, url, title)

    def save_playlist_items(self, playlist_url, entries, title=None):
        playlist_url = normalize_url(playlist_url)
        if '/playlist?' not in playlist_url:
            raise ValueError('Geçerli bir oynatma listesi bağlantısı gerekli.')
        normalized = [(normalize_url(item['url'], allow_playlist=False), item) for item in entries]
        with self.lock, self.connect() as con:
            self._save(con, playlist_url, title or playlist_url)
            for url, item in normalized:
                self._save(con, url, item.get('title') or url, standalone=False)
                con.execute('''INSERT INTO playlist_items(playlist_url,video_url,position,duration) VALUES (?,?,?,?)
                    ON CONFLICT(playlist_url,video_url) DO UPDATE SET position=excluded.position,duration=excluded.duration''',
                    (playlist_url, url, int(item.get('index') or 0), item.get('duration')))

    def list(self, search='', limit=1000, group=None, playlist_url=None):
        with self.connect() as con:
            if playlist_url:
                return [dict(row) for row in con.execute('''SELECT l.*,p.position,p.duration FROM links l
                    JOIN playlist_items p ON p.video_url=l.url WHERE p.playlist_url=?
                    AND (l.title LIKE ? OR l.url LIKE ?) ORDER BY p.position,l.url LIMIT ?''',
                    (normalize_url(playlist_url), '%' + search + '%', '%' + search + '%', limit))]
            condition = "AND l.kind='Oynatma listesi'" if group == 'playlists' else "AND l.kind!='Oynatma listesi' AND l.standalone=1" if group == 'singles' else ''
            return [dict(row) for row in con.execute(f'''SELECT l.*,
                (SELECT COUNT(*) FROM playlist_items p WHERE p.playlist_url=l.url) AS item_count FROM links l
                WHERE (l.title LIKE ? OR l.url LIKE ?) {condition}
                ORDER BY l.updated DESC,l.rowid DESC LIMIT ?''', ('%' + search + '%', '%' + search + '%', limit))]

    def delete(self, urls, group='singles', playlist_url=None):
        urls = list(dict.fromkeys(normalize_url(url) for url in urls))
        count = 0
        with self.lock, self.connect() as con:
            for url in urls:
                if playlist_url:
                    count += con.execute('DELETE FROM playlist_items WHERE playlist_url=? AND video_url=?',
                                         (normalize_url(playlist_url), url)).rowcount
                elif group == 'playlists':
                    count += con.execute("DELETE FROM links WHERE url=? AND kind='Oynatma listesi'", (url,)).rowcount
                else:
                    count += con.execute("UPDATE links SET standalone=0 WHERE url=? AND standalone=1 AND kind!='Oynatma listesi'", (url,)).rowcount
            con.execute('''DELETE FROM links WHERE standalone=0 AND NOT EXISTS
                (SELECT 1 FROM playlist_items p WHERE p.video_url=links.url)''')
        return count

    def import_history(self, history_path):
        """One-time import, independent of future history clearing."""
        with self.lock, self.connect() as con:
            if con.execute("SELECT 1 FROM migrations WHERE name='history'").fetchone():
                return
            source = sqlite3.connect(history_path, timeout=10)
            try:
                for url, title, created in source.execute("SELECT url,title,created FROM history ORDER BY created ASC"):
                    try:
                        url = normalize_url(url)
                    except ValueError:
                        continue
                    con.execute('''INSERT OR IGNORE INTO links(url,title,kind,created,updated)
                        VALUES (?,?,?,?,?)''', (url, title or url, 'Oynatma listesi' if '/playlist?' in url else 'Video / Shorts', created, created))
                con.execute("INSERT INTO migrations(name) VALUES ('history')")
            finally:
                source.close()
