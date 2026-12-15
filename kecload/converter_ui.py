"""CustomTkinter page for local conversions."""
from __future__ import annotations

from dataclasses import asdict
import json
import logging
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog
import webbrowser

import customtkinter as ctk

from .conversion_queue import ConversionQueue
from .converter import AUDIO_FORMATS, BITRATES, FORMATS, VIDEO_FORMATS, ConversionOptions
from .file_drop import FileDrop
from .files import duration_text, human_bytes
from .models import Status
from .storage import data_directory
from .theme import SELECTED_TEXT, Segmented, icon as theme_icon

PAGE = "Medya Dönüştürücü"
MODES = {
    "Video Dönüştür": ("MP4", VIDEO_FORMATS),
    "Ses Dönüştür": ("MP3", AUDIO_FORMATS),
    "Videodan Ses Çıkar": ("MP3", AUDIO_FORMATS),
    "Toplu Dönüştürme": ("MP4", (*VIDEO_FORMATS, *AUDIO_FORMATS)),
}
VIDEO, AUDIO, EXTRACT, BATCH = MODES
NOKIA = "Nokia 105 4G — TA-1551 DS"
NOKIA_SOURCE = "https://www.hmd.com/en_int/support/nokia-105-4g-user-guide/keys-and-parts"
PROFILES = {
    "Windows": ("MP4", ConversionOptions(video_codec="h264", audio_kbps=192, channels=2)),
    "Android": ("MP4", ConversionOptions(video_codec="h264", resolution=(1920, 1080), audio_kbps=128, channels=2)),
    "iPhone": ("MP4", ConversionOptions(video_codec="h264", resolution=(1920, 1080), audio_kbps=192, channels=2)),
    "Eski telefonlar (genel)": ("3GP", ConversionOptions(video_codec="mpeg4", resolution=(320, 240), fps=15,
                                                        video_kbps=180, audio_kbps=64, sample_rate=22050, channels=1)),
    "Televizyon (genel)": ("MP4", ConversionOptions(video_codec="h264", resolution=(1920, 1080), audio_kbps=192,
                                                    sample_rate=48000, channels=2)),
    "Web için optimize edilmiş video": ("MP4", ConversionOptions(video_codec="h264", resolution=(1280, 720),
                                                                audio_kbps=128, channels=2, web=True)),
    "Yüksek kaliteli ses arşivi": ("FLAC", ConversionOptions(lossless=True)),
}
CODECS = {
    "Otomatik (akıllı kopyalama)": "auto", "Yalnızca kopyala": "copy", "H.264": "h264", "H.265 / HEVC": "hevc",
    "AV1": "av1", "MPEG-2": "mpeg2video", "VP9": "vp9", "MPEG-4": "mpeg4",
}
QUALITIES = {"Otomatik": "auto", "Küçük dosya": "small", "Dengeli": "balanced",
             "Yüksek kalite": "high", "En yüksek kalite": "max", "Özel ayarlar": "custom"}
RESOLUTIONS = {"Orijinal": None, **{f"{height}p": (round(height * 16 / 9), height)
                                   for height in (240, 360, 480, 720, 1080, 1440)},
               "2160p (4K)": (3840, 2160), "Özel çözünürlük": None}
CHANNELS = {"Kaynak": None, "Mono": 1, "Stereo": 2}


