from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, replace
import logging
import queue
from copy import deepcopy
import threading

from .errors import friendly_error
from .models import ACTIVE, TERMINAL, Job, Status
from .music import music_metadata
from .process import Cancelled, ProcessRunner


class QueueManager:
    def __init__(self, history, concurrency=2, runner=None):
        self.history = history
        self.concurrency = concurrency
        self.runner = runner or ProcessRunner()
        self.jobs: OrderedDict[str, Job] = OrderedDict()
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.paused = False
        self.active = {}
        self.records = queue.Queue()
        self.writer = threading.Thread(target=self._write_records, name="history-writer", daemon=True)
        self.writer.start()
        self.thread = threading.Thread(target=self._schedule, name="queue-scheduler", daemon=True)
        self.thread.start()

    def add(self, media, options):
        options.validate()
        with self.lock:
            if self.find_open(media.id, options):
                return None
            job = Job(self._named(media, options), options, media)
            self.jobs[job.uid] = job
            return job.uid

    def find_open(self, media_id, options):
        key = (media_id, options.format, options.quality)
        with self.lock:
            return next((job.uid for job in self.jobs.values() if job.status not in TERMINAL
                         and (job.media.id, job.options.format, job.options.quality) == key), None)

    @staticmethod
    def _named(media, options):
        return music_metadata(media) if options.format == "MP3" and options.clean_music_names else media

    def apply_options(self, options):
        """Give selected, not yet started jobs new options.

        Jobs whose source lacks the requested quality are deselected with an
        explanation instead of blocking the others. Returns (ready, rejected).
        """
        options.validate()
        ready = rejected = 0
        with self.lock:
            for job in self.jobs.values():
                if not job.selected or job.status != Status.READY:
                    continue
                job.error = ""
                if (options.format == "MP4" and options.quality != "best" and job.media.full
                        and int(options.quality) not in job.media.heights):
                    available = ", ".join(f"{height}p" for height in job.media.heights) or "yok"
                    job.selected = False
                    job.error = f"{options.quality}p bu videoda mevcut değil. Mevcut: {available}. Kaliteyi değiştirip yeniden seçin."
                    rejected += 1
                    continue
                # Song-name cleanup moves the artist out of the title. MP4 names
                # only use the title, so start again from the analyzed names.
                if not job.media.metadata_edited:
                    job.media = self._named(job.source, options)
                elif options.format == "MP4" and job.media.title == music_metadata(job.source).title:
                    job.media = replace(job.media, title=job.source.title)
                job.options = deepcopy(options)
                ready += 1
        return ready, rejected

    def snapshots(self):
        with self.lock:
            return [j.snapshot() for j in self.jobs.values()]

    def start(self):
        with self.lock:
            for job in self.jobs.values():
                if job.selected and job.status == Status.READY:
                    job.status = Status.QUEUED
            self.paused = False
        self.wake.set()

    def pause(self):
        with self.lock:
            self.paused = not self.paused
        self.wake.set()

    def select(self, uid, value):
        with self.lock:
            job = self.jobs[uid]
            job.selected = bool(value)
            if not value and job.status == Status.QUEUED:
                job.status = Status.READY

    def retry(self, uid):
        with self.lock:
            job = self.jobs[uid]
            if job.status not in {Status.ERROR, Status.CANCELLED}:
                return
            job.status, job.error, job.progress, job.selected = Status.QUEUED, "", 0, True
        self.wake.set()

    def cancel(self, uid):
        with self.lock:
            job = self.jobs[uid]
            if uid in self.active:
                self.active[uid][0].set()
            elif job.status in {Status.READY, Status.QUEUED}:
                job.status = Status.CANCELLED
                self._record(job)

    def cancel_all(self):
        with self.lock:
            for uid in list(self.jobs):
                self.cancel(uid)

    def remove(self, uid):
        with self.lock:
            if uid in self.active:
                return False
            self.jobs.pop(uid, None)
            return True

    def move(self, uid, offset):
        with self.lock:
            ids = list(self.jobs)
            index = ids.index(uid)
            new = max(0, min(len(ids) - 1, index + offset))
            ids[index], ids[new] = ids[new], ids[index]
            self.jobs = OrderedDict((key, self.jobs[key]) for key in ids)

    def edit(self, uid, **values):
        with self.lock:
            job = self.jobs[uid]
            if job.status not in {Status.READY, Status.ERROR, Status.CANCELLED}:
                return False
            for key, value in values.items():
                if key in {"title", "artist", "album", "year"}:
                    setattr(job.media, key, value)
                    job.media.metadata_edited = True
            return True

    def _record(self, job):
        self.records.put(deepcopy(job))

    def _write_records(self):
        while True:
            job = self.records.get()
            try:
                if job is None:
                    return
                self.history.record(job)
            except Exception:
                logging.exception("Geçmiş kaydedilemedi")
                with self.lock:
                    if job.uid in self.jobs:
                        self.jobs[job.uid].warning = "İşlem durumu geçmiş veritabanına yazılamadı."
            finally:
                self.records.task_done()

    def _schedule(self):
        while not self.stopping.is_set():
            self.wake.wait(.2)
            self.wake.clear()
            with self.lock:
                if self.paused or self.stopping.is_set():
                    continue
                for job in self.jobs.values():
                    if len(self.active) >= self.concurrency:
                        break
                    if job.status != Status.QUEUED or not job.selected:
                        continue
                    key = (job.media.id, job.options.format, job.options.quality)
                    if job.options.skip_duplicates and any(
                        (self.jobs[uid].media.id, self.jobs[uid].options.format, self.jobs[uid].options.quality) == key
                        for uid in self.active
                    ):
                        continue
                    event = threading.Event()
                    thread = threading.Thread(target=self._run, args=(job.uid, event), daemon=True)
                    self.active[job.uid] = (event, thread)
                    job.status = Status.RUNNING
                    thread.start()

    def _run(self, uid, cancel):
        with self.lock:
            job = self.jobs[uid]
        try:
            self.records.join()
            previous = self.history.find(job.media.id, job.options) if job.options.skip_duplicates else None
            if cancel.is_set():
                raise Cancelled()
            if previous:
                with self.lock:
                    job.status, job.filename, job.progress = Status.SKIPPED, previous, 1
            else:
                self.runner.run({"action": "download", "media": asdict(job.media), "options": asdict(job.options)},
                                lambda event: self._event(uid, event), cancel)
                with self.lock:
                    if job.status != Status.DONE:
                        raise ValueError("İndirilen dosya doğrulanamadı.")
        except Cancelled:
            with self.lock:
                job.status, job.error = Status.CANCELLED, "İndirme kullanıcı tarafından iptal edildi."
        except Exception as exc:
            logging.exception("İndirme başarısız: %s", job.media.id)
            with self.lock:
                job.status, job.error = Status.ERROR, friendly_error(exc)
        finally:
            # Keep this slot occupied until its history record is queued. Database
            # writes happen on a separate thread and never hold the UI state lock.
            with self.lock:
                self._record(job)
                self.active.pop(uid, None)
            self.wake.set()

    def _event(self, uid, event):
        with self.lock:
            job = self.jobs[uid]
            if event["type"] == "progress":
                job.progress = max(job.progress, event.get("progress") or 0)
                for key in ("downloaded", "total", "speed", "eta"):
                    setattr(job, key, event.get(key))
            elif event["type"] == "processing":
                job.status, job.progress, job.speed, job.eta = Status.PROCESSING, event["progress"], 0, None
            elif event["type"] == "done":
                job.status, job.progress, job.filename = Status.DONE, 1, event["path"]
            elif event["type"] == "warning":
                job.warning = event["message"]

    def close(self):
        if self.stopping.is_set():
            return
        self.stopping.set()
        self.wake.set()
        with self.lock:
            threads = list(self.active.values())
            for event, _ in threads:
                event.set()
            for uid, job in self.jobs.items():
                if uid not in self.active and job.status == Status.QUEUED:
                    job.status = Status.CANCELLED
                    job.error = "Uygulama kapatılırken bekleyen indirme iptal edildi."
                    self._record(job)
        for _, thread in threads:
            thread.join(timeout=20)
        self.thread.join(timeout=2)
        self.records.put(None)
        self.writer.join(timeout=15)
