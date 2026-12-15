"""Deterministic GUI smoke checks, no network or real media downloads."""
from pathlib import Path
import sys
import tempfile
import os
import io
import time
import threading
import shutil
import wave
from dataclasses import asdict
from PIL import Image
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
test_root = Path(__file__).resolve().parent.parent / ".test-data"
test_root.mkdir(exist_ok=True)
temporary = tempfile.TemporaryDirectory(prefix="kecload-ui-", dir=test_root)
os.environ["KECLOAD_DATA_DIR"] = temporary.name

from kecload.storage import Settings, SettingsStore
settings = Settings(accepted_terms=True)
SettingsStore().save(settings)

from kecload.ui import App
from kecload.models import Media, DownloadOptions, Job, Status, DEVICE_PROFILES
from kecload.converter_ui import AUDIO, BATCH, MODES, PAGE, OptionsDialog, read_profiles

app = App()
errors = []
def fail(exc, value, tb):
    errors.append(str(value))
app.report_callback_exception = fail

def pump_until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.update()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('Arayüz beklenen duruma ulaşmadı')

class OfflineRunner:
    def __init__(self):
        self.release = threading.Event()
        self.outputs = []

    def run(self, payload, emit, cancel):
        while not self.release.wait(.01):
            if cancel.is_set():
                from kecload.process import Cancelled
                raise Cancelled()
        output = Path(temporary.name) / (payload['media']['id'] + '.mp3')
        output.write_bytes(b'isolated UI fixture')
        self.outputs.append(output)
        emit({'type': 'done', 'path': str(output)})

