"""JSON-lines subprocess boundary used by both source and packaged applications."""
import json
import logging
import sys

from .errors import friendly_error
from .storage import setup_logging


def main():
    # PyInstaller --windowed deliberately sets stdout/stdin to None on Windows.
    # Transport uses dedicated UTF-8 files supplied by the parent in that build.
    from pathlib import Path
    input_path, event_path = Path(sys.argv[-2]), Path(sys.argv[-1])
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    # Parent assigns the worker to its kill-on-close Job before permitting any
    # child processes to start. This also makes parent crashes safe for FFmpeg.
    if payload.get("gate"):
        import time
        deadline = time.monotonic() + 15
        while not Path(payload["gate"]).exists():
            if time.monotonic() > deadline:
                return 1
            time.sleep(.02)
    with event_path.open("w", encoding="utf-8", buffering=1) as events:
        def emit(value):
            events.write(json.dumps(value, ensure_ascii=True) + "\n")
            events.flush()
        try:
            setup_logging()
            from .engine import analyze, download
            if payload["action"] == "analyze":
                analyze(payload["url"], emit)
            elif payload["action"] == "download":
                download(payload, emit)
            else:
                raise ValueError("Bilinmeyen işlem.")
            emit({"type": "finished"})
            return 0
        except Exception as exc:
            logging.exception("Arka plan işlemi başarısız")
            emit({"type": "error", "message": friendly_error(exc)})
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