def read_profiles(path):
    profiles = {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        for name, entry in raw.items():
            try:
                target, fields = entry
                if name in PROFILES or name == NOKIA or target not in FORMATS:
                    continue
                if fields.get("resolution"):
                    fields["resolution"] = tuple(fields["resolution"])
                options = ConversionOptions(**fields)
                options.validate()
                profiles[name] = target, options
            except (ValueError, TypeError, AttributeError):
                logging.warning("Geçersiz dönüştürücü profili: %s", name)
    except FileNotFoundError:
        pass
    except (ValueError, AttributeError, OSError):
        logging.exception("Dönüştürücü profilleri okunamadı")
    return profiles


def write_profiles(path, profiles):
    data = {name: [target, asdict(options)] for name, (target, options) in profiles.items()}
    with tempfile.TemporaryDirectory(prefix=".profiles-", dir=path.parent) as temporary:
        staged = Path(temporary) / path.name
        staged.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        staged.replace(path)


class ConverterPage(ctk.CTkFrame):
    def __init__(self, app, parent, card_color):
        super().__init__(parent, fg_color=card_color, corner_radius=14)
        self.app = app
        self.queue = ConversionQueue()
        self.mode = VIDEO
        self.defaults = {mode: (target, ConversionOptions()) for mode, (target, _) in MODES.items()}
        self.folder = tk.StringVar(master=self, value=str(Path(app.settings.options.folder) / "Dönüştürülenler"))
        self.profile_path = data_directory() / "conversion-profiles.json"
        self.profiles = read_profiles(self.profile_path)
        self.quick = set()
        self.choose_after_probe = None
        self._poll_id = None
        self._row_values = {}
        self.drop = None
        self._build()

    def _button(self, parent, title, command, width, **kwargs):
        return self.app.button(parent, title, command, width=width, **kwargs)

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(5, weight=1)
        self.tabs = Segmented(self, values=list(MODES), command=self.switch, height=38,
                                           font=ctk.CTkFont(family="Segoe UI", size=13))
        self.tabs.set(self.mode)
        self.tabs.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 10))

        controls = ctk.CTkFrame(self, fg_color="transparent")
        controls.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 8))
        self._button(controls, "Dosya ekle", self.choose_files, 120, icon="add", height=40).pack(side="left", padx=(0, 8))
        self.target_button = self._button(controls, "", lambda: self.format_menu(), 140, icon="down", compound="right", height=40)
        self.target_button.pack(side="left", padx=(0, 8))
        self.profile_button = self._button(controls, "Hazır ayarlar", self.profile_menu, 130, icon="down", compound="right", height=40)
        self.profile_button.pack(side="left", padx=(0, 8))
        self._button(controls, "Ayarlar", self.edit_options, 100, icon="settings", height=40).pack(side="left")
        self.start_button = self._button(controls, "Dönüştür", self.start, 140, primary=True, icon="convert", height=40, state="disabled")
        self.start_button.pack(side="right")

        location = ctk.CTkFrame(self, fg_color="transparent")
        location.grid(row=2, column=0, sticky="ew", padx=18, pady=(0, 8))
        self.app.label(location, "Kayıt klasörü", muted=True).pack(side="left", padx=(0, 10))
        self._button(location, "Aç", self.open_folder, 50).pack(side="right")
        self._button(location, "Klasör seç", self.choose_folder, 112, icon="folder").pack(side="right", padx=8)
        ctk.CTkEntry(location, textvariable=self.folder, height=36).pack(side="left", expand=True, fill="x")

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 4))
        self.note = self.app.label(actions, "", 12, muted=True, anchor="w")
        self.note.pack(side="left")
        self.more_button = self._button(actions, "Diğer", self.more_menu, 84, icon="more", height=32)
        self.more_button.pack(side="right")
        self._button(actions, "Listeden kaldır", self.remove, 130, icon="delete", height=32).pack(side="right", padx=6)
        self.row_format_button = self._button(actions, "Dosyaya özel biçim", lambda: self.format_menu(True), 140, height=32)
        self.row_format_button.pack(side="right")

        columns = [
            ("input", "Giriş", 70), ("target", "Çıkış", 70), ("size", "Boyut", 85), ("duration", "Süre", 70),
            ("status", "Durum", 150), ("percent", "%", 55), ("eta", "Kalan", 75),
        ]
        holder, self.tree = self.app.table(self, [col[0] for col in columns], selectmode="extended")
        holder.grid(row=5, column=0, sticky="nsew", padx=(18, 10))
        self.tree.heading("#0", text="Dosya", anchor="w")
        self.tree.column("#0", width=195, minwidth=150)
        for key, label, width in columns:
            self.tree.heading(key, text=label, anchor="w")
            self.tree.column(key, width=width, minwidth=width, stretch=False)
        self.tree.bind("<<TreeviewSelect>>", lambda event: self.refresh_detail())
        self.tree.bind("<Double-1>", lambda event: self.show_detail() if self.tree.identify_row(event.y) else None)
        self.tree.bind("<Control-a>", self.select_all)
        self.empty_state = ctk.CTkFrame(holder, fg_color="transparent")
        self.app.label(self.empty_state, "", image=theme_icon("add", SELECTED_TEXT, 34)).pack(pady=(0, 8))
        self.app.label(self.empty_state, "Dosyalarını buraya sürükle", 15, True).pack()
        self.app.label(self.empty_state, "veya “Dosya ekle” düğmesine bas.", 12, muted=True).pack()
        self.summary = self.app.label(self, "", 12, muted=True, anchor="w")
        self.summary.grid(row=6, column=0, sticky="ew", padx=18, pady=(8, 0))
        self.detail = self.app.label(self, "", 12, anchor="w")
        self.detail.grid(row=7, column=0, sticky="ew", padx=18, pady=(0, 12))
        self.refresh()

    def more_menu(self):
        self.app.menu([("Yeniden dene", self.retry), ("Yeni ayarlarla hazırla", self.reset), ("Bu dönüştürmeyi iptal et", self.cancel),
                       ("Dosya ayrıntıları", self.show_detail), None, ("Biçim uyumluluğunu göster", self.show_compatibility),
                       ("Tüm dönüştürmeleri iptal et", self.cancel_all)], self.more_button)

    def activate(self):
        if self.drop is None:
            self.drop = FileDrop(self.app, self.dropped)
            self.queue.discover()
            self._poll()
        self.refresh()

    def switch(self, mode):
        if mode != self.mode:
            self.mode = mode
            self.tabs.set(mode)
            self.tree.delete(*self.tree.get_children())
            self._row_values.clear()
        self.refresh()

    def dropped(self, paths):
        if not self.app.closing and self.app.page == PAGE:
            self.add_paths(paths)

    def choose_files(self):
        paths = filedialog.askopenfilenames(parent=self.app, title="Yerel medya dosyalarını ekle",
                                             filetypes=[("Medya", " ".join(f"*.{f.lower()}" for f in FORMATS)),
                                                        ("Tüm dosyalar", "*.*")])
        self.add_paths(paths)

    def choose_folder(self):
        path = filedialog.askdirectory(parent=self.app, title="Dönüştürme çıkış klasörü", mustexist=False)
        if path:
            self.folder.set(path)

    def open_folder(self):
        jobs = self.selected()
        if jobs and jobs[0].output:
            self.app.open_folder(jobs[0].output.parent)
        elif self.folder.get().strip():
            self.app.open_folder(Path(self.folder.get().strip()).expanduser())

    def add_paths(self, paths, target=None, quick=False):
        known = {os.path.normcase(os.path.abspath(job.path)): job for job in self.queue.jobs.values()
                 if job.mode == self.mode and job.status not in (Status.DONE, Status.CANCELLED)}
        added = []
        for path in paths:
            key = os.path.normcase(os.path.abspath(path))
            if key in known and not quick:
                added.append(known[key])
                continue
            job = self.queue.add(path, self.mode, target)
            known[key] = job
            added.append(job)
            if quick:
                self.quick.add(job.uid)
        self.refresh()
        return added

    def from_download(self, path, target=None, immediate=False, choose=False):
        self.switch(VIDEO if target == "MP4" else BATCH)
        job, = self.add_paths([path], target, quick=immediate)
        self.tree.selection_set(job.uid)
        self.tree.see(job.uid)
        if choose:
            self.choose_after_probe = job.uid

    def selected(self):
        return [self.queue.jobs[uid] for uid in self.tree.selection() if uid in self.queue.jobs]

    def select_all(self, event):
        self.tree.selection_set(self.tree.get_children())
        return "break"

    def _reason(self, target, options, job=None):
        if self.queue.detection_error:
            return self.queue.detection_error
        if job and job.info:
            if job.mode == AUDIO and job.info.video:
                return "Bu dosya video içeriyor. Videodan Ses Çıkar veya Toplu Dönüştürme sekmesini kullanın."
            if job.mode == EXTRACT and not job.info.video:
                return "Videodan ses çıkarmak için video içeren bir dosya seçin."
        return self.queue.converter.availability(target, options, job.info if job else None)

    def _common_reason(self, target, options):
        reason = self._reason(target, options)
        if reason and self.queue.converter.capabilities:
            # An installed encoder isn't needed for a source that can be remuxed.
            for job in self.queue.jobs.values():
                if job.mode == self.mode and job.info and not self._reason(target, options, job):
                    return ""
        return reason

    def format_menu(self, per_file=False):
        selected = self.selected()
        if per_file and (not selected or any(j.status != Status.READY for j in selected)):
            self.app.status("Çıkış formatını değiştirmek için hazır bir dosya seçin.")
            return
        target, options = self.defaults[self.mode]
        button = self.row_format_button if per_file else self.target_button
        entries = [("Ortak biçimi kullan", lambda: self.set_format(None, selected)), None] if per_file else []
        for name in MODES[self.mode][1]:
            reason = (next((reason for job in selected if (reason := self._reason(name, options, job))), "")
                      if per_file else self._common_reason(name, options))
            label = name if not reason else f"{name}  ·  {reason}"
            entries.append((label[:125], lambda fmt=name: self.set_format(fmt, selected if per_file else None),
                            "disabled" if reason else "normal"))
        self.app.menu(entries, button)

    def set_format(self, target, jobs=None):
        if jobs is None:
            self.defaults[self.mode] = target, self.defaults[self.mode][1]
        else:
            for job in jobs:
                job.override = target
                job.error = ""
        self.refresh()

    def show_compatibility(self):
        target, options = self.defaults[self.mode]
        selected = self.selected()
        job = selected[0] if len(selected) == 1 else None
        popup = ctk.CTkToplevel(self)
        popup.title("FFmpeg uyumluluğu")
        self.app.brand_window(popup)
        popup.geometry("650x640")
        popup.transient(self.app)
        text = ctk.CTkTextbox(popup, wrap="word")
        text.pack(expand=True, fill="both", padx=14, pady=14)
        text.insert("end", "Çıktı formatları · geçerli ayarlar\n\n")
        for name in MODES[self.mode][1]:
            reason = self._reason(name, options, job) if job else self._common_reason(name, options)
            text.insert("end", f"{name}  —  {reason or 'Kullanılabilir'}\n")
        if target in VIDEO_FORMATS:
            from dataclasses import replace
            text.insert("end", f"\n{target} için video codec’leri\n\n")
            for label, codec in CODECS.items():
                reason = self._reason(target, replace(options, video_codec=codec), job)
                text.insert("end", f"{label}  —  {reason or 'Kullanılabilir'}\n")
        text.configure(state="disabled")

    def profile_menu(self):
        self.app.menu([*((name, lambda value=name: self.apply_profile(value)) for name in (*PROFILES, *self.profiles)), None,
                       (NOKIA, self.nokia_info, "disabled"), ("Nokia profil bilgisi", self.nokia_info), None,
                       ("Geçerli ayarları kaydet…", self.save_profile)], self.profile_button)

    def nokia_info(self):
        if messagebox.askyesno(NOKIA, "HMD kılavuzu TA-1551 modelini listeliyor. Video oynatma biçimi, codec ve azami "
                               "çözünürlük için model bazında doğrulanmış değerler bulunamadı. Profil pasif.\n\n"
                               "HMD kılavuzunu açmak ister misin?", parent=self.app):
            webbrowser.open(NOKIA_SOURCE)

    def apply_profile(self, name):
        target, options = (PROFILES | self.profiles)[name]
        mode = self.mode if target in MODES[self.mode][1] else BATCH
        self.defaults[mode] = target, options
        self.switch(mode)
        self.app.status(f"{name} profili uygulandı. Dosyaya özel format seçimleri korunur.")

    def save_profile(self):
        name = simpledialog.askstring("Cihaz profili", "Profil adı", parent=self.app)
        name = name.strip() if name else ""
        if not name:
            return
        if len(name) > 70 or name in PROFILES or name == NOKIA:
            messagebox.showerror("Cihaz profili", "En fazla 70 karakterlik farklı bir profil adı seçin.", parent=self.app)
            return
        if name in self.profiles and not messagebox.askyesno("Cihaz profili", f"“{name}” güncellensin mi?", parent=self.app):
            return
        profiles = self.profiles | {name: self.defaults[self.mode]}
        try:
            write_profiles(self.profile_path, profiles)
        except OSError as exc:
            messagebox.showerror("Cihaz profili", str(exc), parent=self.app)
            return
        self.profiles = profiles
        self.app.status(f"{name} profili kaydedildi.")

    def edit_options(self):
        OptionsDialog(self, self.defaults[self.mode][1])

    def set_options(self, options):
        self.defaults[self.mode] = self.defaults[self.mode][0], options
        self.refresh()

    def start(self):
        folder = self.folder.get().strip()
        if not folder:
            self.app.status("Bir çıkış klasörü seçin.")
            return
        common, options = self.defaults[self.mode]
        count = rejected = 0
        for job in self.queue.jobs.values():
            if job.mode != self.mode or job.status != Status.READY:
                continue
            target = job.override or common
            job.error = self._reason(target, options, job)
            if job.error:
                rejected += 1
                continue
            self.queue.enqueue(job, target, options, folder)
            count += 1
        self.app.status(f"{count} dosya sıraya alındı." + (f" {rejected} dosyada uyumsuz ayar var." if rejected else ""))
        self.refresh()

    def retry(self):
        for job in self.selected():
            self.queue.retry(job)
        self.refresh()

    def reset(self):
        for job in self.selected():
            self.queue.reset(job)
        self.refresh()

    def remove(self):
        for job in self.selected():
            self.quick.discard(job.uid)
            self.queue.remove(job)
        self.refresh()

    def cancel(self):
        for job in self.selected():
            self.quick.discard(job.uid)
            self.queue.cancel(job)
        self.refresh()

    def cancel_all(self):
        self.quick.clear()
        for job in self.queue.jobs.values():
            self.queue.cancel(job)
        self.refresh()

    def _poll(self):
        self.queue.poll()
        if self.queue.converter.capabilities or self.queue.detection_error:
            for uid in list(self.quick):
                job = self.queue.jobs.get(uid)
                if job and job.status == "İnceleniyor":
                    continue
                self.quick.discard(uid)
                if job and job.status == Status.READY:
                    options = ConversionOptions(audio_kbps=192) if job.override == "MP3" else ConversionOptions()
                    job.error = self._reason(job.override, options, job)
                    folder = self.folder.get().strip()
                    if not job.error and folder:
                        self.queue.enqueue(job, job.override, options, folder)
                    elif not folder:
                        job.error = "Bir çıkış klasörü seçin."
        if self.app.page == PAGE:
            self.refresh()
        if self.choose_after_probe:
            job = self.queue.jobs.get(self.choose_after_probe)
            if not job or job.status != "İnceleniyor":
                self.choose_after_probe = None
                if (job and job.status == Status.READY and self.app.page == PAGE
                        and self.mode == job.mode and self.tree.selection() == (job.uid,)):
                    self.format_menu(True)
        self._poll_id = self.after(180, self._poll)

    def refresh(self):
        target, options = self.defaults[self.mode]
        if self.target_button.cget("text") != f"Biçim: {target}":
            self.target_button.configure(text=f"Biçim: {target}")
        jobs = [job for job in self.queue.jobs.values() if job.mode == self.mode]
        wanted = {job.uid for job in jobs}
        for uid in self._row_values.keys() - wanted:
            self.tree.delete(uid)
            del self._row_values[uid]
        for job in jobs:
            info, progress = job.info, job.progress
            state = job.status
            if job.status == Status.PROCESSING:
                state = "İptal ediliyor" if job.cancel.is_set() else progress.phase if progress else job.status
            elif job.status == Status.READY and job.error:
                state = "Ayar uyumsuz"
            values = (
                info.label if info else "—", job.request[0] if job.request else job.override or target,
                human_bytes(info.size if info else None), duration_text(info.duration) if info and info.duration else "—",
                state, f"{progress.percent:.0f}" if progress and progress.percent is not None else "—",
                duration_text(progress.eta) if progress and progress.eta is not None and job.status == Status.PROCESSING else "—",
            )
            tag = {Status.DONE: "success", Status.ERROR: "danger", Status.CANCELLED: "warning",
                   Status.PROCESSING: "active"}.get(job.status, "warning" if job.error else "")
            if job.uid not in self._row_values:
                self.tree.insert("", "end", iid=job.uid, text=job.path.name, values=values, tags=(tag,))
            elif values != self._row_values[job.uid]:
                self.tree.item(job.uid, values=values, tags=(tag,))
            self._row_values[job.uid] = values
        busy = sum(job.status in (Status.PROCESSING, Status.QUEUED) for job in self.queue.jobs.values())
        done = sum(job.status == Status.DONE for job in jobs)
        errors = sum(job.status == Status.ERROR or bool(job.error) for job in jobs)
        self.summary.configure(text=f"{len(jobs)} dosya  ·  {done} tamamlandı  ·  {errors} sorunlu  ·  {busy} işlem sürüyor veya bekliyor" if jobs or busy else "")
        if jobs and self.empty_state.winfo_manager():
            self.empty_state.place_forget()
        elif not jobs and not self.empty_state.winfo_manager():
            self.empty_state.place(relx=.5, rely=.55, anchor="center")
        note = self.queue.detection_error or ("" if self.queue.converter.capabilities else "FFmpeg özellikleri taranıyor…")
        self.note.configure(text=note[:70])
        ready = self.queue.converter.capabilities and not self.queue.detection_error and any(
            job.status == Status.READY for job in jobs)
        self.app.enable_primary(self.start_button, ready)
        self.refresh_detail()

    def refresh_detail(self):
        selected = self.selected()
        detail = ""
        if selected:
            job = selected[0]
            detail = str(job.output or job.error or job.path)
            if job.info and job.status == Status.READY and not job.error:
                common, options = self.defaults[self.mode]
                try:
                    size = self.queue.converter.estimate(job.override or common, options, job.info)
                except ValueError as exc:
                    detail = str(exc)
                else:
                    if size is not None:
                        detail = f"Tahmini çıktı {human_bytes(size)}  ·  {job.path}"
                    else:
                        detail = f"Çıktı boyutu önceden belirlenemiyor  ·  {job.path}"
        self.detail.configure(text=detail.replace("\n", " ")[:125])

    def show_detail(self):
        selected = self.selected()
        if selected:
            job = selected[0]
            info = job.info
            media = ""
            if info:
                codecs = " / ".join(stream.codec for stream in (info.video, info.audio) if stream)
                media = f"Codec: {codecs}" + (f"\nÇözünürlük: {info.video.width}×{info.video.height}" if info.video else "")
            messagebox.showinfo(job.path.name, "\n\n".join(filter(None, [str(job.path), job.status, media,
                                                                        str(job.output or ""), job.error])),
                                parent=self.app)

    def begin_close(self):
        if self.drop is not None:
            self.drop.close()
        if self._poll_id is not None:
            self.after_cancel(self._poll_id)


