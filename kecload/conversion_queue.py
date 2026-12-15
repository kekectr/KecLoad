"""Separate local conversion queue. Only the owner thread updates job state."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event
import time
from uuid import uuid4

from .converter import ConversionOptions, Converter, MediaInfo, Progress
from .models import Status
from .process import Cancelled


@dataclass
class ConversionJob:
    path: Path
    mode: str
    uid: str = field(default_factory=lambda: uuid4().hex)
    status: str = "İnceleniyor"
    info: MediaInfo | None = None
    override: str | None = None
    request: tuple[str, ConversionOptions, Path] | None = None
    progress: Progress | None = None
    output: Path | None = None
    error: str = ""
    started: float = 0
    cancel: Event = field(default_factory=Event)


class ConversionQueue:
    def __init__(self, converter=None):
        self.converter = converter or Converter()
        self.jobs: dict[str, ConversionJob] = {}
        self._inspect = ThreadPoolExecutor(max_workers=2, thread_name_prefix="medya-inceleme")
        self._convert = ThreadPoolExecutor(max_workers=1, thread_name_prefix="medya-donusturme")
        self._events = SimpleQueue()
        self._stop = Event()
        self._probes = {}
        self._active = None
        self._detection = None
        self.detection_error = ""

    def discover(self):
        if self._detection is None:
            self._detection = self._inspect.submit(self.converter.discover, self._stop)

    def add(self, path, mode, target=None):
        job = ConversionJob(Path(path), mode, override=target)
        self.jobs[job.uid] = job
        self._probe(job)
        return job

    def _probe(self, job):
        job.status, job.error = "İnceleniyor", ""
        self._probes[job.uid] = self._inspect.submit(self.converter.probe, job.path, job.cancel)

    def enqueue(self, job, target, options, folder):
        if job.status != Status.READY:
            return
        job.request = target, options, Path(folder)
        job.status = Status.QUEUED

    def retry(self, job):
        if job.status not in (Status.ERROR, Status.CANCELLED):
            return
        job.cancel, job.error, job.progress = Event(), "", None
        if job.info is None:
            self._probe(job)
        else:
            job.status = Status.QUEUED if job.request else Status.READY

    def reset(self, job):
        if job.status in (Status.ERROR, Status.CANCELLED) and job.info:
            job.cancel, job.error, job.progress, job.request = Event(), "", None, None
            job.status = Status.READY

    def cancel(self, job):
        if job.status in (Status.QUEUED, "İnceleniyor"):
            job.cancel.set()
            future = self._probes.pop(job.uid, None)
            if future:
                future.cancel()
            job.status = Status.CANCELLED
        elif job.status == Status.PROCESSING:
            job.cancel.set()

    def remove(self, job):
        if job.status != Status.PROCESSING:
            self.cancel(job)
            self.jobs.pop(job.uid, None)

    @property
    def busy(self):
        return any(job.status in (Status.QUEUED, Status.PROCESSING, "İnceleniyor") for job in self.jobs.values())

    def poll(self):
        if self._detection is not None and self._detection.done():
            try:
                self._detection.result()
            except Exception as exc:
                self.detection_error = str(exc)
            self._detection = None
        for uid, future in list(self._probes.items()):
            if not future.done():
                continue
            job = self.jobs[uid]
            try:
                job.info = future.result()
                job.status = Status.READY
            except Exception as exc:
                job.status, job.error = Status.ERROR, str(exc)
            del self._probes[uid]
        while True:
            try:
                uid, progress = self._events.get_nowait()
            except Empty:
                break
            job = self.jobs.get(uid)
            if job and job.status == Status.PROCESSING:
                job.progress = progress
        if self._active:
            job, future = self._active
            if not future.done():
                return
            try:
                job.output = future.result()
                job.status = Status.DONE
                job.progress = Progress(100, time.monotonic() - job.started, phase=str(Status.DONE))
            except Cancelled:
                job.status = Status.CANCELLED
            except Exception as exc:
                job.status, job.error = Status.ERROR, str(exc)
            self._active = None
        if not self._stop.is_set() and self.converter.capabilities:
            job = next((job for job in self.jobs.values() if job.status == Status.QUEUED), None)
            if job:
                job.started = time.monotonic()
                job.status = Status.PROCESSING
                uid = job.uid
                self._active = job, self._convert.submit(self.converter.convert, job.info, *job.request, job.cancel,
                                                          lambda event: self._events.put((uid, event)))

    def close(self):
        self._stop.set()
        for job in self.jobs.values():
            job.cancel.set()
        self._inspect.shutdown(cancel_futures=True)
        self._convert.shutdown(cancel_futures=True)

