from copy import deepcopy
from dataclasses import asdict
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from kecload.engine import analyze, download, download_options, format_selector, source_size, write_tags
from kecload.errors import friendly_error
from kecload.files import destination, prepare_folder, publish_file, safe_name
from kecload.models import DEVICE_PROFILES, DownloadOptions, Media, Status, MP3_QUALITIES, MP4_QUALITIES, video_quality
from kecload.process import Cancelled, ProcessRunner, kill_tree
from kecload.queue_manager import QueueManager
from kecload.storage import History, Settings, SettingsStore
from kecload.urls import normalize_url, parse_urls, remove_completed_urls
from kecload.music import music_metadata
from kecload.links import SavedLinks

VIDEO = "https://www.youtube.com/watch?v=abcdefghijk"
TEST_TEMP = Path(__file__).resolve().parent.parent / ".test-data" / "temporary"
TEST_TEMP.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(TEST_TEMP)


def media(index=0):
    return Media(id=f"video{index:06}", url=VIDEO, title=f"Parça {index}", artist="Sanatçı", duration=120)


def wait_until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError("Beklenen duruma zamanında ulaşılamadı")


class UrlTests(unittest.TestCase):
    def test_completion_removes_only_matching_links(self):
        text = 'https://youtu.be/abcdefghijk\nhttps://youtube.com/watch?v=12345678901\nbozuk'
        result = remove_completed_urls(text, {VIDEO})
        self.assertEqual(result, 'https://youtube.com/watch?v=12345678901\nbozuk')
        self.assertEqual(remove_completed_urls(text, set()), text)
        self.assertEqual(remove_completed_urls('https://youtu.be/abcdefghijk', {VIDEO}), '')

    def test_single_normalization(self):
        for url in [VIDEO, "https://youtu.be/abcdefghijk?t=20", "https://music.youtube.com/watch?v=abcdefghijk&list=PL1234567890", "youtube.com/shorts/abcdefghijk", "https://www.youtube.com/live/abcdefghijk", "https://m.youtube.com/embed/abcdefghijk"]:
            with self.subTest(url=url):
                self.assertEqual(normalize_url(url), VIDEO)

    def test_playlist(self):
        url = "https://www.youtube.com/playlist?list=PLabcdefghijk123"
        self.assertEqual(normalize_url(url), url)
        with self.assertRaises(ValueError):
            normalize_url(url, allow_playlist=False)

    def test_invalid_hosts_credentials_and_paths(self):
        for url in ["", "abc", "file:///C:/video", "javascript:alert(1)", "https://youtube.com.evil.com/watch?v=abcdefghijk", "https://youtube.com@evil.com/watch?v=abcdefghijk", "https://evil@youtube.com/watch?v=abcdefghijk", "https://youtube.com:123/watch?v=abcdefghijk", "https://youtube.com:abc/watch?v=abcdefghijk", "https://youtube.com/watch?v=x", "https://youtu.be/abcdefghijk/evil", "https://youtube.com/channel/abcdefghijk", "https://127.0.0.1/watch?v=abcdefghijk"]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                normalize_url(url)

    def test_bulk_and_duplicates(self):
        valid, invalid = parse_urls(VIDEO + "\nhttps://youtu.be/abcdefghijk;https://youtube.com/watch?v=12345678901\nbozuk")
        self.assertEqual(len(valid), 2)
        self.assertEqual(invalid, ["bozuk"])


class FileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_windows_names(self):
        for source in ['a<>:"/\\|?*b', "CON", "con.mp3", "NUL", "LPT1", "COM9.txt", "...", "  ", "a\x00b"]:
            result = safe_name(source)
            self.assertTrue(result)
            self.assertFalse(any(char in result for char in '<>:"/\\|?*'))
            self.assertFalse(result.endswith((".", " ")))
        self.assertEqual(safe_name("CON"), "_CON")
        self.assertEqual(safe_name("Çığ Şarkısı", True), "Cig Sarkisi")
        self.assertLessEqual(len(safe_name("a" * 400)), 95)

    def test_folder_layout_and_distinct_media(self):
        opts = DownloadOptions(folder=str(self.root), device=True, category="Pop/Arşiv", clean_music_names=False)
        item = media()
        item.playlist, item.index = "Liste: bir", 2
        folder, name = destination(item, opts)
        self.assertIn("MP3", folder.parts)
        self.assertIn("Sanatci", folder.parts)
        self.assertIn("Pop_Arsiv", folder.parts)
        self.assertFalse(name.startswith("002 - "))
        prepare_folder(folder)
        self.assertTrue(folder.is_dir())
        other = deepcopy(item)
        other.id = "other000001"
        self.assertNotEqual(destination(item, opts)[1], destination(other, opts)[1])

    def test_no_overwrite_publication(self):
        source = self.root / "source.tmp"
        source.write_bytes(b"complete")
        original = self.root / "name.mp3"
        original.write_bytes(b"keep")
        result = publish_file(source, self.root, "name", "mp3")
        self.assertEqual(result.name, "name (2).mp3")
        self.assertEqual(result.read_bytes(), b"complete")
        self.assertEqual(original.read_bytes(), b"keep")
        self.assertEqual(list(self.root.glob(".kecload*")), [])

    def test_concurrent_same_name_publication(self):
        source = self.root / "source.tmp"
        source.write_bytes(b"complete")
        results = []
        threads = [threading.Thread(target=lambda: results.append(publish_file(source, self.root, "same", "mp4"))) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(set(results)), 5)
        self.assertTrue(all(path.read_bytes() == b"complete" for path in results))

    def test_insufficient_space(self):
        with patch("kecload.files.shutil.disk_usage", return_value=type("Usage", (), {"free": 1})()):
            with self.assertRaises(OSError) as error:
                prepare_folder(self.root)
            self.assertEqual(error.exception.errno, errno.ENOSPC)


