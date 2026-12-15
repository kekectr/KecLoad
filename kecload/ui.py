from __future__ import annotations

from copy import deepcopy
import io
import logging
import os
from pathlib import Path
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

import customtkinter as ctk
from PIL import Image, ImageTk

from . import __version__
from .converter_ui import ConverterPage, PAGE as CONVERTER_PAGE
from .engine import cover_bytes, tools_status
from .errors import friendly_error
from .files import duration_text, human_bytes
from .models import ACTIVE, DEVICE_PROFILES, DownloadOptions, Media, MP3_QUALITIES, MP4_QUALITIES, Status
from .links import SavedLinks
from .process import Cancelled, ProcessRunner
from .queue_manager import QueueManager
from .storage import History, SettingsStore, data_directory
from .theme import (ACCENT, BG, CARD, DANGER, FIELD, MUTED, HOVER, SELECTED, SELECTED_TEXT, SIDEBAR, SOFT, SOFT_HOVER,
                    SUCCESS, TEXT, WARNING, Segmented, Switch, apply_widget_theme, glyph, icon as theme_icon)
from .urls import parse_urls, remove_completed_urls

FORMAT_LABELS = {"MP3": "Müzik (MP3)", "MP4": "Video (MP4)"}
QUALITY_HINTS = {"128": "Küçük dosya", "192": "Önerilen", "320": "En yüksek", "360": "Küçük dosya",
                 "720": "Önerilen", "1080": "Full HD"}
LINK_HINT = "YouTube videosu, Shorts veya oynatma listesi"
HISTORY_HINT = "Klasörünü açmak için tamamlanmış bir kayıt seç."
STATUS_TAGS = {Status.DONE: "success", Status.SKIPPED: "success", Status.ERROR: "danger", Status.CANCELLED: "warning",
               Status.RUNNING: "active", Status.PROCESSING: "active"}
PAGE_SIZE = 100
ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "assets"
ICON = ASSETS / "kecload.ico"


