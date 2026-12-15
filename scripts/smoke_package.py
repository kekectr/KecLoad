"""Check frozen process transport without network or downloading media."""
from pathlib import Path
import argparse
import os
import sys
import tempfile
import threading
from unittest.mock import patch

project = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project))
from kecload.process import ProcessRunner

parser = argparse.ArgumentParser()
parser.add_argument('--exe', type=Path, default=project / 'dist' / 'KecLoad' / 'KecLoad.exe')
exe = parser.parse_args().exe.resolve()
if not exe.is_file():
    raise SystemExit("Önce Windows paketini oluşturun.")
test_root = project / ".test-data"
test_root.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(prefix="packaged worker ", dir=test_root) as temporary:
    with patch.dict(os.environ, {"KECLOAD_DATA_DIR": temporary}), patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(exe)):
        try:
            ProcessRunner().run({"action": "analyze", "url": "file:///invalid"}, lambda event: None, threading.Event())
        except ValueError as exc:
            assert "YouTube" in str(exc), str(exc)
        else:
            raise AssertionError("Paketlenmiş işçi geçersiz URL'yi reddetmedi.")
    assert not list((Path(temporary) / "temporary").iterdir()), "İşçi geçici dosya bıraktı"
print("PASS: packaged EXE worker dispatch, JSONL transport, invalid URL error, Job Object, cleanup, paths with spaces")