class OptionsTests(unittest.TestCase):
    def test_general_device_profiles(self):
        for profile, bitrate in DEVICE_PROFILES.items():
            DownloadOptions(device=True, device_profile=profile, quality=bitrate).validate()
        with self.assertRaises(ValueError):
            DownloadOptions(device_profile='Bilinmeyen profil').validate()

    def test_mp3_all_bitrates(self):
        for quality in MP3_QUALITIES:
            opts = DownloadOptions(quality=quality)
            self.assertEqual(format_selector(opts), "bestaudio/best")
            config = download_options(opts, Path("work"), lambda data: None)
            self.assertFalse(config["overwrites"])
            self.assertTrue(config["noplaylist"])
            self.assertEqual(config["concurrent_fragment_downloads"], 1)

    def test_mp4_quality_requires_audio(self):
        for quality in MP4_QUALITIES:
            opts = DownloadOptions(format="MP4", quality=quality)
            selector = format_selector(opts)
            self.assertIn("+bestaudio", selector)
            self.assertIn("[acodec!=none]", selector)
            if quality != "best":
                self.assertIn(f"[height={quality}]", selector)
        self.assertEqual(DownloadOptions().quality, "192")

    def test_invalid_options(self):
        for opts in [DownloadOptions(quality="999"), DownloadOptions(format="AVI"), DownloadOptions(format="MP4", quality="720", device=True), DownloadOptions(folder=""), DownloadOptions(retries=11), DownloadOptions(template="{title.__class__}"), DownloadOptions(template="{title!r}"), DownloadOptions(template="{title:>2}"), DownloadOptions(template="{title"), DownloadOptions(template="{artist}")]:
            with self.subTest(options=opts), self.assertRaises(ValueError):
                opts.validate()