class App(ctk.CTk):
    def __init__(self):
        self.store = SettingsStore()
        self.settings = self.store.load()
        ctk.set_appearance_mode(self.settings.theme)
        apply_widget_theme()
        super().__init__()
        self.title("KecLoad · Medya İndirme ve Dönüştürme")
        if os.name == "nt" and ICON.is_file():
            self.iconbitmap(str(ICON))
        self.geometry("1280x900")
        self.minsize(1000, 740)
        self.configure(fg_color=BG)
        self.history = History()
        self.links = SavedLinks()
        self.manager = QueueManager(self.history, self.settings.concurrency)
        self.events = queue.Queue(maxsize=600)
        self.analysis_cancel = threading.Event()
        self.analysis_thread = None
        self.analyzing = False
        self.action_selection = set()
        self.job_sources = {}
        self.history_revision = 0
        self.links_revision = 0
        self.current_playlist = None
        self.links_rows = {}
        self.input_save_after = None
        self.links_search_after = None
        self.background_threads = []
        self.closing = False
        self.page = "Ana Sayfa"
        self.queue_page = 0
        self.last_rows = {}
        self.current_media = None
        self.thumb_reference = None
        self.option_vars = {}
        self._layout()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(150, self._tick)
        self.after(300, self._first_run)
        self._background(self._import_history_links)

    def report_callback_exception(self, exc, value, traceback):
        logging.error("Arayüz hatası", exc_info=(exc, value, traceback))
        messagebox.showerror("KecLoad", friendly_error(value), parent=self)

    def brand_window(self, window):
        """CTkToplevel installs its own icon after 200 ms; replace it with ours."""
        def apply():
            if window.winfo_exists():
                window.iconbitmap(str(ICON))
        if os.name == "nt" and ICON.is_file():
            self.after(250, apply)

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        if getattr(self, "tables_ready", False):
            self.style_tree()

    def label(self, parent, text, size=13, bold=False, muted=False, **kwargs):
        kwargs.setdefault("text_color", MUTED if muted else TEXT)
        return ctk.CTkLabel(parent, text=text, font=ctk.CTkFont(family="Segoe UI", size=size,
                           weight="bold" if bold else "normal"), **kwargs)

    def button(self, parent, text, command, primary=False, icon=None, **kwargs):
        options = {"height": 36, "corner_radius": 8,
                   "fg_color": ACCENT if primary else SOFT, "hover_color": HOVER if primary else SOFT_HOVER,
                   "text_color": "#FFFFFF" if primary else TEXT,
                   "text_color_disabled": ("#93A1B8", "#5F7190"),
                   "font": ctk.CTkFont(family="Segoe UI", size=13, weight="bold" if primary else "normal")}
        if primary and kwargs.get("state") == "disabled":
            options["fg_color"] = SOFT
        if icon:
            options["image"] = theme_icon(icon, "#FFFFFF" if primary else TEXT)
        return ctk.CTkButton(parent, text=text, command=command, **{**options, **kwargs})

    def enable_primary(self, button, enabled):
        """A disabled main button turns grey so it does not look clickable."""
        button.configure(state="normal" if enabled else "disabled", fg_color=ACCENT if enabled else SOFT)

    def menu(self, entries, button=None, position=None):
        """Show a menu of (text, command[, state]) entries; None draws a separator."""
        dark = ctk.get_appearance_mode() == "Dark"
        menu = tk.Menu(self, tearoff=False, bd=0, relief="flat", activeborderwidth=6, font=("Segoe UI", 10),
                       bg=CARD[dark], fg=TEXT[dark], activebackground=SELECTED[dark], activeforeground=TEXT[dark],
                       disabledforeground=MUTED[dark])
        for entry in entries:
            if entry is None:
                menu.add_separator()
            else:
                text, command, *state = entry
                menu.add_command(label=text, command=command, state=state[0] if state else "normal")
        if button is not None:
            position = button.winfo_rootx(), button.winfo_rooty() + button.winfo_height() + 4
        menu.tk_popup(*position)

    def table(self, parent, columns, **kwargs):
        """Treeview plus a scrollbar matching the theme. Returns (holder, tree)."""
        holder = ctk.CTkFrame(parent, fg_color="transparent")
        holder.grid_rowconfigure(0, weight=1)
        holder.grid_columnconfigure(0, weight=1)
        tree = ttk.Treeview(holder, columns=columns, height=4, **kwargs)
        tree.grid(row=0, column=0, sticky="nsew")
        scroll = ctk.CTkScrollbar(holder, command=tree.yview, width=14, height=60)
        holder.grid_columnconfigure(1, minsize=18)

        def scrolled(first, last):
            scroll.set(float(first), float(last))
            if float(first) <= 0 and float(last) >= 1:
                scroll.grid_forget()
            else:
                scroll.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        tree.configure(yscrollcommand=scrolled)
        self.tables.append(tree)
        return holder, tree

    def _layout(self):
        self.tables = []
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        sidebar = ctk.CTkFrame(self, width=216, corner_radius=0, fg_color=SIDEBAR)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.pack_propagate(False)
        light, dark = Image.open(ASSETS / "logo-light.png"), Image.open(ASSETS / "logo-dark.png")
        logo = ctk.CTkImage(light, dark, size=(160, round(160 * dark.height / dark.width)))
        ctk.CTkLabel(sidebar, text="", image=logo).pack(anchor="w", padx=24, pady=(28, 30))
        self.nav_buttons = {}
        self.nav_icons = {"Ana Sayfa": "home", "Bağlantılarım": "link", "İndirme Geçmişi": "history",
                          CONVERTER_PAGE: "convert", "Ayarlar": "settings"}
        for title in self.nav_icons:
            button = self.button(sidebar, f"  {title}", lambda name=title: self.navigate(name),
                                 width=192, height=42, anchor="w")
            button.pack(pady=2, padx=12)
            self.nav_buttons[title] = button
        self.label(sidebar, f"Sürüm {__version__}", 11, muted=True).pack(side="bottom", anchor="w", padx=24, pady=20)

        self.main = ctk.CTkFrame(self, fg_color="transparent")
        self.main.grid(row=0, column=1, sticky="nsew", padx=24, pady=(20, 10))
        self.main.grid_columnconfigure(0, weight=1)
        self.main.grid_rowconfigure(1, weight=1)
        header = ctk.CTkFrame(self.main, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        self.heading = self.label(header, "", 24, True)
        self.heading.pack(anchor="w")
        self.subheading = self.label(header, "", 13, muted=True)
        self.subheading.pack(anchor="w")
        self.content = ctk.CTkFrame(self.main, fg_color="transparent")
        self.content.grid(row=1, column=0, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)
        self.download_page = ctk.CTkFrame(self.content, fg_color="transparent")
        self.download_page.grid(row=0, column=0, sticky="nsew")
        self.download_page.grid_columnconfigure(0, weight=1)
        self.download_page.grid_rowconfigure(1, weight=1)
        self._download_form()
        self._queue_panel()
        self.history_page = ctk.CTkFrame(self.content, fg_color=CARD, corner_radius=12)
        self.links_page = ctk.CTkFrame(self.content, fg_color=CARD, corner_radius=12)
        self.settings_page = ctk.CTkScrollableFrame(self.content, fg_color="transparent", corner_radius=0)
        self.converter_page = None
        self._history_panel()
        self._links_panel()
        self._settings_panel()
        self.tables_ready = True
        self.style_tree()
        self.statusbar = self.label(self.main, "Hazır. Başlamak için bir YouTube bağlantısı yapıştır.", 12, muted=True, anchor="w")
        self.statusbar.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.navigate("Ana Sayfa")

    def _download_form(self):
        card = ctk.CTkFrame(self.download_page, fg_color=CARD, corner_radius=12)
        card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        card.grid_columnconfigure(0, weight=1)
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.grid(row=0, column=0, columnspan=2, sticky="ew", padx=18, pady=(12, 6))
        self.label(top, "1. Bağlantıyı yapıştır", 15, True).pack(side="left")
        self.analysis_note = self.label(top, LINK_HINT, 12, muted=True)
        self.analysis_note.pack(side="left", padx=12)
        self.analysis_stop = self.button(top, "Aramayı durdur", self.cancel_analysis, icon="close", height=28, width=120)
        self.urlbox = ctk.CTkTextbox(card, height=80, corner_radius=8, border_width=1,
                                   font=ctk.CTkFont(family="Segoe UI", size=13))
        self.urlbox.grid(row=1, column=0, sticky="nsew", padx=(18, 10))
        self.urlbox.bind("<Control-Return>", lambda event: self.analyze())
        self.urlbox.bind('<KeyRelease>', self._schedule_input_save)
        side = ctk.CTkFrame(card, fg_color="transparent")
        side.grid(row=1, column=1, sticky="ns", padx=(0, 18))
        self.button(side, "Yapıştır", self.paste, icon="paste", width=106).grid(row=0, column=0, padx=(0, 6), pady=(0, 6))
        self.button(side, "Dosyadan", self.load_txt, icon="file", width=106).grid(row=0, column=1, pady=(0, 6))
        self.analysis_button = self.button(side, "Videoları bul", self.analyze, primary=True, icon="search", height=38)
        self.analysis_button.grid(row=1, column=0, columnspan=2, sticky="ew")

        self.preview_wanted = False
        self.download_page.bind("<Configure>", self._fit_preview)
        self.preview = ctk.CTkFrame(card, fg_color=FIELD, corner_radius=8)
        self.preview.grid_columnconfigure(1, weight=1)
        self.preview_image = self.label(self.preview, "♪", 24, width=100, height=56)
        self.preview_image.grid(row=0, column=0, rowspan=2, padx=8, pady=6)
        self.preview_title = self.label(self.preview, "", 13, True, anchor="w", height=22)
        self.preview_title.grid(row=0, column=1, sticky="sew", padx=6, pady=(6, 0))
        self.preview_info = self.label(self.preview, "", 12, muted=True, anchor="w", height=22)
        self.preview_info.grid(row=1, column=1, sticky="new", padx=6, pady=(0, 6))
        self.button(self.preview, "Ayrıntılar", self.preview_details, width=85).grid(row=0, column=2, rowspan=2, padx=10)

        self.label(card, "2. Nasıl indirilsin?", 15, True).grid(row=3, column=0, sticky="w", padx=18, pady=(12, 4))
        choices = ctk.CTkFrame(card, fg_color="transparent")
        choices.grid(row=4, column=0, columnspan=2, sticky="ew", padx=18)
        choices.grid_columnconfigure(2, weight=1)
        self.format_var = ctk.StringVar(value=self.settings.options.format)
        self.format_choice = Segmented(choices, values=list(FORMAT_LABELS.values()), height=38,
                                                    font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
                                                    command=self._format_chosen)
        self.format_choice.grid(row=0, column=0, padx=(0, 10))
        self.quality_var = ctk.StringVar(value=self._quality_label(self.settings.options.quality))
        self.quality_menu = ctk.CTkOptionMenu(choices, variable=self.quality_var, values=self.quality_labels(),
                                              width=190, height=38, font=ctk.CTkFont(family="Segoe UI", size=13))
        self.quality_menu.grid(row=0, column=1, padx=(0, 10))
        self.folder_var = ctk.StringVar(value=self.settings.options.folder)
        ctk.CTkEntry(choices, textvariable=self.folder_var, height=38).grid(row=0, column=2, sticky="ew")
        self.button(choices, "Klasör seç", self.choose_folder, icon="folder", height=38, width=112).grid(row=0, column=3, padx=(8, 0))

        extra = ctk.CTkFrame(card, fg_color="transparent")
        extra.grid(row=5, column=0, columnspan=2, sticky="ew", padx=18, pady=(6, 10))
        self.advanced_button = self.button(extra, "Diğer seçenekler", self.toggle_advanced, icon="down", height=28, width=140,
                                           fg_color="transparent")
        self.advanced_button.pack(side="left")
        self.quality_note = self.label(extra, "", 12, muted=True, anchor="e")
        self.quality_note.pack(side="right")
        self.advanced = ctk.CTkFrame(card, fg_color=FIELD, corner_radius=8)
        self.advanced.grid_columnconfigure(2, weight=1)
        font = ctk.CTkFont(family="Segoe UI", size=13)
        self.device_var = ctk.BooleanVar(value=self.settings.options.device)
        Switch(self.advanced, text="Araç, telefon veya SD kart için hazırla", variable=self.device_var,
               command=self.device_changed, font=font).grid(row=0, column=0, sticky="w", padx=14, pady=10)
        # Device mode is MP3 only, so its profile list takes the place of the video switch.
        self.compat_var = ctk.BooleanVar(value=self.settings.options.compatible)
        self.compat_check = Switch(self.advanced, text="Video her cihazda açılsın (daha yavaş)",
                                   variable=self.compat_var, font=font)
        self.compat_check.grid(row=0, column=1, sticky="w", padx=6)
        self.device_profile_var = ctk.StringVar(value=self.settings.options.device_profile)
        self.profile_menu = ctk.CTkOptionMenu(self.advanced, variable=self.device_profile_var,
                                            values=list(DEVICE_PROFILES), command=self.profile_changed, width=220)
        self.profile_menu.grid(row=0, column=1, sticky="w", padx=6)
        self.button(self.advanced, "Boş alan", self.disk_info, height=28, width=76).grid(row=0, column=2, sticky="e", padx=10)
        self._sync_format()
        self._sync_device_profile()
        # Never hide a setting that is switched on.
        if self.device_var.get() or (self.compat_var.get() and self.format_var.get() == "MP4"):
            self.toggle_advanced()

    def toggle_advanced(self):
        show = not self.advanced.winfo_manager()
        if show:
            self.advanced.grid(row=6, column=0, columnspan=2, sticky="ew", padx=18, pady=(0, 14))
        else:
            self.advanced.grid_forget()
        self.advanced_button.configure(image=theme_icon("up" if show else "down", TEXT))
        self._fit_preview()

    def _fit_preview(self, event=None):
        """Show the preview only while the list keeps room for a few rows."""
        scaling = ctk.ScalingTracker.get_window_scaling(self)
        needed = 560 if self.advanced.winfo_manager() else 505
        if self.preview_wanted and self.download_page.winfo_height() >= (needed + 80) * scaling:
            self.preview.grid(row=2, column=0, columnspan=2, sticky="ew", padx=18, pady=(10, 0))
        else:
            self.preview.grid_remove()

    def quality_labels(self):
        values = MP3_QUALITIES if self.format_var.get() == "MP3" else MP4_QUALITIES
        return [self._quality_label(v) for v in values]

    def _quality_label(self, value, short=False):
        if value == "best":
            return "En iyi mevcut"
        text = value + (" kbps" if value in MP3_QUALITIES else "p")
        return text if short or value not in QUALITY_HINTS else f"{text} · {QUALITY_HINTS[value]}"

    def _format_chosen(self, label):
        value = next(key for key, text in FORMAT_LABELS.items() if text == label)
        if value != self.format_var.get():
            self.format_var.set(value)
            self.change_format(value)

    def change_format(self, value):
        if value == "MP4" and self.device_var.get():
            self.device_var.set(False)
            self._sync_device_profile()
        self.quality_var.set(self._quality_label("192" if value == "MP3" else "720"))
        self._sync_format()

    def _sync_format(self):
        music = self.format_var.get() == "MP3"
        self.format_choice.set(FORMAT_LABELS[self.format_var.get()])
        self.quality_menu.configure(values=self.quality_labels())
        self.compat_check.configure(state="disabled" if music else "normal")
        self.quality_note.configure(text="Kararsızsan “Önerilen” kaliteyi seç." if music else
                                    "Seçtiğin kalite bir videoda yoksa o video atlanır.")

    def device_changed(self):
        self._sync_device_profile()
        if self.device_var.get():
            self.profile_changed(self.device_profile_var.get())

    def _sync_device_profile(self):
        shown, hidden = self.profile_menu, self.compat_check
        if not self.device_var.get():
            shown, hidden = hidden, shown
        hidden.grid_remove()
        shown.grid()

    def profile_changed(self, profile):
        if self.device_var.get():
            self.format_var.set("MP3")
            self.quality_var.set(self._quality_label(DEVICE_PROFILES[profile]))
            self._sync_format()
            self.status(f'{profile}: MP3 · {DEVICE_PROFILES[profile]} kbps · sade dosya adları kullanılacak.')

    def current_options(self):
        options = deepcopy(self.settings.options)
        options.format = self.format_var.get()
        options.quality = self.quality_var.get().split()[0].removesuffix("p")
        if self.quality_var.get() == "En iyi mevcut":
            options.quality = "best"
        options.folder = self.folder_var.get()
        options.compatible, options.device = self.compat_var.get(), self.device_var.get()
        options.device_profile = self.device_profile_var.get()
        options.validate()
        return options

    def _queue_panel(self):
        panel = ctk.CTkFrame(self.download_page, fg_color=CARD, corner_radius=12)
        panel.grid(row=1, column=0, sticky="nsew")
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(2, weight=1)
        head = ctk.CTkFrame(panel, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=18, pady=(12, 8))
        self.label(head, "3. İndir", 15, True).pack(side="left")
        self.queue_count = self.label(head, "", 12, muted=True)
        self.queue_count.pack(side="left", padx=12)
        self.start_button = self.button(head, "Seçilenleri indir", self.start_downloads, primary=True, icon="download",
                                        width=170, height=40)
        self.start_button.pack(side="right")
        self._update_start_button([])
        self.pause_button = self.button(head, "Duraklat", self.pause, icon="pause", height=40, width=110)
        self.pause_button.pack(side="right", padx=8)
        actions = ctk.CTkFrame(panel, fg_color="transparent")
        actions.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 8))
        for text, value in [("Tümünü seç", True), ("Seçimi kaldır", False)]:
            self.button(actions, text, lambda value=value: self.select_all(value), height=32, width=100).pack(side="left", padx=(0, 6))
        self.queue_more_button = self.button(actions, "Diğer", lambda: self.queue_menu(), icon="more", height=32, width=84)
        self.queue_more_button.pack(side="right")
        self.button(actions, "Listeden kaldır", self.remove, icon="delete", height=32, width=130).pack(side="right", padx=6)
        self.queue_convert_button = self.button(actions, "Dönüştür", lambda: self.download_convert_menu(), icon="convert",
                                                height=32, width=104)
        self.queue_convert_button.pack(side="right")
        self.button(actions, "Klasörü aç", self.open_job, icon="folder", height=32, width=112).pack(side="right", padx=6)
        holder, self.tree = self.table(panel, ("duration", "format", "progress", "status"), show="tree headings", selectmode="extended")
        holder.grid(row=2, column=0, sticky="nsew", padx=(18, 10))
        self.tree.heading("#0", text="Ad", anchor="w")
        self.tree.column("#0", width=310, minwidth=170, stretch=True)
        for column, title, width in [("duration", "Süre", 75), ("format", "Biçim", 120), ("progress", "İlerleme", 130), ("status", "Durum", 140)]:
            self.tree.heading(column, text=title, anchor="w")
            self.tree.column(column, width=width, minwidth=width, stretch=False)
        self.tree.bind("<ButtonRelease-1>", self.toggle_row)
        self.tree.bind("<Button-3>", self._queue_context_menu)
        self.tree.bind("<space>", self.toggle_selected)
        self.tree.bind("<Double-1>", lambda event: self.edit())
        self.tree.bind("<<TreeviewSelect>>", self._on_queue_selection)
        self.tree.bind("<Control-a>", lambda event: self._select_all_key())
        self.empty_state = ctk.CTkFrame(holder, fg_color="transparent")
        self.label(self.empty_state, "", image=theme_icon("download", SELECTED_TEXT, 34)).pack(pady=(0, 8))
        self.label(self.empty_state, "Listen henüz boş", 15, True).pack()
        self.label(self.empty_state, "Yukarıya bir bağlantı yapıştırıp “Videoları bul” düğmesine bas.", 12, muted=True).pack()
        foot = ctk.CTkFrame(panel, fg_color="transparent")
        foot.grid(row=3, column=0, sticky="ew", padx=18, pady=(6, 0))
        self.total_label = self.label(foot, "", 12, muted=True)
        self.total_label.pack(side="right", padx=(12, 0))
        self.detail_label = self.label(foot, "", 12, muted=True, anchor="w")
        self.detail_label.pack(side="left", fill="x", expand=True)
        self.pager = ctk.CTkFrame(foot, fg_color="transparent")
        self.button(self.pager, "‹", lambda: self.paginate(-1), width=30, height=28).pack(side="left")
        self.page_label = self.label(self.pager, "1 / 1", 12, muted=True)
        self.page_label.pack(side="left", padx=8)
        self.button(self.pager, "›", lambda: self.paginate(1), width=30, height=28).pack(side="left")
        self.total_bar = ctk.CTkProgressBar(panel, height=8)
        self.total_bar.grid(row=4, column=0, sticky="ew", padx=18, pady=(4, 14))
        self.total_bar.set(0)

    def queue_menu(self, position=None):
        entries = [("Yeniden dene", self.retry), ("Adı ve sanatçıyı düzenle…", self.edit), ("Bu indirmeyi iptal et", self.cancel), None,
                   ("Yukarı taşı", lambda: self.move(-1)), ("Aşağı taşı", lambda: self.move(1)), None,
                   ("Tüm indirmeleri iptal et", self.manager.cancel_all)]
        if position:
            entries = [("Klasörü aç", self.open_job), ("Listeden kaldır", self.remove), None, *entries]
        self.menu(entries, None if position else self.queue_more_button, position)

    def _queue_context_menu(self, event):
        uid = self.tree.identify_row(event.y)
        if uid:
            if uid not in self.tree.selection():
                self.action_selection = {uid}
                self.tree.selection_set(uid)
            self.queue_menu((event.x_root, event.y_root))

    def style_tree(self):
        dark = ctk.get_appearance_mode() == "Dark"
        scaling = ctk.ScalingTracker.get_window_scaling(self)
        style = ttk.Style(self)
        style.theme_use("clam")
        bg, fg, heading = CARD[dark], TEXT[dark], MUTED[dark]
        style.configure("Treeview", background=bg, foreground=fg, fieldbackground=bg,
                        bordercolor=bg, lightcolor=bg, darkcolor=bg, relief="flat",
                        rowheight=round(38 * scaling), borderwidth=0, font=("Segoe UI", 10))
        # No focus ring or sunken border around the table.
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Treeview.Heading", background=bg, foreground=heading, bordercolor=bg, lightcolor=bg, darkcolor=bg,
                        relief="flat", font=("Segoe UI", 9), padding=(2, 6))
        style.map("Treeview.Heading", background=[("active", bg)])
        style.map("Treeview", background=[("selected", SELECTED[dark])], foreground=[("selected", fg)])
        for tree in self.tables:
            for tag, color in (("success", SUCCESS), ("warning", WARNING), ("danger", DANGER), ("active", SELECTED_TEXT)):
                tree.tag_configure(tag, foreground=color[dark])
        # Keep references: Tk drops images that Python no longer owns.
        size = round(18 * scaling)
        boxes = {True: glyph("checked", size, SELECTED_TEXT[dark]), False: glyph("unchecked", size, MUTED[dark])}
        self.check_images = {state: ImageTk.PhotoImage(image, master=self) for state, image in boxes.items() if image}
        self.last_rows.clear()

    def _history_panel(self):
        page = self.history_page
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        row = ctk.CTkFrame(page, fg_color="transparent")
        row.grid(row=0, column=0, sticky="ew", padx=18, pady=16)
        self.history_open_button = self.button(row, "Klasörü aç", self.open_history, icon="folder", width=120, state='disabled')
        self.history_open_button.pack(side="left")
        self.history_convert_button = self.button(row, "Dönüştür", lambda: self.download_convert_menu(history=True),
                                                  icon="convert", width=110, state="disabled")
        self.history_convert_button.pack(side="left", padx=8)
        self.clear_history_button = self.button(row, "Geçmişi temizle", self.clear_history, icon="delete", width=140)
        self.clear_history_button.pack(side="right")
        self.button(row, "Yenile", self.refresh_history, icon="refresh", width=90).pack(side="right", padx=8)
        holder, self.history_tree = self.table(page, ("title", "format", "status", "date"), show="headings")
        for col, text, width in [("title", "Ad", 320), ("format", "Biçim", 120), ("status", "Durum", 140), ("date", "Tarih", 160)]:
            self.history_tree.heading(col, text=text, anchor="w")
            self.history_tree.column(col, width=width, minwidth=80, stretch=col == "title")
        holder.grid(row=1, column=0, sticky="nsew", padx=(18, 10))
        self.history_tree.bind("<Double-1>", lambda event: self.open_history())
        self.history_tree.bind('<<TreeviewSelect>>', lambda event: self._history_selection_changed())
        self.history_detail = self.label(page, HISTORY_HINT, 12, muted=True, anchor='w')
        self.history_detail.grid(row=2, column=0, sticky='ew', padx=18, pady=12)
        self.history_rows = {}

    def _links_panel(self):
        page = self.links_page
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(3, weight=1)
        row = ctk.CTkFrame(page, fg_color='transparent')
        row.grid(row=0, column=0, sticky='ew', padx=18, pady=(16, 10))
        row.grid_columnconfigure(1, weight=1)
        self.links_group = ctk.StringVar(value='Tekli bağlantılar')
        Segmented(row, values=['Tekli bağlantılar', 'Oynatma listeleri'], variable=self.links_group, height=36,
                               command=self.change_links_group).grid(row=0, column=0, padx=(0, 10))
        self.links_search = ctk.CTkEntry(row, placeholder_text='Başlık veya bağlantı ara…', height=36)
        self.links_search.grid(row=0, column=1, sticky='ew')
        self.links_search.bind('<KeyRelease>', self._schedule_links_search)
        actions = ctk.CTkFrame(page, fg_color='transparent')
        actions.grid(row=1, column=0, sticky='ew', padx=18, pady=(0, 10))
        self.button(actions, 'İndirmeye hazırla', self.prepare_saved_links, primary=True, icon="download", width=160).pack(side='left')
        self.links_show_button = self.button(actions, 'Listeyi aç', self.open_saved_playlist, icon="folder", width=110, state='disabled')
        self.links_show_button.pack(side='left', padx=8)
        self.links_delete_button = self.button(actions, 'Seçilenleri sil', self.delete_saved_links, icon="delete", width=130, state='disabled')
        self.links_delete_button.pack(side='right')
        self.button(actions, 'Kopyala', self.copy_saved_link, icon="copy", width=100).pack(side='right', padx=8)
        self.button(actions, 'Tümünü seç', lambda: self.links_tree.selection_set(self.links_tree.get_children()), width=95).pack(side='right')
        self.links_breadcrumb = ctk.CTkFrame(page, fg_color=FIELD, corner_radius=8)
        self.links_breadcrumb.grid(row=2, column=0, sticky='ew', padx=18, pady=(0, 10))
        self.button(self.links_breadcrumb, '‹ Listelere dön', lambda: self.change_links_group('Oynatma listeleri'), width=120).pack(side='left', padx=8, pady=8)
        self.links_playlist_label = self.label(self.links_breadcrumb, '', 13, bold=True)
        self.links_playlist_label.pack(side='left', padx=8)
        self.button(self.links_breadcrumb, 'Tüm listeyi hazırla', self.prepare_entire_playlist, primary=True, width=145).pack(side='right', padx=8)
        self.links_breadcrumb.grid_remove()
        holder, self.links_tree = self.table(page, ('title', 'url', 'kind', 'date'), show='headings', selectmode='extended')
        for col, title, width in [('title', 'Başlık', 300), ('url', 'Bağlantı', 260), ('kind', 'Tür', 130), ('date', 'Kayıt tarihi', 150)]:
            self.links_tree.heading(col, text=title, anchor='w')
            self.links_tree.column(col, width=width, minwidth=90, stretch=col in {'title', 'url'})
        holder.grid(row=3, column=0, sticky='nsew', padx=(18, 10))
        self.links_tree.bind('<Double-1>', lambda event: self.open_saved_playlist() if any('/playlist?' in url for url in self.links_tree.selection()) else self.prepare_saved_links())
        self.links_tree.bind('<<TreeviewSelect>>', lambda event: self._links_selection_changed())
        self.links_detail = self.label(page, '', 12, muted=True, anchor='w')
        self.links_detail.grid(row=4, column=0, sticky='ew', padx=18, pady=12)

    def _settings_panel(self):
        page = self.settings_page
        page.grid_columnconfigure(0, weight=1)
        sections = []

        def section(title, hint=""):
            card = ctk.CTkFrame(page, fg_color=CARD, corner_radius=12)
            card.grid(row=len(sections), column=0, sticky="ew", pady=(0, 12), padx=(0, 8))
            card.grid_columnconfigure(0, weight=1)
            sections.append(card)
            self.label(card, title, 15, True).grid(row=0, column=0, sticky="w", padx=18, pady=(14, 0 if hint else 6))
            if hint:
                self.label(card, hint, 12, muted=True, justify="left").grid(row=1, column=0, columnspan=2, sticky="w", padx=18, pady=(0, 6))
            return card

        def setting(card, text, widget):
            row = card.grid_size()[1]
            self.label(card, text).grid(row=row, column=0, sticky="w", padx=18, pady=7)
            widget.grid(row=row, column=1, sticky="e", padx=18, pady=7)

        def choice(card, variable, values):
            return ctk.CTkOptionMenu(card, variable=variable, values=values, width=170)

        def switch(card, key):
            self.option_vars[key] = ctk.BooleanVar(value=getattr(self.settings.options, key))
            return Switch(card, text="", width=44, variable=self.option_vars[key])

        def entry(card, variable):
            return ctk.CTkEntry(card, textvariable=variable, width=300, height=34)

        self.theme_var = ctk.StringVar(value={"Dark": "Koyu", "Light": "Açık", "System": "Sistem"}[self.settings.theme])
        self.concurrency_var = ctk.StringVar(value=str(self.settings.concurrency))
        self.retries_var = ctk.StringVar(value=str(self.settings.options.retries))
        self.template_var = ctk.StringVar(value=self.settings.options.template)
        self.category_var = ctk.StringVar(value=self.settings.options.category)
        card = section("Genel")
        setting(card, "Tema", choice(card, self.theme_var, ["Koyu", "Açık", "Sistem"]))
        setting(card, "Aynı anda indirilecek dosya sayısı", choice(card, self.concurrency_var, ["1", "2", "3", "4"]))
        setting(card, "Bağlantı koparsa tekrar deneme sayısı", choice(card, self.retries_var, [str(i) for i in range(11)]))
        setting(card, "Seçili klasöre daha önce indirilenleri atla", switch(card, "skip_duplicates"))
        card = section("Dosya adları ve klasörler", "Ad şablonunda {title}, {artist} ve {id} kullanılabilir.")
        setting(card, "Şarkı adlarını sadeleştir (Şarkı - Sanatçı)", switch(card, "clean_music_names"))
        setting(card, "MP3 ve MP4 için ayrı klasör oluştur", switch(card, "organize"))
        setting(card, "Her oynatma listesi için ayrı klasör oluştur", switch(card, "playlist_folder"))
        setting(card, "MP3 dosya adı şablonu", entry(card, self.template_var))
        card = section("SD kart ve cihazlar", "“Araç, telefon veya SD kart için hazırla” açıkken kullanılır. Kart biçimlendirilmez.")
        setting(card, "Her sanatçı için ayrı klasör oluştur", switch(card, "artist_folders"))
        setting(card, "Kategori klasörü (isteğe bağlı)", entry(card, self.category_var))
        card = section("Sistem")
        self.dependencies_label = self.label(card, "", 12, muted=True, justify="left", anchor="w")
        self.dependencies_label.grid(row=1, column=0, columnspan=2, sticky="ew", padx=18)
        tools = ctk.CTkFrame(card, fg_color="transparent")
        tools.grid(row=2, column=0, columnspan=2, sticky="w", padx=18, pady=(8, 16))
        for text, command in [("FFmpeg kurulum yardımı", self.ffmpeg_help), ("Güncellemeleri denetle", self.check_updates),
                              ("Günlük klasörünü aç", lambda: self.open_folder(data_directory()))]:
            self.button(tools, text, command).pack(side="left", padx=(0, 8))
        for card in sections:
            card.grid_rowconfigure(card.grid_size()[1], minsize=8)
        bottom = ctk.CTkFrame(page, fg_color="transparent")
        bottom.grid(row=len(sections), column=0, sticky="ew", padx=(0, 8))
        self.button(bottom, "Ayarları kaydet", self.save_settings, primary=True, icon="save", width=160, height=40).pack(side="right")
        self.label(bottom, "Yalnızca indirme yetkin olan içerikleri kaydet.\nKecLoad DRM veya erişim koruması aşmaz, hesap şifresi istemez.", 12,
                   muted=True, justify="left").pack(side="left")
        self.refresh_dependencies()

    def refresh_dependencies(self):
        status = tools_status()
        parts = [f"{name}: {'hazır' if status[name] else 'bulunamadı'}" for name in ("ffmpeg", "ffprobe")]
        # Either JavaScript runtime is enough.
        runtime = next((name for name in ("deno", "node") if status[name]), None)
        parts.append(f"JavaScript: hazır ({runtime})" if runtime else "JavaScript: bulunamadı (Deno veya Node.js kur)")
        self.dependencies_label.configure(text="  ·  ".join(parts))

    def navigate(self, page):
        self.page = page
        for name, button in self.nav_buttons.items():
            active = name == page
            button.configure(fg_color=SELECTED if active else "transparent", hover_color=SELECTED if active else SOFT,
                             text_color=SELECTED_TEXT if active else TEXT,
                             image=theme_icon(self.nav_icons[name], SELECTED_TEXT if active else MUTED, 18))
        if page == CONVERTER_PAGE and self.converter_page is None:
            self.converter_page = ConverterPage(self, self.content, CARD)
            self.style_tree()
        frames = {"Ana Sayfa": self.download_page, "Bağlantılarım": self.links_page,
                  "İndirme Geçmişi": self.history_page, "Ayarlar": self.settings_page,
                  CONVERTER_PAGE: self.converter_page}
        for panel in frames.values():
            if panel is not None:
                panel.grid_remove()
        frame = frames[page]
        frame.grid(row=0, column=0, sticky="nsew")
        titles = {"Ana Sayfa": ("Video veya müzik indir", "Üç adımda: bağlantıyı yapıştır, biçimi seç, indir."),
                  'Bağlantılarım': ('Bağlantılarım', 'Eklediğin videolar ve oynatma listeleri burada saklanır; istediğinde yeniden indir.'),
                  "İndirme Geçmişi": ("İndirme geçmişi", "Son 1.000 indirme burada listelenir."),
                  "Ayarlar": ("Ayarlar", "Değişiklikler yeni indirmelerde kullanılır."),
                  CONVERTER_PAGE: (CONVERTER_PAGE, "Bilgisayarındaki video ve ses dosyalarını başka bir biçime çevir.")}
        self.heading.configure(text=titles[page][0])
        self.subheading.configure(text=titles[page][1])
        if page == "İndirme Geçmişi":
            self.refresh_history()
        elif page == "Ayarlar":
            self.refresh_dependencies()
        elif page == 'Bağlantılarım':
            self.refresh_links()
        elif page == CONVERTER_PAGE:
            self.converter_page.activate()

    def status(self, text):
        self.statusbar.configure(text=text[:160])

    def _emit(self, event):
        while not self.closing:
            try:
                self.events.put(event, timeout=.2)
                return
            except queue.Full:
                if self.analysis_cancel.is_set() and event.get("type") == "media":
                    return

    def _background(self, function):
        def run():
            try:
                function()
            except Exception as exc:
                logging.exception("Arka plan görevi başarısız")
                self._emit({"type": "notice_error", "message": friendly_error(exc)})
        thread = threading.Thread(target=run, daemon=True)
        self.background_threads = [t for t in self.background_threads if t.is_alive()]
        self.background_threads.append(thread)
        thread.start()

    def paste(self):
        try:
            text = self.clipboard_get()
        except tk.TclError:
            self.status("Panoda metin bulunamadı.")
            return
        existing = self.urlbox.get("1.0", "end").strip()
        self.urlbox.insert("end", ("\n" if existing else "") + text)
        self._schedule_input_save()

    def _schedule_input_save(self, event=None):
        if self.input_save_after is not None:
            self.after_cancel(self.input_save_after)
        self.input_save_after = self.after(700, self._save_input_links)

    def _save_input_links(self):
        self.input_save_after = None
        urls, _ = parse_urls(self.urlbox.get('1.0', 'end'))
        if urls:
            self._background(lambda: self._remember_links([(url, url) for url in urls]))

    def _remember_links(self, entries, restore_text=''):
        try:
            self.links.save_many(list(dict(entries).items()))
            self._emit({'type': 'links_changed'})
        except Exception as exc:
            logging.exception('Bağlantılar kaydedilemedi')
            self._emit({'type': 'links_save_error', 'message': friendly_error(exc), 'restore_text': restore_text})

    def _import_history_links(self):
        self.links.import_history(self.history.path)
        self._emit({'type': 'links_changed'})

    def refresh_links(self):
        self.links_revision += 1
        revision, search = self.links_revision, self.links_search.get()
        group = 'playlists' if self.links_group.get() == 'Oynatma listeleri' else 'singles'
        playlist = self.current_playlist['url'] if self.current_playlist else None
        self._background(lambda: self._emit({'type': 'links', 'revision': revision,
                                             'rows': self.links.list(search=search, group=group, playlist_url=playlist)}))

    def change_links_group(self, group):
        self.links_group.set(group)
        self.current_playlist = None
        self.links_breadcrumb.grid_remove()
        self.links_search.delete(0, 'end')
        self.refresh_links()

    def _links_selection_changed(self):
        selected = self.links_tree.selection()
        self.links_delete_button.configure(state='normal' if selected and not self.analyzing else 'disabled',
                                           text='Seçileni sil' if len(selected) == 1 else 'Seçilenleri sil')
        self.links_show_button.configure(state='normal' if not self.current_playlist and any('/playlist?' in url for url in selected) else 'disabled')

    def open_saved_playlist(self):
        selected = next((url for url in self.links_tree.selection() if '/playlist?' in url), None)
        if selected is None:
            self.status('İçeriğini görmek için önce bir oynatma listesi seçin.')
            return
        self.current_playlist = self.links_rows[selected]
        self.links_playlist_label.configure(text=self.current_playlist['title'][:45])
        self.links_breadcrumb.grid()
        self.links_search.delete(0, 'end')
        self.refresh_links()

    def prepare_saved_links(self):
        self.use_saved_links(analyze=True)

    def prepare_entire_playlist(self):
        if self.current_playlist:
            self.use_saved_links(urls=[self.current_playlist['url']], analyze=True)

    def delete_saved_links(self):
        urls = list(self.links_tree.selection())
        if not urls or self.analyzing:
            return
        group = 'playlists' if self.links_group.get() == 'Oynatma listeleri' else 'singles'
        playlist = self.current_playlist['url'] if self.current_playlist else None
        kind = 'video bu oynatma listesinden' if playlist else 'oynatma listesi ve liste içeriği arşivden' if group == 'playlists' else 'tekli bağlantı arşivden'
        if not messagebox.askyesno('Bağlantıları sil', f'Seçilen {len(urls)} {kind} kaldırılsın mı?\n\nİndirilen dosyalar ve diğer gruplardaki kayıtlar korunur.', parent=self):
            return
        if self.input_save_after is not None:
            self.after_cancel(self.input_save_after)
            self.input_save_after = None
        self.links_revision += 1
        self.links_delete_button.configure(state='disabled')
        def remove():
            try:
                count = self.links.delete(urls, group=group, playlist_url=playlist)
                self._emit({'type': 'links_deleted', 'count': count, 'urls': urls if not playlist else []})
            except Exception as exc:
                logging.exception('Bağlantılar silinemedi')
                self._emit({'type': 'links_delete_error', 'message': friendly_error(exc)})
        self._background(remove)

    def _schedule_links_search(self, event=None):
        if self.links_search_after is not None:
            self.after_cancel(self.links_search_after)
        self.links_search_after = self.after(250, self.refresh_links)

    def use_saved_links(self, urls=None, analyze=False):
        if analyze and self.analyzing:
            self.status('Süren arama bitince yeni kayıtları hazırlayabilirsin.')
            return
        selected = urls or self.links_tree.selection()
        if not selected:
            self.status('Önce Bağlantılarım listesinden bir kayıt seçin.')
            return
        if analyze:
            pending, _ = parse_urls(self.urlbox.get('1.0', 'end'))
            if pending:
                self._background(lambda: self._remember_links([(url, url) for url in pending]))
            self.urlbox.delete('1.0', 'end')
        current, _ = parse_urls(self.urlbox.get('1.0', 'end'))
        additions = [url for url in selected if url not in current]
        if additions:
            existing = self.urlbox.get('1.0', 'end').strip()
            self.urlbox.insert('end', ('\n' if existing else '') + '\n'.join(additions))
        self.navigate('Ana Sayfa')
        self.urlbox.focus_set()
        self.status('Bağlantılar eklendi. “Videoları bul” ile devam et.')
        if analyze:
            self.analyze()

    def copy_saved_link(self):
        selected = self.links_tree.selection()
        if selected:
            self.clipboard_clear()
            self.clipboard_append('\n'.join(selected))
            self.status('Seçilen bağlantılar panoya kopyalandı.')
        else:
            self.status('Kopyalamak için önce bir bağlantı seçin.')

    def load_txt(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("Metin dosyası", "*.txt")])
        if not path:
            return
        def load():
            if Path(path).stat().st_size > 5 * 1024 * 1024:
                raise ValueError("TXT dosyası 5 MB sınırını aşıyor.")
            try:
                content = Path(path).read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                content = Path(path).read_text(encoding="cp1254")
            self._emit({"type": "text", "text": content})
        self._background(load)

    def analyze(self):
        if self.analysis_thread and self.analysis_thread.is_alive():
            return
        options = self.current_options()
        urls, invalid = parse_urls(self.urlbox.get("1.0", "end"))
        if invalid:
            messagebox.showwarning("Geçersiz bağlantılar", f"{len(invalid)} geçersiz girdi atlandı:\n" + "\n".join(v[:100] for v in invalid[:5]), parent=self)
        if not urls:
            self.status("Geçerli bir YouTube bağlantısı yapıştır.")
            return
        self.analysis_cancel.clear()
        self.analyzing = True
        self._links_selection_changed()
        self._update_start_button(self.manager.snapshots())
        self.analysis_button.configure(state="disabled", text="Aranıyor…")
        self.analysis_stop.pack(side="right")
        self.status("Videolar aranıyor; bulundukça listeye eklenecek.")
        self.analysis_options = options
        def run():
            try:
                self._remember_links([(url, url) for url in urls])
                for url in urls:
                    if self.analysis_cancel.is_set():
                        break
                    try:
                        last_links_refresh = [0.0]
                        def receive(event):
                            if event['type'] == 'playlist':
                                self._remember_links([(url, event['title'])])
                            elif event['type'] == 'media' and '/playlist?' not in url:
                                self._remember_links([(url, event['media']['title'])])
                            elif event['type'] == 'media':
                                self.links.save_playlist_items(url, [event['media']])
                                now = time.monotonic()
                                if now - last_links_refresh[0] >= .3:
                                    self._emit({'type': 'links_changed'})
                                    last_links_refresh[0] = now
                            self._emit({**event, 'source_url': url})
                        ProcessRunner().run({"action": "analyze", "url": url},
                                            receive, self.analysis_cancel)
                    except Cancelled:
                        break
                    except Exception as exc:
                        logging.exception("Analiz başarısız")
                        self._emit({"type": "analysis_error", "message": friendly_error(exc)})
            finally:
                self._emit({"type": "analysis_idle"})
        self.analysis_thread = threading.Thread(target=run, daemon=True)
        self.analysis_thread.start()

    def cancel_analysis(self):
        self.analysis_cancel.set()
        self.status("Arama durduruluyor…")

    def choose_folder(self):
        path = filedialog.askdirectory(parent=self, initialdir=self.folder_var.get() if Path(self.folder_var.get()).is_dir() else str(Path.home()))
        if path:
            self.folder_var.set(path)

    def disk_info(self):
        folder = self.folder_var.get()
        snapshots = self.manager.snapshots()
        def inspect():
            path = Path(folder).expanduser()
            while not path.exists() and path != path.parent:
                path = path.parent
            usage = shutil.disk_usage(path)
            estimate, unknown = 0, 0
            for job in snapshots:
                if not job["selected"] or job["status"] in {Status.DONE, Status.SKIPPED}:
                    continue
                media = job["media"]
                if job["options"]["format"] == "MP3" and media["duration"]:
                    estimate += int(media["duration"] * int(job["options"]["quality"]) * 125)
                elif media["estimated_size"]:
                    estimate += media["estimated_size"]
                else:
                    unknown += 1
            text = f"Konum: {path}\nToplam: {human_bytes(usage.total)}\nKullanılan: {human_bytes(usage.used)}\nBoş: {human_bytes(usage.free)}\n\nSeçilen çıktıların tahmini: {human_bytes(estimate)}\nBoyutu bilinmeyen: {unknown} içerik\n\nDönüştürme için ek geçici alan gerekir. Karttaki dosyalar silinmez."
            self._emit({"type": "disk", "text": text})
        self._background(inspect)

    def start_downloads(self):
        jobs = self.manager.snapshots()
        eligible = [job for job in jobs if job['selected'] and job['status'] == Status.READY]
        if self.analyzing or not eligible:
            self.status('Önce “Videoları bul” düğmesine bas, sonra indireceklerini işaretle.')
            return
        if not self.settings.accepted_terms:
            self._first_run()
            if not self.settings.accepted_terms:
                return
        if not all(tools_status()[name] for name in ("ffmpeg", "ffprobe")):
            self.ffmpeg_help()
            return
        # Apply visible output controls to waiting, selected rows only. A queue is
        # a reviewable list; running jobs retain their immutable option snapshot.
        options = self.current_options()
        ready, rejected = self.manager.apply_options(options)
        self.last_rows.clear()
        if not ready:
            self.status(f"{options.quality}p seçilen içeriklerde mevcut değil. Kaliteyi değiştirip içerikleri yeniden seçin.")
            return
        input_text = self.urlbox.get('1.0', 'end-1c')
        input_urls, _ = parse_urls(input_text)
        entries = [(url, url) for url in input_urls]
        for job in eligible:
            for source in self.job_sources.get(job['uid'], {job['media']['url']}):
                entries.append((source, job['media']['playlist'] if '/playlist?' in source else job['media']['title']))
        self._background(lambda: self._remember_links(entries, restore_text=input_text))
        self.manager.start()
        self._clear_input()
        self._update_start_button(self.manager.snapshots())
        self.pause_button.configure(text="Duraklat", image=theme_icon("pause", TEXT))
        if rejected:
            self.status(f"{ready} indirme başladı. {rejected} içerikte {options.quality}p yok; kaliteyi değiştirip yeniden seçebilirsin.")
            return
        self.status("İndirme başladı. Alan yeni bağlantı için hazır; adreslerin Bağlantılarım bölümünde saklanıyor.")

    def pause(self):
        self.manager.pause()
        self.pause_button.configure(text="Devam et" if self.manager.paused else "Duraklat",
                                    image=theme_icon("play" if self.manager.paused else "pause", TEXT))
        self.status("Kuyruk duraklatıldı. Devam eden dosyalar tamamlanır; yeni indirme başlamaz." if self.manager.paused else "Kuyruk devam ediyor.")

    def select_all(self, value):
        jobs = self.manager.snapshots()
        for job in jobs:
            self.manager.select(job["uid"], value)
        self.action_selection = {job['uid'] for job in jobs} if value else set()
        self._sync_row_selection()
        self.last_rows.clear()
        self._update_start_button(self.manager.snapshots())
        self.status(f'{len(jobs)} içerik tüm sayfalarda seçildi.' if value else 'Tüm sayfalardaki seçim kaldırıldı.')

    def _select_all_key(self):
        self.select_all(True)
        return 'break'

    def _sync_row_selection(self):
        wanted = set(self.tree.get_children()) & self.action_selection
        if set(self.tree.selection()) != wanted:
            self.tree.selection_set(tuple(wanted))

    def _on_queue_selection(self, event=None):
        visible = set(self.tree.get_children())
        self.action_selection.difference_update(visible)
        self.action_selection.update(self.tree.selection())
        self.update_details()

    def _update_start_button(self, jobs):
        enabled = not self.analyzing and any(job['selected'] and job['status'] == Status.READY for job in jobs)
        self.enable_primary(self.start_button, enabled)

    def _clear_input(self):
        self.urlbox.delete('1.0', 'end')
        self.current_media = None
        self.preview_wanted = False
        self.preview.grid_remove()
        self.preview_image._label.configure(image='')
        self.preview_image.configure(image=None, text='♪')
        self.thumb_reference = None
        self.analysis_note.configure(text=LINK_HINT)
        self.urlbox.focus_set()

    def toggle_row(self, event):
        if self.tree.identify_region(event.x, event.y) == "tree" and event.x < 55:
            uid = self.tree.identify_row(event.y)
            if uid:
                self._toggle(uid)

    def toggle_selected(self, event=None):
        for uid in self.selected_ids():
            self._toggle(uid)
        return "break"

    def _toggle(self, uid):
        with self.manager.lock:
            self.manager.select(uid, not self.manager.jobs[uid].selected)
        self.last_rows.pop(uid, None)
        self._update_start_button(self.manager.snapshots())

    def selected_ids(self):
        return [job['uid'] for job in self.manager.snapshots() if job['uid'] in self.action_selection]

    def move(self, offset):
        for uid in self.selected_ids()[::(-1 if offset > 0 else 1)]:
            self.manager.move(uid, offset)
        self.last_rows.clear()

    def _rows(self):
        """Highlighted rows; explain what to do when there are none."""
        ids = self.selected_ids()
        if not ids:
            self.status("Önce listeden bir satıra tıkla.")
        return ids

    def remove(self):
        for uid in self._rows():
            if not self.manager.remove(uid):
                self.status("Devam eden içerik önce iptal edilmeli.")

    def cancel(self):
        for uid in self._rows():
            self.manager.cancel(uid)

    def retry(self):
        for uid in self._rows():
            self.manager.retry(uid)

    def paginate(self, offset):
        count = len(self.manager.snapshots())
        self.queue_page = max(0, min(max(0, (count - 1) // PAGE_SIZE), self.queue_page + offset))
        self.last_rows.clear()

    def edit(self):
        ids = self.selected_ids()
        if not ids:
            self.status("Ayrıntıları düzenlemek için kuyruktan bir içerik seçin.")
            return
        uid = ids[0]
        with self.manager.lock:
            job = self.manager.jobs[uid]
            if job.status not in {Status.READY, Status.ERROR, Status.CANCELLED}:
                self.status("Yalnızca başlamamış veya yeniden denenecek içerik düzenlenebilir.")
                return
            media = deepcopy(job.media)
        dialog = ctk.CTkToplevel(self)
        dialog.title("İçerik bilgilerini düzenle")
        self.brand_window(dialog)
        dialog.geometry("520x390")
        dialog.transient(self)
        dialog.grab_set()
        dialog.grid_columnconfigure(1, weight=1)
        entries = {}
        for row, (key, name) in enumerate([("title", "Başlık / şarkı adı"), ("artist", "Sanatçı"), ("album", "Albüm"), ("year", "Yıl")]):
            self.label(dialog, name).grid(row=row, column=0, padx=18, pady=13, sticky="w")
            entry = ctk.CTkEntry(dialog)
            entry.insert(0, getattr(media, key))
            entry.grid(row=row, column=1, sticky="ew", padx=18, pady=13)
            entries[key] = entry
        self.label(dialog, "Kaynakta bilgi yoksa alanı boş bırakabilirsin.\nKanal adı, sanatçı belirtilmezse yedek olarak kullanılır.", 11, muted=True, justify="left").grid(row=4, column=0, columnspan=2, padx=18, pady=8)
        def save():
            values = {key: entry.get().strip() for key, entry in entries.items()}
            if not values["title"]:
                messagebox.showwarning("Eksik başlık", "Başlık boş bırakılamaz.", parent=dialog)
                return
            if values["year"] and (not values["year"].isdigit() or len(values["year"]) != 4):
                messagebox.showwarning("Yıl", "Dört haneli bir yıl girin veya alanı boş bırakın.", parent=dialog)
                return
            self.manager.edit(uid, **values)
            self.last_rows.pop(uid, None)
            dialog.destroy()
        self.button(dialog, "Değişiklikleri kaydet", save, primary=True).grid(row=5, column=0, columnspan=2, pady=16)

    def open_folder(self, path):
        path = Path(path).expanduser().resolve()
        if not path.is_dir():
            raise ValueError("Klasör bulunamadı; dosya taşınmış veya henüz indirilmemiş olabilir.")
        if os.name == "nt":
            os.startfile(str(path), 'open')

    def open_job(self):
        ids = self._rows()
        if ids:
            with self.manager.lock:
                filename = self.manager.jobs[ids[0]].filename
            if filename:
                self.open_folder(Path(filename).parent)
            else:
                self.status("Bu içerik için tamamlanmış bir dosya yok.")

    def open_history(self):
        ids = self.history_tree.selection()
        if not ids:
            self.status('Klasörünü açmak için önce geçmişten tamamlanmış bir kayıt seçin.')
            return
        row = self.history_rows.get(ids[0])
        if row and row['path']:
            self.open_folder(Path(row['path']).parent)
        elif row:
            messagebox.showinfo('Dosya kaydedilmedi', row['error'] or 'Bu işlemde kaydedilmiş dosya yok. Tamamlanmış bir kayıt seçin.', parent=self)

    def _history_selection_changed(self):
        ids = self.history_tree.selection()
        row = self.history_rows.get(ids[0]) if ids else None
        self.history_open_button.configure(state='normal' if row and row['path'] else 'disabled')
        self.history_convert_button.configure(state='normal' if row and row['path'] else 'disabled')
        self.history_detail.configure(text=(row['path'] or row['error'] or row['status']) if row else HISTORY_HINT if self.history_rows else "Henüz indirme yok.")

    def download_convert_menu(self, history=False):
        if history:
            ids = self.history_tree.selection()
            row = self.history_rows.get(ids[0]) if ids else None
            filename = row["path"] if row else ""
            button = self.history_convert_button
        else:
            ids = self.selected_ids()
            with self.manager.lock:
                job = self.manager.jobs.get(ids[0]) if ids else None
                filename = job.filename if job and job.status in (Status.DONE, Status.SKIPPED) else ""
            button = self.queue_convert_button
        if not filename:
            self.status("Dönüştürmek için tamamlanmış bir indirme seçin.")
            return

        def transfer(target=None, immediate=False, choose=False):
            self.navigate(CONVERTER_PAGE)
            self.converter_page.from_download(filename, target, immediate, choose)

        self.menu([("MP3'e dönüştür", lambda: transfer("MP3", True)), ("MP4'e dönüştür", lambda: transfer("MP4", True)),
                   ("Başka biçim seç", lambda: transfer(choose=True)), ("Dönüştürücüde aç", lambda: transfer())], button)

    def update_details(self):
        ids = self.selected_ids()
        if not ids:
            self.detail_label.configure(text="İşaretli olanlar indirilir. Ayrıntı için bir satıra tıkla." if self.manager.jobs else "")
            return
        with self.manager.lock:
            job = self.manager.jobs.get(ids[0])
            if not job:
                return
            if job.error or job.warning:
                text = job.error or job.warning
            elif job.status in ACTIVE:
                text = f"Geçerli akış: {human_bytes(job.downloaded)} / {human_bytes(job.total) if job.total else '—'}  ·  {human_bytes(job.speed)}/sn  ·  Kalan: {duration_text(job.eta) if job.eta is not None else '—'}"
            else:
                text = job.filename or f"{job.media.channel or 'Kanal bilinmiyor'} · {job.media.title}"
        self.detail_label.configure(text=text[:140])

    def preview_details(self):
        media = self.current_media
        if not media:
            return
        formats = "\n".join(f"{f.get('format_id')} · {f.get('ext')} · {str(f['height'])+'p' if f.get('height') else 'ses'} · {human_bytes(f.get('filesize') or f.get('filesize_approx'))}" for f in media.formats)
        dialog = ctk.CTkToplevel(self)
        dialog.title("Kullanılabilir formatlar ve kaynak bilgisi")
        self.brand_window(dialog)
        dialog.geometry("600x460")
        dialog.transient(self)
        box = ctk.CTkTextbox(dialog, wrap="word")
        box.pack(fill="both", expand=True, padx=16, pady=16)
        box.insert("1.0", f"{media.title}\nKanal: {media.channel}\nSüre: {duration_text(media.duration)}\n\nKaynak formatları (boyut varsa tahminidir):\n{formats or 'Oynatma listesi girdisi; kaliteler indirme başlarken belirlenir.'}")
        box.configure(state="disabled")

    def refresh_history(self):
        self.history_revision += 1
        revision = self.history_revision
        self._background(lambda: self._emit({"type": "history", "rows": self.history.list(), 'revision': revision}))

    def clear_history(self):
        if not messagebox.askyesno('Geçmişi temizle',
                                  'Tüm indirme geçmişi kayıtları silinsin mi?\n\nİndirilen dosyalar korunur. Yeni tamamlanan indirmeler geçmişe eklenmeye devam eder.', parent=self):
            return
        self.history_revision += 1
        self.clear_history_button.configure(state='disabled')
        def clear():
            try:
                self.manager.records.join()
                count = self.history.clear()
                self._emit({'type': 'history_cleared', 'count': count})
            except Exception as exc:
                logging.exception('Geçmiş temizlenemedi')
                self._emit({'type': 'history_clear_error', 'message': friendly_error(exc)})
        self._background(clear)

    def save_settings(self, quiet=False):
        options = self.current_options()
        for key, variable in self.option_vars.items():
            setattr(options, key, variable.get())
        options.template, options.category, options.retries = self.template_var.get(), self.category_var.get(), int(self.retries_var.get())
        options.validate()
        self.settings.options = options
        self.settings.concurrency = int(self.concurrency_var.get())
        self.settings.theme = {"Koyu": "Dark", "Açık": "Light", "Sistem": "System"}[self.theme_var.get()]
        self.store.save(self.settings)
        with self.manager.lock:
            self.manager.concurrency = self.settings.concurrency
        ctk.set_appearance_mode(self.settings.theme)
        self.style_tree()
        if not quiet:
            self.status("Ayarlar kaydedildi. Yeni indirmelerde bu tercihler kullanılacak.")

    def ffmpeg_help(self):
        messagebox.showinfo("FFmpeg kurulumu", "FFmpeg ve FFprobe gereklidir.\n\n1. https://ffmpeg.org/download.html adresini açın.\n2. Windows için resmî sayfanın yönlendirdiği derlemeyi indirin.\n3. Arşivi açın; ffmpeg.exe ve ffprobe.exe içeren bin klasörünü PATH'e ekleyin.\n4. KecLoad'u yeniden başlatın.\n\nBu uygulama otomatik EXE indirmez. Terminalde ffmpeg -version ve ffprobe -version komutlarıyla doğrulayın.", parent=self)
        webbrowser.open("https://ffmpeg.org/download.html")

    def check_updates(self):
        self.status("yt-dlp sürümü PyPI üzerinden kontrol ediliyor…")
        def check():
            import json
            from importlib.metadata import version
            from urllib.request import urlopen
            from packaging.version import Version
            with urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=15) as response:
                result = json.loads(response.read(2 * 1024 * 1024))
            latest, installed = result["info"]["version"], version("yt-dlp")
            state = "Güncelleme mevcut" if Version(latest) > Version(installed) else "yt-dlp güncel"
            self._emit({"type": "update", "message": f"{state}\nKurulu: {installed}\nPyPI: {latest}\n\nKaynak kurulum:\npython -m pip install --upgrade -r requirements.txt\n\nEXE için bağımlılıkları güncelleyip yeniden paketleyin. KecLoad otomatik kod indirip çalıştırmaz.\nKecLoad sürümü: {__version__}; proje için yayımlanmış güncelleme sunucusu yapılandırılmadı."})
        self._background(check)

    def _first_run(self):
        if self.store.warning:
            messagebox.showwarning("Ayarlar", self.store.warning, parent=self)
            self.store.warning = ""
        if self.settings.accepted_terms:
            return
        accepted = messagebox.askokcancel("KecLoad'a hoş geldin", "KecLoad yalnızca indirme yetkisine sahip olduğun içerikler içindir.\n\nTelif ve platform koşullarına uymak senin sorumluluğundadır. DRM veya erişim koruması aşılmaz; hesap şifresi istenmez.\n\nAyarlar, indirme geçmişi ve teknik günlükler bu bilgisayarda saklanır. Bağlantı analizi/indirme YouTube'a; sürüm kontrolü yalnızca isteğinle PyPI'a bağlanır.\n\nBu koşullarla devam etmek için Tamam'ı seç.", parent=self)
        if accepted:
            self.settings.accepted_terms = True
            self.store.save(self.settings)
        else:
            self.status("İndirmeye başlamak için kullanım koşulları kabul edilmeli.")

    def _handle_event(self, event):
        kind = event["type"]
        if kind == "media":
            media = Media(**event["media"])
            uid = self.manager.add(media, deepcopy(self.analysis_options))
            if uid is None:
                uid = self.manager.find_open(media.id, self.analysis_options)
                if uid:
                    self.job_sources.setdefault(uid, set()).add(event.get('source_url', media.url))
                return
            if uid:
                self.job_sources.setdefault(uid, set()).add(event.get('source_url', media.url))
                # _tick refreshes rows and buttons once per batch of events.
                media = self.manager.jobs[uid].media
                self.status(f"Kuyruğa eklendi: {media.title}")
                if media.full:
                    self.current_media = media
                    self.preview_wanted = True
                    self._fit_preview()
                    self.preview_title.configure(text=media.title[:90])
                    quality = ", ".join(f"{height}p" for height in media.heights)
                    estimated = int(media.duration * int(self.analysis_options.quality) * 125) if media.duration and self.analysis_options.format == "MP3" else media.estimated_size
                    self.preview_info.configure(text=f"{media.channel[:35]}  ·  {duration_text(media.duration)}  ·  {quality[:45] or 'Ses'}  ·  Tahmini {human_bytes(estimated) if estimated else '—'}")
                    # CTkLabel keeps the native Tk image when image=None. Clear
                    # that reference before releasing the previous CTkImage.
                    self.preview_image._label.configure(image="")
                    self.preview_image.configure(image=None, text="♪")
                    self.thumb_reference = None
                    if media.thumbnail:
                        def thumbnail():
                            try:
                                data = cover_bytes(media.thumbnail)
                                if data:
                                    self._emit({"type": "thumbnail", "id": media.id, "data": data})
                            except Exception:
                                logging.info("Önizleme görseli yüklenemedi", exc_info=True)
                        self._background(thumbnail)
        elif kind == "thumbnail":
            if self.current_media and event["id"] == self.current_media.id:
                image = Image.open(io.BytesIO(event["data"]))
                self.thumb_reference = ctk.CTkImage(image, size=(100, 56))
                self.preview_image.configure(image=self.thumb_reference, text="")
        elif kind == "playlist":
            self.analysis_note.configure(text=f"{event['title'][:45]} · {event['count'] or '?'} içerik")
        elif kind == "analysis_done":
            self.status(f"Arama bitti · {event['count']} içerik · {event.get('skipped', 0)} erişilemeyen girdi atlandı.")
        elif kind == "analysis_idle":
            self.analyzing = False
            self._links_selection_changed()
            if self.page == 'Bağlantılarım':
                self.refresh_links()
            self._update_start_button(self.manager.snapshots())
            self.analysis_button.configure(state="normal", text="Videoları bul")
            self.analysis_stop.pack_forget()
        elif kind == "analysis_error":
            self.status(event["message"])
            messagebox.showwarning("Video bulunamadı", event["message"], parent=self)
        elif kind == "notice_error":
            messagebox.showerror("KecLoad", event["message"], parent=self)
        elif kind in {"disk", "update"}:
            messagebox.showinfo("Alan bilgisi" if kind == "disk" else "Güncelleme kontrolü", event.get("text") or event.get("message"), parent=self)
        elif kind == "text":
            self.urlbox.insert("end", "\n" + event["text"])
            self._schedule_input_save()
        elif kind == "history":
            if event.get('revision', self.history_revision) != self.history_revision:
                return
            previous = self.history_tree.selection()
            self.history_rows = {row["uid"]: row for row in event["rows"]}
            self.history_tree.delete(*self.history_tree.get_children())
            for row in event["rows"]:
                self.history_tree.insert("", "end", iid=row["uid"], tags=(STATUS_TAGS.get(row["status"], ""),),
                                         values=(row["title"], row["format"] + " " + self._quality_label(row["quality"], short=True),
                                                 row["status"], row["created"]))
            selected = next((uid for uid in previous if uid in self.history_rows), None)
            if selected is None:
                selected = next((row['uid'] for row in event['rows'] if row['path']), None)
            if selected:
                self.history_tree.selection_set(selected)
                self.history_tree.focus(selected)
            self._history_selection_changed()
        elif kind == 'links_changed':
            if self.page == 'Bağlantılarım':
                self.refresh_links()
        elif kind == 'links':
            if event['revision'] != self.links_revision:
                return
            previous = self.links_tree.selection()
            self.links_rows = {row['url']: row for row in event['rows']}
            self.links_tree.delete(*self.links_tree.get_children())
            for row in event['rows']:
                kind_label = f"{row['item_count']} kayıtlı video" if row['kind'] == 'Oynatma listesi' else row['kind']
                self.links_tree.insert('', 'end', iid=row['url'], values=(row['title'], row['url'], kind_label, row['created']))
            selected = [url for url in previous if self.links_tree.exists(url)]
            if selected:
                self.links_tree.selection_set(selected)
            self._links_selection_changed()
            self.links_detail.configure(text=f"{len(event['rows'])} kayıt. Birden fazla seçmek için Ctrl veya Shift kullan. Kayıt silmek indirilen dosyaları silmez.")
        elif kind == 'links_deleted':
            if event['urls']:
                text = self.urlbox.get('1.0', 'end-1c')
                cleaned = remove_completed_urls(text, set(event['urls']))
                if text != cleaned:
                    self.urlbox.delete('1.0', 'end')
                    self.urlbox.insert('1.0', cleaned)
            self.refresh_links()
            self.status(f"{event['count']} bağlantı kaydı kaldırıldı. İndirilen dosyalar korundu.")
        elif kind == 'links_delete_error':
            self._links_selection_changed()
            messagebox.showerror('Bağlantılar silinemedi', event['message'], parent=self)
        elif kind == 'links_save_error':
            restore, _ = parse_urls(event.get('restore_text', ''))
            current, _ = parse_urls(self.urlbox.get('1.0', 'end'))
            missing = [url for url in restore if url not in current]
            if missing:
                self.urlbox.insert('end', '\n' + '\n'.join(missing))
            messagebox.showwarning('Bağlantılar kaydedilemedi', event['message'], parent=self)
        elif kind == 'history_cleared':
            self.clear_history_button.configure(state='normal')
            self.refresh_history()
            self.status(f"{event['count']} geçmiş kaydı temizlendi. İndirilen dosyalar korundu.")
        elif kind == 'history_clear_error':
            self.clear_history_button.configure(state='normal')
            messagebox.showerror('Geçmiş temizlenemedi', event['message'], parent=self)

    def _tick(self):
        if self.closing:
            return
        for _ in range(80):
            try:
                self._handle_event(self.events.get_nowait())
            except queue.Empty:
                break
            except Exception:
                logging.exception("Arayüz olayı işlenemedi")
        jobs = self.manager.snapshots()
        self._update_start_button(jobs)
        existing = {job['uid'] for job in jobs}
        self.action_selection.intersection_update(existing)
        self.job_sources = {uid: sources for uid, sources in self.job_sources.items() if uid in existing}
        count = len(jobs)
        self.queue_page = min(self.queue_page, max(0, (count - 1) // PAGE_SIZE))
        visible = jobs[self.queue_page * PAGE_SIZE:(self.queue_page + 1) * PAGE_SIZE]
        ids = {job["uid"] for job in visible}
        for uid in self.tree.get_children():
            if uid not in ids:
                self.tree.delete(uid)
                self.last_rows.pop(uid, None)
        for index, job in enumerate(visible):
            uid, media, options = job["uid"], job["media"], job["options"]
            checked = job["selected"]
            image = self.check_images.get(checked, "")
            text = ("  " if image else "☑  " if checked else "☐  ") + media["title"]
            quality = self._quality_label(options["quality"], short=True)
            filled = int(job["progress"] * 6)
            progress = "▰" * filled + "▱" * (6 - filled) + f"  %{int(job['progress'] * 100)}" if job["progress"] else "—"
            values = (duration_text(media["duration"]) if media["duration"] is not None else "—",
                      options["format"] + " " + quality, progress, str(job["status"]))
            tag = STATUS_TAGS.get(job["status"], "warning" if job["error"] else "")
            signature = (text, values, tag, checked)
            if not self.tree.exists(uid):
                self.tree.insert("", "end", iid=uid, text=text, values=values, image=image, tags=(tag,))
            elif self.last_rows.get(uid) != signature:
                self.tree.item(uid, text=text, values=values, image=image, tags=(tag,))
            self.tree.move(uid, "", index)
            self.last_rows[uid] = signature
        self._sync_row_selection()
        selected = [job for job in jobs if job["selected"]]
        total = sum(job["progress"] for job in selected) / len(selected) if selected else 0
        completed = sum(job["status"] in {Status.DONE, Status.SKIPPED} for job in selected)
        self.queue_count.configure(text=f"{count} içerikten {len(selected)} tanesi işaretli" if count else "")
        if count and self.empty_state.winfo_manager():
            self.empty_state.place_forget()
        elif not count and not self.empty_state.winfo_manager():
            self.empty_state.place(relx=.5, rely=.55, anchor="center")
        if count > PAGE_SIZE and not self.pager.winfo_manager():
            self.pager.pack(side="right")
        elif count <= PAGE_SIZE and self.pager.winfo_manager():
            self.pager.pack_forget()
        self.page_label.configure(text=f"{self.queue_page + 1} / {max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE)}")
        self.total_label.configure(text=f"{completed}/{len(selected)} tamamlandı · %{int(total * 100)}" if selected else "")
        self.total_bar.set(total)
        if selected:
            self.total_bar.grid()
        else:
            self.total_bar.grid_remove()
        self.update_details()
        self.after(220, self._tick)

    def close(self):
        if self.closing:
            return
        active = any(j["status"] in ACTIVE or j["status"] == Status.QUEUED for j in self.manager.snapshots())
        converting = self.converter_page is not None and self.converter_page.queue.busy
        if (active or converting) and not messagebox.askyesno(
            "KecLoad'u kapat", "Devam eden ve bekleyen işlemler iptal edilecek. Kapatılsın mı?", parent=self
        ):
            return
        try:
            self.save_settings(quiet=True)
        except Exception:
            logging.exception("Kapatılırken ayarlar kaydedilemedi")
        self.closing = True
        if self.converter_page is not None:
            self.converter_page.begin_close()
        remaining_urls, _ = parse_urls(self.urlbox.get('1.0', 'end'))
        self.analysis_cancel.set()
        self.status("Arka plan işlemleri kapatılıyor…")
        # Joining threads must not block Tk while cancellation kills process trees.
        def cleanup():
            if self.converter_page is not None:
                self.converter_page.queue.close()
            self._remember_links([(url, url) for url in remaining_urls])
            for task in list(self.background_threads):
                task.join(timeout=5)
            self.manager.close()
            if self.analysis_thread:
                self.analysis_thread.join(timeout=20)
        thread = threading.Thread(target=cleanup, daemon=True)
        thread.start()
        def finish():
            if thread.is_alive():
                self.after(100, finish)
            else:
                self.destroy()
        self.after(100, finish)
