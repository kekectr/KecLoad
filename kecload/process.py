from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

from .storage import data_directory


class Cancelled(Exception):
    pass


def kill_tree(process, owned_job=None):
    if owned_job is not None:
        owned_job.terminate()
        process.wait(timeout=15)
        return
    if process.poll() is not None:
        return
    if os.name == "nt":
        # PID is from our own Popen handle, no shell and no interpolated input.
        result = subprocess.run([str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "taskkill.exe"),
                        "/PID", str(process.pid), "/T", "/F"], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=15)
        if result.returncode and process.poll() is None:
            process.kill()
            process.wait(timeout=15)
            raise RuntimeError("Alt süreç ağacı kapatılamadı. Windows işlem izinlerini kontrol edin.")
    else:
        import signal
        os.killpg(process.pid, signal.SIGKILL)
    if process.poll() is None:
        process.kill()
    process.wait(timeout=15)


class ProcessRunner:
    def run(self, payload, emit, cancel: threading.Event):
        temp_root = data_directory() / "temporary"
        temp_root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="task-", dir=temp_root) as temporary:
            work = Path(temporary)
            gate = work / "start.gate"
            payload = {**payload, "work": str(work), "gate": str(gate)}
            request, event_file = work / "request.json", work / "events.jsonl"
            request.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            event_file.touch()
            if getattr(sys, "frozen", False):
                command = [sys.executable, "--worker", str(request), str(event_file)]
            else:
                command = [sys.executable, "-m", "kecload.worker", str(request), str(event_file)]
            kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
            staged, error, finished = None, None, False
            # Retain stderr for startup/import failures; never pipe a stream that
            # nobody drains. Children do not inherit a console or user input.
            with (work / "stderr.log").open("wb") as stderr:
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=stderr, cwd=str(Path(__file__).resolve().parent.parent), **kwargs)
                owned_job = None
                try:
                    if os.name == "nt":
                        from .windows_job import WindowsJob
                        try:
                            owned_job = WindowsJob()
                            owned_job.assign(process)
                        except Exception:
                            if owned_job is not None:
                                owned_job.close()
                            owned_job = None
                            process.kill()
                            process.wait(timeout=15)
                            raise
                    gate.touch()
                    with event_file.open(encoding="utf-8") as events:
                        pending = ""
                        while True:
                            if cancel.is_set():
                                raise Cancelled()
                            chunk = events.read()
                            if chunk:
                                pending += chunk
                            while "\n" in pending:
                                line, pending = pending.split("\n", 1)
                                if not line:
                                    continue
                                event = json.loads(line)
                                if event["type"] == "staged":
                                    staged = event
                                elif event["type"] == "error":
                                    error = event["message"]
                                elif event["type"] == "finished":
                                    finished = True
                                else:
                                    emit(event)
                            if process.poll() is not None:
                                # Re-enter once if exit raced with the last flush.
                                chunk = events.read()
                                if chunk:
                                    pending += chunk
                                    continue
                                break
                            cancel.wait(.06)
                    if error:
                        raise ValueError(error)
                    if process.returncode != 0 or not finished:
                        logging.error("Worker exit %s: %s", process.returncode,
                                      (work / "stderr.log").read_text(encoding="utf-8", errors="replace"))
                        raise ValueError("Arka plan işlemi başlatılamadı. Günlük dosyasını kontrol edin.")
                    if cancel.is_set():
                        raise Cancelled()
                    if staged:
                        from .files import publish_file
                        target = publish_file(Path(staged["source"]), Path(staged["folder"]), staged["name"], staged["extension"])
                        emit({"type": "done", "path": str(target)})
                finally:
                    try:
                        if process.poll() is None:
                            kill_tree(process, owned_job)
                    finally:
                        if owned_job is not None:
                            owned_job.close()