class StorageTests(unittest.TestCase):
    def test_playlist_members_are_grouped_and_persisted_in_order(self):
        root = 'https://www.youtube.com/playlist?list=PLabcdefghijk123'
        other = 'https://www.youtube.com/watch?v=12345678901'
        path = self.root / 'links.db'
        links = SavedLinks(path)
        links.save_many([(root, 'Kaydedilmiş liste')])
        links.save_playlist_items(root, [
            {'url': other, 'title': 'İkinci', 'index': 2, 'duration': 20},
            {'url': VIDEO, 'title': 'Birinci', 'index': 1, 'duration': 10}])
        reopened = SavedLinks(path)
        self.assertEqual(reopened.list(group='singles'), [])
        self.assertEqual(reopened.list(group='playlists')[0]['item_count'], 2)
        self.assertEqual(reopened.list(group='playlists')[0]['title'], 'Kaydedilmiş liste')
        self.assertEqual([row['url'] for row in reopened.list(playlist_url=root)], [VIDEO, other])

    def test_playlist_deletion_preserves_explicit_singles_and_other_groups(self):
        first = 'https://www.youtube.com/playlist?list=PLabcdefghijk123'
        second = 'https://www.youtube.com/playlist?list=PLabcdefghijk124'
        links = SavedLinks(self.root / 'links.db')
        item = {'url': VIDEO, 'title': 'Ortak parça', 'index': 1}
        links.save_playlist_items(first, [item])
        links.save_playlist_items(second, [item])
        self.assertEqual(links.delete([first], group='playlists'), 1)
        self.assertEqual(len(links.list(playlist_url=second)), 1)
        links.save_many([(VIDEO, 'Tekli de kayıtlı')])
        self.assertEqual(links.delete([second], group='playlists'), 1)
        self.assertEqual(links.list(group='singles')[0]['url'], VIDEO)

    def test_member_and_bulk_single_deletion(self):
        root = 'https://www.youtube.com/playlist?list=PLabcdefghijk123'
        other = 'https://www.youtube.com/watch?v=12345678901'
        links = SavedLinks(self.root / 'links.db')
        links.save_many([(VIDEO, 'Bir'), (other, 'İki')])
        links.save_playlist_items(root, [{'url': VIDEO, 'title': 'Bir', 'index': 1}])
        self.assertEqual(links.delete([VIDEO], playlist_url=root), 1)
        self.assertEqual(links.list(playlist_url=root), [])
        self.assertEqual(len(links.list(group='singles')), 2)
        self.assertEqual(links.delete([VIDEO, other]), 2)
        self.assertEqual(links.list(group='singles'), [])
        self.assertEqual(len(links.list(group='playlists')), 1)

    def test_old_links_schema_migrates_without_data_loss(self):
        import sqlite3
        path = self.root / 'old-links.db'
        con = sqlite3.connect(path)
        con.execute('CREATE TABLE links(url TEXT PRIMARY KEY,title TEXT,kind TEXT,created TEXT,updated TEXT)')
        con.execute('INSERT INTO links VALUES (?,?,?,?,?)', (VIDEO, 'Eski kayıt', 'Video / Shorts', '2026-01-01', '2026-01-01'))
        con.commit()
        con.close()
        links = SavedLinks(path)
        self.assertEqual(links.list(group='singles')[0]['title'], 'Eski kayıt')

    def test_deleted_imported_link_does_not_return_on_restart(self):
        from kecload.models import Job
        history = History(self.root / 'history.db')
        history.record(Job(media(), DownloadOptions()))
        path = self.root / 'links.db'
        links = SavedLinks(path)
        links.import_history(history.path)
        links.delete([VIDEO])
        reopened = SavedLinks(path)
        reopened.import_history(history.path)
        self.assertEqual(reopened.list(), [])

    def test_saved_links_persist_deduplicate_and_keep_titles(self):
        store = SavedLinks(self.root / 'links.db')
        store.save_many([('https://youtu.be/abcdefghijk', 'Şarkı')])
        store.save_many([(VIDEO, VIDEO)])
        reopened = SavedLinks(self.root / 'links.db')
        self.assertEqual(len(reopened.list()), 1)
        self.assertEqual(reopened.list()[0]['title'], 'Şarkı')
        self.assertEqual(reopened.list(search='Şarkı')[0]['url'], VIDEO)
        self.assertEqual(reopened.list(search='bulunmayan'), [])

    def test_saved_links_import_history_once_and_survive_clear(self):
        from kecload.models import Job
        history = History(self.root / 'history.db')
        history.record(Job(media(), DownloadOptions()))
        links = SavedLinks(self.root / 'links.db')
        links.import_history(history.path)
        self.assertEqual(len(links.list()), 1)
        history.clear()
        links.import_history(history.path)
        self.assertEqual(len(links.list()), 1)

    def test_history_clear_keeps_media_and_database_usable(self):
        from kecload.models import Job
        history = History(self.root / 'history.db')
        output = self.root / 'keep.mp3'
        output.write_bytes(b'keep this media')
        job = Job(media(), DownloadOptions(), status=Status.DONE, filename=str(output))
        history.record(job)
        self.assertEqual(history.clear(), 1)
        self.assertEqual(history.list(), [])
        self.assertEqual(output.read_bytes(), b'keep this media')
        history.record(job)
        self.assertEqual(len(history.list()), 1)

    def test_legacy_default_filename_migrates(self):
        path = self.root / 'settings.json'
        path.write_text(json.dumps({'options': {'template': '{artist} - {title}'}}), encoding='utf-8')
        options = SettingsStore(path).load().options
        self.assertTrue(options.clean_music_names)
        self.assertEqual(options.template, '{title} - {artist}')

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_settings_roundtrip(self):
        store = SettingsStore(self.root / "settings.json")
        settings = Settings(theme="Light", concurrency=3, accepted_terms=True)
        settings.options.quality = "256"
        settings.options.category = "Türkçe"
        store.save(settings)
        self.assertEqual(asdict(store.load()), asdict(settings))
        self.assertFalse(store.path.with_suffix(".tmp").exists())

    def test_corrupt_settings_preserved(self):
        path = self.root / "settings.json"
        path.write_text("{broken", encoding="utf-8")
        store = SettingsStore(path)
        self.assertEqual(store.load().concurrency, 2)
        self.assertTrue(store.warning)
        self.assertEqual(path.read_text(), "{broken")
        store.save(Settings())  # Happens whenever the app closes.
        self.assertEqual((self.root / "settings.bozuk.json").read_text(), "{broken")

    def test_history_duplicate_only_existing_file_and_quality(self):
        from kecload.models import Job
        history = History(self.root / "history.db")
        path = self.root / "saved.mp3"
        path.touch()
        options = DownloadOptions(folder=str(self.root))
        job = Job(media(), options, status=Status.DONE, filename=str(path))
        history.record(job)
        self.assertEqual(history.find(job.media.id, options), str(path))
        self.assertIsNone(history.find(job.media.id, DownloadOptions(folder=str(self.root), quality="320")))
        self.assertIsNone(history.find(job.media.id, DownloadOptions(folder=str(self.root / "SD"))))
        self.assertEqual(len(history.list()), 1)
        path.unlink()
        self.assertIsNone(history.find(job.media.id, options))

    def test_old_history_is_upgraded_and_h264_request_is_not_a_duplicate(self):
        import sqlite3
        from kecload.models import Job
        path = self.root / "old.db"
        con = sqlite3.connect(path)
        con.execute("""CREATE TABLE history (uid TEXT PRIMARY KEY, media_id TEXT, url TEXT, title TEXT,
            format TEXT, quality TEXT, status TEXT, path TEXT, error TEXT, size INTEGER, created TEXT)""")
        saved = self.root / "video.mp4"
        saved.touch()
        con.execute("INSERT INTO history VALUES ('u',?,'','','MP4','720','Tamamlandı',?,'',0,'2026-01-01')", (media().id, str(saved)))
        con.commit()
        con.close()
        history = History(path)
        plain = DownloadOptions(format="MP4", quality="720", folder=str(self.root))
        compatible = DownloadOptions(format="MP4", quality="720", folder=str(self.root), compatible=True)
        self.assertEqual(history.find(media().id, plain), str(saved))
        self.assertIsNone(history.find(media().id, compatible))
        history.record(Job(media(), compatible, status=Status.DONE, filename=str(saved)))
        self.assertEqual(history.find(media().id, compatible), str(saved))