def check_converter():
    app.navigate(PAGE)
    page = app.converter_page
    assert tuple(page.tabs.cget("values")) == tuple(MODES)
    if os.name == "nt":
        assert page.drop.hwnd, "Explorer drop handler was not registered"
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pump_until(lambda: bool(page.queue.detection_error))
        assert page.start_button.cget("state") == "disabled"
        return
    pump_until(lambda: page.queue.converter.capabilities is not None)
    local = Path(temporary.name) / "yerel ses.wav"
    with wave.open(str(local), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(b"\0\0" * 12000)
    page.folder.set(str(local.parent / "Dönüştürülenler"))
    page.switch(AUDIO)
    page.dropped([local])
    job, = page.queue.jobs.values()
    pump_until(lambda: job.status == Status.READY)
    assert page.tree.set(job.uid, "input") == "WAV"
    assert page.start_button.cget("state") == "normal"
    page.apply_profile("Yüksek kaliteli ses arşivi")
    with patch("kecload.converter_ui.simpledialog.askstring", return_value="Test cihazı"):
        page.save_profile()
    assert read_profiles(page.profile_path)["Test cihazı"][0] == "FLAC"
    dialog = OptionsDialog(page, page.defaults[AUDIO][1])
    dialog.variables["channels"].set("Mono")
    dialog.apply()
    page.start_button.invoke()
    pump_until(lambda: not page.queue.busy)
    assert job.status == Status.DONE, job.error
    assert job.output.suffix == ".flac"

    app.history.record(Job(Media("local-fixture", "", "Sentetik indirme"), DownloadOptions(),
                           status=Status.DONE, filename=str(local)))
    app.navigate("İndirme Geçmişi")
    pump_until(lambda: any(row["path"] == str(local) for row in app.history_rows.values()))
    uid = next(uid for uid, row in app.history_rows.items() if row["path"] == str(local))
    app.history_tree.selection_set(uid)
    with patch("kecload.ui.tk.Menu") as menu:
        app.download_convert_menu(history=True)
        commands = {call.kwargs["label"]: call.kwargs["command"] for call in menu.return_value.add_command.call_args_list}
        commands["MP3'e dönüştür"]()
    assert app.page == PAGE and page.mode == BATCH
    pump_until(lambda: any(task.status == Status.DONE and task.output.suffix == ".mp3"
                           for task in page.queue.jobs.values()))
    assert local.is_file()
    print("PASS: converter tabs, Windows drop registration, media table, FLAC, profiles and history-to-MP3")


def checks():
    try:
        assert app.start_button.cget('state') == 'disabled'
        assert list(app.nav_buttons) == ['Ana Sayfa', 'Bağlantılarım', 'İndirme Geçmişi', 'Medya Dönüştürücü', 'Ayarlar']
        assert app.heading.cget('text') == 'Video veya müzik indir'
        typed_url = 'https://www.youtube.com/watch?v=zzzzzzzzzzz'
        app.urlbox.insert('1.0', typed_url)
        app._schedule_input_save()
        pump_until(lambda: any(row['url'] == typed_url for row in app.links.list()))
        app.urlbox.delete('1.0', 'end')
        for index in range(235):
            app.manager.add(Media(id=f"test{index:07}", url="https://youtube.com/watch?v=abcdefghijk",
                                  title=f"Arayüz testi {index + 1}", channel="Test kanalı", duration=185), DownloadOptions())
        app._tick()
        assert len(app.tree.get_children()) == 100
        app.paginate(1)
        app._tick()
        assert len(app.tree.get_children()) == 100
        app.paginate(1)
        app._tick()
        assert len(app.tree.get_children()) == 35
        app.select_all(False)
        app._tick()
        assert not any(j["selected"] for j in app.manager.snapshots())
        assert app.selected_ids() == []
        assert app.start_button.cget('state') == 'disabled'
        app.select_all(True)
        app._tick()
        app.update_idletasks()
        assert len(app.selected_ids()) == 235
        assert len(app.tree.selection()) == 35
        assert app.start_button.cget('state') == 'normal'
        app.paginate(-1)
        app._tick()
        app.update_idletasks()
        assert len(app.tree.selection()) == 100
        assert len(app.selected_ids()) == 235
        app.format_var.set("MP4")
        app.change_format("MP4")
        assert app.current_options().quality == "720"
        app.device_var.set(True)
        app.device_changed()
        assert app.current_options().format == "MP3"
        assert app.current_options().quality == "192"
        for profile, bitrate in DEVICE_PROFILES.items():
            app.device_profile_var.set(profile)
            app.profile_changed(profile)
            assert app.current_options().quality == bitrate
        for page in app.nav_buttons:
            app.navigate(page)
            app.update_idletasks()
        app.theme_var.set("Açık")
        app.save_settings(quiet=True)
        assert app.settings.theme == "Light"
        app.geometry("1000x740")
        app.update_idletasks()
        app.navigate("Ana Sayfa")
        app.update_idletasks()
        assert app.tree.winfo_height() >= 50, "Küçük pencerede kuyruk kullanılamıyor"
        app.theme_var.set("Koyu")
        app.save_settings(quiet=True)
        app.navigate("Ana Sayfa")
        app.analysis_options = DownloadOptions()
        image_buffer = io.BytesIO()
        Image.new('RGB', (100, 56), '#7265EC').save(image_buffer, format='JPEG')
        for index in range(3):
            sample = Media(id=f'preview{index:04}', url='https://youtube.com/watch?v=abcdefghijk',
                           title=f'Kapak testi {index}', channel='Test', duration=2, full=True)
            app._handle_event({'type': 'media', 'media': asdict(sample)})
            app._handle_event({'type': 'thumbnail', 'id': sample.id, 'data': image_buffer.getvalue()})
            app.update_idletasks()
        # "Select all" must also select rows for actions on every page.
        app.select_all(True)
        app._tick()
        app.remove()
        app._tick()
        assert not app.manager.snapshots()
        assert app.start_button.cget('state') == 'disabled'

        first_url = 'https://www.youtube.com/watch?v=abcdefghijk'
        second_url = 'https://www.youtube.com/watch?v=12345678901'
        new_url = 'https://www.youtube.com/watch?v=12345678902'
        app.urlbox.insert('1.0', first_url + '\n' + second_url)
        app.analyzing = True
        for video_id, url in [('abcdefghijk', first_url), ('12345678901', second_url)]:
            sample = Media(video_id, url, 'Sanatçı - Şarkı (Official Video)', full=True, duration=1)
            app._handle_event({'type': 'media', 'media': asdict(sample), 'source_url': url})
        assert app.start_button.cget('state') == 'disabled'
        app._handle_event({'type': 'analysis_idle'})
        assert app.start_button.cget('state') == 'normal'
        assert all(job['media']['title'] == 'Şarkı' for job in app.manager.snapshots())
        offline = OfflineRunner()
        app.manager.runner = offline
        with patch('kecload.ui.tools_status', return_value={'ffmpeg': 'fixture', 'ffprobe': 'fixture'}):
            app.start_button.invoke()
        assert app.start_button.cget('state') == 'disabled'
        assert app.urlbox.get('1.0', 'end').strip() == ''
        assert app.current_media is None
        pump_until(lambda: len(app.links.list()) >= 2)
        pump_until(lambda: any(job['status'] == Status.RUNNING for job in app.manager.snapshots()))
        app.urlbox.insert('end', '\n' + new_url)
        offline.release.set()
        pump_until(lambda: all(job['status'] == Status.DONE for job in app.manager.snapshots()))
        app._tick()
        assert app.urlbox.get('1.0', 'end').strip() == new_url
        assert app.current_media is None
        assert app.start_button.cget('state') == 'disabled'

        # Completed direct links, successful playlist selections and failed URLs
        # must be handled without erasing unrelated/new input.
        app.analyzing = True
        sample = Media('12345678902', new_url, 'Yeni şarkı', full=True)
        app._handle_event({'type': 'media', 'media': asdict(sample), 'source_url': new_url})
        app._handle_event({'type': 'analysis_idle'})
        fresh = [job for job in app.manager.snapshots() if job['status'] == Status.READY]
        with app.manager.lock:
            app.manager.jobs[fresh[0]['uid']].status = Status.ERROR
        app._tick()
        assert app.urlbox.get('1.0', 'end').strip() == new_url
        playlist = 'https://www.youtube.com/playlist?list=PLabcdefghijk123'
        app.urlbox.delete('1.0', 'end')
        app.urlbox.insert('1.0', playlist)
        sample = Media('12345678903', 'https://www.youtube.com/watch?v=12345678903', 'Liste parçası')
        app._handle_event({'type': 'media', 'media': asdict(sample), 'source_url': playlist})
        app._tick()  # The start button is refreshed once per event batch.
        fresh = [job for job in app.manager.snapshots() if job['status'] == Status.READY]
        with patch('kecload.ui.tools_status', return_value={'ffmpeg': 'fixture', 'ffprobe': 'fixture'}):
            app.start_button.invoke()
        assert app.urlbox.get('1.0', 'end').strip() == ''
        pump_until(lambda: all(job['status'] != Status.QUEUED and job['status'] != Status.RUNNING for job in app.manager.snapshots()))
        pump_until(lambda: any(row['url'] == playlist for row in app.links.list()))

        app.navigate('Bağlantılarım')
        pump_until(lambda: app.links_tree.exists(first_url))
        app.links_search.insert(0, 'Şarkı')
        app._schedule_links_search()
        pump_until(lambda: not app.links_tree.exists(typed_url))
        app.links_search.delete(0, 'end')
        app.refresh_links()
        pump_until(lambda: app.links_tree.exists(typed_url))
        app.links_tree.selection_set(first_url)
        with patch.object(app, 'clipboard_clear'), patch.object(app, 'clipboard_append') as copy:
            app.copy_saved_link()
            copy.assert_called_once_with(first_url)
        app.use_saved_links()
        assert app.page == 'Ana Sayfa'
        assert app.urlbox.get('1.0', 'end').strip() == first_url

        # Clear only the isolated test history, check cancel and confirm paths.
        app.manager.records.join()
        expected_count = len(app.history.list())
        assert expected_count >= 2
        app.navigate('İndirme Geçmişi')
        pump_until(lambda: bool(app.history_tree.selection()))
        selected = app.history_rows[app.history_tree.selection()[0]]
        assert app.history_open_button.cget('state') == 'normal'
        with patch('kecload.ui.os.startfile') as opener:
            app.history_open_button.invoke()
            opener.assert_called_once_with(str(Path(selected['path']).parent.resolve()), 'open')
        selected_uid = selected['uid']
        app.refresh_history()
        pump_until(lambda: selected_uid in app.history_tree.selection())
        with patch('kecload.ui.messagebox.askyesno', return_value=False):
            app.clear_history()
        assert len(app.history.list()) == expected_count
        with patch('kecload.ui.messagebox.askyesno', return_value=True):
            app.clear_history()
        pump_until(lambda: not app.history.list() and app.clear_history_button.cget('state') == 'normal')
        pump_until(lambda: not app.history_tree.get_children())
        assert all(output.read_bytes() == b'isolated UI fixture' for output in offline.outputs)
        assert app.links.list()
        assert any(row['url'] == first_url for row in app.links.list())

        # Exercise the real analysis callback path with deterministic offline
        # events, then prepare the full playlist or one saved member.
        def analyze_fixture(payload, emit, cancel):
            emit({'type': 'playlist', 'title': 'Kaydedilmiş test listesi', 'count': 2})
            for index, (video_id, url) in enumerate([('abcdefghijk', first_url), ('12345678901', second_url)], 1):
                item = Media(video_id, url, f'Parça {index}', playlist='Kaydedilmiş test listesi', index=index)
                emit({'type': 'media', 'media': asdict(item)})
            emit({'type': 'analysis_done', 'count': 2, 'skipped': 0})
        app.navigate('Ana Sayfa')
        app.urlbox.delete('1.0', 'end')
        app.urlbox.insert('1.0', playlist)
        with patch('kecload.ui.ProcessRunner') as runner:
            runner.return_value.run.side_effect = analyze_fixture
            app.analyze()
            pump_until(lambda: not app.analyzing)
        assert len(app.links.list(playlist_url=playlist)) == 2
        app.navigate('Bağlantılarım')
        app.change_links_group('Oynatma listeleri')
        pump_until(lambda: app.links_tree.exists(playlist))
        assert not app.links_tree.exists(first_url)
        app.links_tree.selection_set(playlist)
        app._links_selection_changed()
        assert app.links_show_button.cget('state') == 'normal'
        app.links_show_button.invoke()
        pump_until(lambda: app.links_tree.exists(first_url) and not app.links_tree.exists(playlist))
        assert app.current_playlist['url'] == playlist
        app.links_tree.selection_set(first_url)
        with patch.object(app, 'analyze') as prepare:
            app.prepare_saved_links()
            prepare.assert_called_once()
        assert app.urlbox.get('1.0', 'end').strip() == first_url
        with patch.object(app, 'analyze') as prepare:
            app.prepare_entire_playlist()
            prepare.assert_called_once()
        assert app.urlbox.get('1.0', 'end').strip() == playlist

        # Delete a member from this playlist only; keep its explicit single.
        app.navigate('Bağlantılarım')
        pump_until(lambda: app.links_tree.exists(first_url))
        app.links_tree.selection_set(first_url)
        with patch('kecload.ui.messagebox.askyesno', return_value=False):
            app.delete_saved_links()
        assert len(app.links.list(playlist_url=playlist)) == 2
        with patch('kecload.ui.messagebox.askyesno', return_value=True):
            app.delete_saved_links()
        pump_until(lambda: len(app.links.list(playlist_url=playlist)) == 1)
        assert any(row['url'] == first_url for row in app.links.list(group='singles'))

        # Bulk playlist deletion must preserve independent singles and files.
        second_playlist = 'https://www.youtube.com/playlist?list=PLabcdefghijk124'
        app.links.save_many([(second_playlist, 'İkinci liste')])
        app.change_links_group('Oynatma listeleri')
        pump_until(lambda: app.links_tree.exists(playlist) and app.links_tree.exists(second_playlist))
        app.links_tree.selection_set((playlist, second_playlist))
        with patch('kecload.ui.messagebox.askyesno', return_value=True):
            app.delete_saved_links()
        pump_until(lambda: not app.links.list(group='playlists'))
        assert any(row['url'] == first_url for row in app.links.list(group='singles'))
        app.change_links_group('Tekli bağlantılar')
        pump_until(lambda: app.links_tree.exists(first_url) and app.links_tree.exists(second_url))
        app.links_tree.selection_set((first_url, second_url))
        with patch('kecload.ui.messagebox.askyesno', return_value=True):
            app.delete_saved_links()
        pump_until(lambda: not any(row['url'] in {first_url, second_url} for row in app.links.list(group='singles')))
        assert all(output.read_bytes() == b'isolated UI fixture' for output in offline.outputs)
        assert not errors, errors
        print("PASS: queue selection/input reset; saved link groups; playlist member persistence; full-list/member preparation; cancel/single/bulk deletion preserving other groups and media; history folders/clear; profiles; themes; resize")
        check_converter()
        assert not errors, errors
    except Exception as exc:
        errors.append(str(exc))
        print("FAIL:", repr(exc))
    finally:
        app.closing = True
        if app.converter_page is not None:
            app.converter_page.begin_close()
            app.converter_page.queue.close()
        for thread in app.background_threads:
            thread.join(timeout=2)
        app.manager.close()
        app.destroy()

app.after(500, checks)
app.mainloop()
temporary.cleanup()
raise SystemExit(bool(errors))