class OptionsDialog(ctk.CTkToplevel):
    def __init__(self, page, options):
        super().__init__(page)
        self.page = page
        self.variables = {}
        self.title("Dönüştürme ayarları")
        page.app.brand_window(self)
        self.geometry("660x620")
        self.minsize(520, 440)
        self.transient(page.app)
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=14, pady=12)
        page._button(footer, "Uygula", self.apply, 85, primary=True).pack(side="right")
        page._button(footer, "Varsayılanlar", self.reset, 110).pack(side="left")
        self.body = ctk.CTkScrollableFrame(self)
        self.body.pack(expand=True, fill="both", padx=14, pady=(12, 0))
        self.body.grid_columnconfigure(1, weight=1)
        self.row = 0
        self._build(options)
        self.wait_visibility()
        self.grab_set()

    def _add(self, key, title, value, choices=None, checkbox=False):
        variable = tk.BooleanVar(self, value=value) if checkbox else tk.StringVar(self, value="" if value is None else str(value))
        self.variables[key] = variable
        self.page.app.label(self.body, title, 12, anchor="w").grid(row=self.row, column=0, sticky="w", padx=8, pady=3)
        if checkbox:
            widget = ctk.CTkCheckBox(self.body, text="", variable=variable, width=32)
        elif choices:
            widget = ctk.CTkOptionMenu(self.body, values=list(choices), variable=variable)
        else:
            widget = ctk.CTkEntry(self.body, textvariable=variable)
        widget.grid(row=self.row, column=1, sticky="ew", padx=8, pady=3)
        self.row += 1

    def _section(self, title):
        self.page.app.label(self.body, title, 14, True).grid(row=self.row, column=0, columnspan=2,
                                                            sticky="w", padx=8, pady=(12, 4))
        self.row += 1

    def _build(self, options):
        for child in self.body.winfo_children():
            child.destroy()
        self.variables.clear()
        self.row = 0
        show_video = self.page.mode in (VIDEO, BATCH)
        if show_video:
            self._section("Video")
            self._add("codec", "Video codec", next((k for k, v in CODECS.items() if v == options.video_codec), "Otomatik (akıllı kopyalama)"), CODECS)
            resolution = next((k for k, v in RESOLUTIONS.items() if v == options.resolution), "Özel çözünürlük")
            self._add("resolution", "Çözünürlük (görüntü oranı korunur)", resolution, RESOLUTIONS)
            self._add("width", "Özel genişlik (px)", options.resolution[0] if options.resolution else None)
            self._add("height", "Özel yükseklik (px)", options.resolution[1] if options.resolution else None)
            self._add("quality", "Kalite", next(k for k, v in QUALITIES.items() if v == options.quality), QUALITIES)
            self._add("video_kbps", "Video bit hızı (kbps, isteğe bağlı)", options.video_kbps)
            self._add("fps", "Kare hızı (fps, isteğe bağlı)", options.fps)
            self._add("rotation", "Döndürme (saat yönü)", options.rotation, ("0", "90", "180", "270"))
            self._add("mute", "Video çıktısında sesi kaldır", options.mute, checkbox=True)
            self._add("gpu", "GPU kodlayıcıyı dene", options.gpu, checkbox=True)
            self._add("web", "MP4’ü hızlı başlatmaya hazırla", options.web, checkbox=True)
        self._section("Ses")
        bitrates = ["Otomatik", *map(str, BITRATES), "Kayıpsız"]
        self._add("audio_kbps", "Ses bit hızı (kbps)", "Kayıpsız" if options.lossless else options.audio_kbps or "Otomatik", bitrates)
        self._add("sample_rate", "Örnekleme hızı (Hz, isteğe bağlı)", options.sample_rate)
        self._add("channels", "Kanal", next(k for k, v in CHANNELS.items() if v == options.channels), CHANNELS)
        self._add("volume", "Ses seviyesi (%)", f"{options.volume * 100:g}")
        self._add("fade_in", "Açılış geçişi (sn)", options.fade_in or None)
        self._add("fade_out", "Kapanış geçişi (sn)", options.fade_out or None)
        self._section("Kesme ve sıkıştırma")
        self._add("start", "Başlangıç (sn veya ss:dd:ss)", options.start or None)
        self._add("end", "Bitiş (sn veya ss:dd:ss)", options.end)
        self._add("compress", "Dosya boyutunu küçült", options.compress, checkbox=True)

    def reset(self):
        self._build(ConversionOptions())

    def apply(self):
        def get(key):
            return self.variables[key].get()

        def integer(key):
            return int(get(key)) if get(key).strip() else None

        def decimal(key):
            return float(get(key).replace(",", ".")) if get(key).strip() else None

        def seconds(key):
            parts = get(key).strip().replace(",", ".").split(":")
            if parts == [""]:
                return None
            if len(parts) > 3 or any(not part.isdecimal() for part in parts[:-1]):
                raise ValueError("Zamanı saniye veya saat:dakika:saniye biçiminde girin.")
            return sum(float(part) * 60 ** index for index, part in enumerate(reversed(parts)))

        try:
            fields = {}
            if "codec" in self.variables:
                resolution = RESOLUTIONS[get("resolution")]
                if get("resolution") == "Özel çözünürlük":
                    resolution = integer("width"), integer("height")
                fields = dict(video_codec=CODECS[get("codec")], resolution=resolution,
                              quality=QUALITIES[get("quality")], video_kbps=integer("video_kbps"),
                              fps=decimal("fps"), rotation=int(get("rotation")), mute=get("mute"),
                              gpu=get("gpu"), web=get("web"))
            bitrate = get("audio_kbps")
            options = ConversionOptions(**fields, audio_kbps=int(bitrate) if bitrate.isdigit() else None,
                                        sample_rate=integer("sample_rate"), channels=CHANNELS[get("channels")],
                                        volume=(decimal("volume") if get("volume").strip() else 100) / 100,
                                        start=seconds("start") or 0, end=seconds("end"),
                                        fade_in=decimal("fade_in") or 0, fade_out=decimal("fade_out") or 0,
                                        compress=get("compress"), lossless=bitrate == "Kayıpsız")
            options.validate()
        except ValueError as exc:
            messagebox.showerror("Dönüştürme ayarları", str(exc), parent=self)
            return
        self.page.set_options(options)
        self.destroy()