class ControlledRunner:
    def __init__(self):
        self.release = threading.Event()
        self.started = []
        self.lock = threading.Lock()
        self.fail_id = None

    def run(self, payload, emit, cancel):
        with self.lock:
            self.started.append(payload["media"]["id"])
        while not self.release.wait(.01):
            if cancel.is_set():
                raise Cancelled()
        if cancel.is_set():
            raise Cancelled()
        if payload["media"]["id"] == self.fail_id:
            raise ConnectionError("network failed")
        emit({"type": "progress", "progress": .4, "downloaded": 10, "total": 25, "speed": 5, "eta": 3})
        emit({"type": "processing", "progress": .9})
        emit({"type": "done", "path": "test-only.mp3"})


class QueueTests(unittest.TestCase):
    def test_completed_item_can_be_analyzed_again(self):
        first = self.add(1)
        self.runner.release.set()
        self.manager.start()
        wait_until(lambda: self.status(first) == Status.DONE)
        second = self.add(1)
        self.assertIsNotNone(second)
        self.assertNotEqual(first, second)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.history = History(Path(self.temporary.name) / "history.db")
        self.runner = ControlledRunner()
        self.manager = QueueManager(self.history, concurrency=1, runner=self.runner)
        self.addCleanup(self.manager.close)

    def add(self, index):
        return self.manager.add(media(index), DownloadOptions())

    def status(self, uid):
        with self.manager.lock:
            return self.manager.jobs[uid].status

    def test_switching_format_restores_or_cleans_the_title(self):
        runner = ControlledRunner()
        manager = QueueManager(self.history, 1, runner)
        try:
            raw = Media("abcdefghijk", VIDEO, "Sanatçı - Şarkı (Official Video)", channel="Kanal")
            uid = manager.add(raw, DownloadOptions())
            self.assertEqual((manager.jobs[uid].media.title, manager.jobs[uid].media.artist), ("Şarkı", "Sanatçı"))
            mp4 = DownloadOptions(format="MP4", quality="720")
            self.assertEqual(manager.apply_options(mp4), (1, 0))
            self.assertEqual(manager.jobs[uid].media.title, raw.title)
            manager.apply_options(DownloadOptions())
            self.assertEqual(manager.jobs[uid].media.title, "Şarkı")
            manager.edit(uid, title="Şarkı", year="1999")
            manager.apply_options(mp4)
            self.assertEqual((manager.jobs[uid].media.title, manager.jobs[uid].media.year), (raw.title, "1999"))
            manager.edit(uid, title="Benim adım")
            manager.apply_options(mp4)
            self.assertEqual(manager.jobs[uid].media.title, "Benim adım")
        finally:
            manager.close()

    def test_missing_quality_only_skips_that_item(self):
        manager = QueueManager(self.history, 1, ControlledRunner())
        try:
            low, high = media(1), media(2)
            low.full, low.heights = True, [360]
            high.full, high.heights = True, [360, 1080]
            options = DownloadOptions(format="MP4", quality="1080")
            first, second = manager.add(low, options), manager.add(high, options)
            self.assertEqual(manager.apply_options(options), (1, 1))
            self.assertFalse(manager.jobs[first].selected)
            self.assertIn("360p", manager.jobs[first].error)
            self.assertTrue(manager.jobs[second].selected)
            manager.select(first, True)
            self.assertEqual(manager.apply_options(DownloadOptions(format="MP4", quality="360")), (2, 0))
            self.assertEqual(manager.jobs[first].error, "")
        finally:
            manager.close()

    def test_deduplicate_and_reorder(self):
        first, second = self.add(1), self.add(2)
        self.assertIsNone(self.add(1))
        self.manager.move(second, -1)
        self.assertEqual(self.manager.snapshots()[0]["uid"], second)
        self.assertTrue(self.manager.remove(first))
        self.assertEqual(len(self.manager.snapshots()), 1)

    def test_selection_pause_resume_and_concurrency(self):
        first, second, third = self.add(1), self.add(2), self.add(3)
        self.manager.select(third, False)
        self.manager.start()
        wait_until(lambda: len(self.runner.started) == 1)
        self.assertEqual(self.status(second), Status.QUEUED)
        self.manager.pause()
        self.runner.release.set()
        wait_until(lambda: self.status(first) == Status.DONE)
        time.sleep(.3)
        self.assertEqual(len(self.runner.started), 1)
        self.manager.pause()
        wait_until(lambda: self.status(second) == Status.DONE)
        self.assertEqual(self.status(third), Status.READY)

    def test_cancel_active_and_pending(self):
        first, second = self.add(1), self.add(2)
        self.manager.start()
        wait_until(lambda: len(self.runner.started) == 1)
        self.manager.cancel(second)
        self.manager.cancel(first)
        wait_until(lambda: self.status(first) == Status.CANCELLED)
        self.assertEqual(self.status(second), Status.CANCELLED)
        self.assertEqual(len(self.runner.started), 1)

    def test_failure_does_not_stop_batch_and_retry(self):
        first, second = self.add(1), self.add(2)
        self.runner.fail_id = media(1).id
        self.runner.release.set()
        self.manager.start()
        wait_until(lambda: self.status(second) == Status.DONE)
        self.assertEqual(self.status(first), Status.ERROR)
        self.assertIn("Ağ", self.manager.jobs[first].error)
        self.runner.fail_id = None
        self.manager.retry(first)
        wait_until(lambda: self.status(first) == Status.DONE)

    def test_remove_active_refused_and_close_cancels(self):
        first = self.add(1)
        second = self.add(2)
        self.manager.start()
        wait_until(lambda: len(self.runner.started) == 1)
        self.assertFalse(self.manager.remove(first))
        self.manager.close()
        self.assertEqual(self.status(first), Status.CANCELLED)
        self.assertEqual(self.status(second), Status.CANCELLED)
        self.assertEqual(len(self.history.list()), 2)

    def test_maximum_concurrency(self):
        self.manager.concurrency = 2
        for i in range(5):
            self.add(i)
        self.manager.start()
        wait_until(lambda: len(self.runner.started) == 2)
        time.sleep(.2)
        self.assertEqual(len(self.runner.started), 2)
        self.runner.release.set()
        wait_until(lambda: all(j["status"] == Status.DONE for j in self.manager.snapshots()))


class EngineTests(unittest.TestCase):
    def run_download(self, options, streams):
        """Exercise whole conversion pipeline with local fixture and mocked tools."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        options.folder = str(root / "output")
        source = root / "source.webm"
        source.write_bytes(b"fixture-source")
        info = {"id": "abcdefghijk", "title": "Fixture", "duration": 2,
                "formats": [{"height": 720, "ext": "webm", "acodec": "opus", "vcodec": "vp9"}]}
        commands, events = [], []
        def run(command, **kwargs):
            commands.append(command)
            if "-show_entries" in command:
                return subprocess.CompletedProcess(command, 0, json.dumps({"streams": streams}), "")
            Path(command[-1]).write_bytes(b"converted-fixture")
            return subprocess.CompletedProcess(command, 0, b"", b"")
        with patch("yt_dlp.YoutubeDL") as cls, patch("kecload.engine.shutil.which", return_value="fixture-tool"), patch("kecload.engine.subprocess.run", side_effect=run), patch("kecload.engine.write_tags") as tags:
            ydl = cls.return_value.__enter__.return_value
            ydl.extract_info.return_value = info
            ydl.process_ie_result.return_value = {"filepath": str(source)}
            download({"media": asdict(media()), "options": asdict(options), "work": str(root / "work")}, events.append)
            cls.assert_called_once()
            ydl.extract_info.assert_called_once_with(VIDEO, download=False, process=False)
            ydl.process_ie_result.assert_called_once_with(info, download=True)
        return commands, events, tags

    def test_mp3_conversion_pipeline_uses_requested_bitrate(self):
        commands, events, tags = self.run_download(DownloadOptions(quality="256"), [{"codec_type": "audio", "codec_name": "mp3"}])
        self.assertIn("256k", commands[0])
        self.assertIn("libmp3lame", commands[0])
        tags.assert_called_once()
        self.assertEqual(events[-1]["type"], "staged")
        self.assertTrue(Path(events[-1]["source"]).is_file())

    def test_device_audio_uses_common_sample_rate_and_stereo(self):
        commands, _, _ = self.run_download(DownloadOptions(device=True, device_profile='Telefon / MP3 çalar', quality='128'),
                                           [{'codec_type': 'audio', 'codec_name': 'mp3'}])
        self.assertIn('128k', commands[0])
        self.assertEqual(commands[0][commands[0].index('-ar') + 1], '44100')
        self.assertEqual(commands[0][commands[0].index('-ac') + 1], '2')

    def test_mp4_compatibility_pipeline(self):
        commands, events, _ = self.run_download(DownloadOptions(format="MP4", quality="720", compatible=True),
            [{"codec_type": "audio", "codec_name": "aac"}, {"codec_type": "video", "codec_name": "h264"}])
        self.assertIn("libx264", commands[0])
        self.assertIn("aac", commands[0])
        self.assertEqual(events[-1]["extension"], "mp4")

    def test_mp4_missing_audio_rejected_before_publication(self):
        with self.assertRaisesRegex(ValueError, "ses akışı"):
            self.run_download(DownloadOptions(format="MP4", quality="720"), [{"codec_type": "video", "codec_name": "h264"}])

    def test_compatibility_codec_mismatch_rejected(self):
        with self.assertRaisesRegex(ValueError, "H.264/AAC"):
            self.run_download(DownloadOptions(format="MP4", quality="720", compatible=True),
                [{"codec_type": "audio", "codec_name": "aac"}, {"codec_type": "video", "codec_name": "vp9"}])

    def test_single_analysis_without_network(self):
        info = {"id": "abcdefghijk", "title": "Yetkili test", "channel": "Test", "duration": 12,
                "formats": [{"format_id": "1", "ext": "mp4", "height": 720, "acodec": "aac", "vcodec": "h264", "filesize": 1024}]}
        events = []
        with patch("yt_dlp.YoutubeDL") as cls:
            cls.return_value.__enter__.return_value.extract_info.return_value = info
            analyze(VIDEO, events.append)
        self.assertEqual(events[0]["media"]["title"], "Yetkili test")
        self.assertEqual(events[0]["media"]["heights"], [720])
        self.assertEqual(events[-1]["count"], 1)

    def test_playlist_streams_and_skips_bad_entries(self):
        events = []
        info = {"_type": "playlist", "title": "Test liste", "entries": iter([
            {"id": "abcdefghijk", "title": "Bir", "duration": 1}, None,
            {"id": "12345678901", "title": "İki", "availability": "private"},
            {"id": "12345678902", "title": "Üç", "duration": 3}])}
        with patch("yt_dlp.YoutubeDL") as cls:
            cls.return_value.__enter__.return_value.extract_info.return_value = info
            analyze("https://youtube.com/playlist?list=PLabcdefghijk123", events.append)
        entries = [event["media"] for event in events if event["type"] == "media"]
        self.assertEqual([e["index"] for e in entries], [1, 4])
        self.assertEqual(events[-1]["skipped"], 2)
        self.assertEqual(events[-1]["count"], 2)

    def test_missing_ffmpeg_fails_before_network(self):
        with patch("kecload.engine.shutil.which", return_value=None), patch("yt_dlp.YoutubeDL") as cls:
            with self.assertRaisesRegex(ValueError, "FFmpeg"):
                download({"media": asdict(media()), "options": asdict(DownloadOptions())}, lambda event: None)
            cls.assert_not_called()

    def test_mp4_unavailable_quality(self):
        info = {"id": "abcdefghijk", "title": "Test", "formats": [{"height": 360}]}
        with patch("kecload.engine.shutil.which", return_value="tool"), patch("yt_dlp.YoutubeDL") as cls:
            cls.return_value.__enter__.return_value.extract_info.return_value = info
            with self.assertRaisesRegex(ValueError, "çözünürlük"):
                download({"media": asdict(media()), "options": asdict(DownloadOptions(format="MP4", quality="1080")), "work": str(TEST_TEMP / 'quality-check')}, lambda event: None)

    def test_quality_labels_follow_frame_not_height(self):
        for width, height, expected in [(1920, 1080, 1080), (1080, 1920, 1080), (608, 1080, 720), (1920, 800, 1080),
                                        (854, 480, 480), (480, 360, 360), (256, 144, 144), (3840, 2160, 2160), (None, 720, 720)]:
            with self.subTest(size=(width, height)):
                self.assertEqual(video_quality({"width": width, "height": height, "vcodec": "avc1"}), expected)
        storyboard = {"format_id": "sb0", "width": 48, "height": 27, "vcodec": "none", "acodec": "none"}
        self.assertEqual(Media.from_info({"id": "abcdefghijk", "formats": [storyboard]}).heights, [])

    def test_real_selector_picks_portrait_and_cinema_quality(self):
        from yt_dlp import YoutubeDL
        def video(name, width, height):
            return {"format_id": name, "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": width, "height": height, "url": "x"}
        audio = {"format_id": "a", "ext": "m4a", "vcodec": "none", "acodec": "aac", "url": "x"}
        options = DownloadOptions(format="MP4", quality="1080")
        with YoutubeDL({"quiet": True}) as ydl:
            for formats, expected in [([audio, video("low", 608, 1080), video("full", 1080, 1920)], "full+a"),
                                      ([audio, video("low", 1280, 534), video("full", 1920, 800)], "full+a"),
                                      ([audio, video("low", 1280, 720), video("full", 1920, 1080)], "full+a"),
                                      ([audio, video("low", 1280, 720)], None)]:
                with self.subTest(expected=expected, formats=formats):
                    select = ydl.build_format_selector(format_selector(options, formats))
                    chosen = [f["format_id"] for f in select({"formats": formats, "incomplete_formats": False, "has_merged_format": False})]
                    self.assertEqual(chosen, [expected] if expected else [])

    def test_source_size_uses_selected_streams(self):
        formats = [{"vcodec": "none", "acodec": "none", "height": 27},
                   {"vcodec": "none", "acodec": "opus", "filesize": 10},
                   {"vcodec": "avc1", "acodec": "none", "width": 1280, "height": 720, "filesize": 100},
                   {"vcodec": "avc1", "acodec": "none", "width": 1920, "height": 1080, "tbr": 8}]
        self.assertEqual(source_size(formats, DownloadOptions()), 10)
        self.assertEqual(source_size(formats, DownloadOptions(format="MP4", quality="720")), 110)
        self.assertEqual(source_size(formats, DownloadOptions(format="MP4", quality="best"), 2), 2010)
        self.assertEqual(source_size([], DownloadOptions(format="MP4", quality="720")), 0)

    def test_live_status_blocks_download_and_playlist_entry(self):
        info = {"id": "abcdefghijk", "title": "Canlı", "live_status": "is_live", "formats": []}
        with patch("kecload.engine.shutil.which", return_value="tool"), patch("yt_dlp.YoutubeDL") as cls:
            ydl = cls.return_value.__enter__.return_value
            ydl.extract_info.return_value = info
            with self.assertRaisesRegex(ValueError, "canlı yayın"):
                download({"media": asdict(media()), "options": asdict(DownloadOptions()), "work": str(TEST_TEMP / "live-check")}, lambda event: None)
            ydl.process_ie_result.assert_not_called()
            events = []
            ydl.extract_info.return_value = {"_type": "playlist", "title": "L", "entries": [info]}
            analyze("https://youtube.com/playlist?list=PLabcdefghijk123", events.append)
        self.assertEqual((events[-1]["count"], events[-1]["skipped"]), (0, 1))

    def test_mp3_metadata_roundtrip(self):
        from mutagen.id3 import ID3
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "tags.mp3"
            path.touch()
            item = media()
            item.album, item.year = "Albüm", "2024"
            write_tags(path, item, b"jpeg-test")
            tags = ID3(path)
            self.assertEqual(str(tags["TIT2"]), item.title)
            self.assertEqual(str(tags["TPE1"]), item.artist)
            self.assertEqual(str(tags["TALB"]), "Albüm")
            self.assertEqual(str(tags["TDRC"]), "2024")
            self.assertEqual(tags.getall("APIC")[0].data, b"jpeg-test")
            self.assertEqual(tags.version[:2], (2, 3))
            raw = path.read_bytes()
            self.assertIn(b"TYER", raw)
            self.assertNotIn(b"TDRC", raw)


class ProcessTests(unittest.TestCase):
    def test_pre_cancelled_runner_cleans_private_work(self):
        event = threading.Event()
        event.set()
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"KECLOAD_DATA_DIR": temp}):
            with self.assertRaises(Cancelled):
                ProcessRunner().run({"action": "analyze", "url": "file:///invalid"}, lambda item: None, event)
            self.assertEqual(list((Path(temp) / "temporary").iterdir()), [])

    def test_kill_tree_stops_descendant_heartbeat(self):
        with tempfile.TemporaryDirectory() as temp:
            heartbeat = Path(temp) / "heartbeat.txt"
            script = Path(temp) / "child.py"
            script.write_text("import time\nfrom pathlib import Path\np=Path(" + repr(str(heartbeat)) + ")\nwhile True:\n p.write_text(str(time.monotonic()))\n time.sleep(.05)\n", encoding="utf-8")
            gate = Path(temp) / "gate"
            command = "import subprocess,sys,time; from pathlib import Path; "
            command += "\nwhile not Path(" + repr(str(gate)) + ").exists(): time.sleep(.01)\n"
            command += "subprocess.Popen([sys.executable," + repr(str(script)) + "]); time.sleep(60)"
            kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
            process = subprocess.Popen([sys.executable, "-c", command], **kwargs)
            owned_job = None
            try:
                if os.name == "nt":
                    from kecload.windows_job import WindowsJob
                    owned_job = WindowsJob()
                    owned_job.assign(process)
                gate.touch()
                wait_until(lambda: heartbeat.exists())
                kill_tree(process, owned_job)
                time.sleep(.1)
                first = heartbeat.read_text()
                time.sleep(.2)
                self.assertEqual(first, heartbeat.read_text())
            finally:
                if process.poll() is None:
                    kill_tree(process, owned_job)
                if owned_job:
                    owned_job.close()

    def test_real_worker_invalid_url_without_network(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"KECLOAD_DATA_DIR": temp}):
            with self.assertRaisesRegex(ValueError, "YouTube"):
                ProcessRunner().run({"action": "analyze", "url": "file:///invalid"}, lambda event: None, threading.Event())
            self.assertEqual(list((Path(temp) / "temporary").iterdir()), [])

    def test_kill_own_child(self):
        kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs)
        owned_job = None
        try:
            if os.name == "nt":
                from kecload.windows_job import WindowsJob
                owned_job = WindowsJob()
                owned_job.assign(process)
            kill_tree(process, owned_job)
            self.assertIsNotNone(process.poll())
        finally:
            if process.poll() is None:
                process.kill()
            if owned_job:
                owned_job.close()


class MusicTests(unittest.TestCase):
    def test_playlist_filename_has_no_index(self):
        item = Media('abcdefghijk', VIDEO, 'Şarkı', artist='Sanatçı', playlist='Liste', index=1)
        _, name = destination(item, DownloadOptions())
        self.assertEqual(name, 'Şarkı - Sanatçı')

    def test_title_artist_and_compact_filename(self):
        item = Media('abcdefghijk', VIDEO, 'Müslüm Gürses - Tutamıyorum Zamanı (Official Video) [HD]', channel='paga play')
        cleaned = music_metadata(item)
        self.assertEqual(cleaned.artist, 'Müslüm Gürses')
        self.assertEqual(cleaned.title, 'Tutamıyorum Zamanı')
        _, name = destination(item, DownloadOptions())
        self.assertEqual(name, 'Tutamıyorum Zamanı - Müslüm Gürses')
        self.assertNotIn('abcdefghijk', name)

    def test_explicit_track_metadata_preferred(self):
        item = Media('abcdefghijk', VIDEO, 'Yanlış başlık - Resmi Klip', artist='Gerçek Sanatçı', track='Gerçek Şarkı')
        cleaned = music_metadata(item)
        self.assertEqual((cleaned.title, cleaned.artist), ('Gerçek Şarkı', 'Gerçek Sanatçı'))

    def test_versions_and_manual_edits_preserved(self):
        item = Media('abcdefghijk', VIDEO, 'Sanatçı - Şarkı (Live 2024) (Official Audio)')
        self.assertEqual(music_metadata(item).title, 'Şarkı (Live 2024)')
        item.metadata_edited, item.title, item.track = True, 'Benim başlığım', 'Kaynak şarkı'
        self.assertEqual(music_metadata(item).title, 'Benim başlığım')


class ErrorTests(unittest.TestCase):
    def test_bot_check_is_not_reported_as_private_video(self):
        text = friendly_error(Exception("ERROR: [youtube] x: Sign in to confirm you’re not a bot."))
        self.assertIn("bot doğrulaması", text)
        self.assertEqual(friendly_error(ValueError(text)), text)  # Parent maps the worker's message again.
        self.assertIn("yaş kısıtlı", friendly_error(Exception("Sign in to confirm your age.")))

    def test_http_403_is_actionable(self):
        message = friendly_error(Exception('ERROR: unable to download video data: HTTP Error 403: Forbidden'))
        self.assertIn('HTTP 403', message)
        self.assertIn('yeniden analiz', message)

    def test_common_errors(self):
        for error, text in [(PermissionError(), "yazma"), (OSError(28, "full"), "boş alan"),
                            (Exception("Private video"), "özel"), (Exception("Video unavailable"), "bulunamadı"),
                            (Exception("network timeout"), "Ağ"), (Exception("DRM"), "DRM"),
                            (Exception("Requested format is not available"), "çözünürlük"),
                            (Exception("EJS challenge"), "JavaScript"), (Exception("unknown"), "günlük")]:
            with self.subTest(error=error):
                self.assertIn(text, friendly_error(error))


if __name__ == "__main__":
    unittest.main()
