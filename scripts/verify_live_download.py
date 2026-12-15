"""Explicit manual end-to-end check for a user-provided YouTube URL."""
from dataclasses import asdict
import argparse
import json
import os
from pathlib import Path
import sys
import threading
from unittest.mock import patch

project = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project))
from kecload.engine import probe
from kecload.models import DownloadOptions, Media
from kecload.process import ProcessRunner

parser = argparse.ArgumentParser()
parser.add_argument('url')
parser.add_argument('--source', action='store_true')
parser.add_argument('--analyze-only', action='store_true')
parser.add_argument('--format', choices=['MP3', 'MP4'], default='MP3')
parser.add_argument('--quality', default='192')
parser.add_argument('--exe', type=Path)
parser.add_argument('--folder', type=Path)
parser.add_argument('--record-history', action='store_true')
args = parser.parse_args()
data = project / '.test-data' / ('live-source' if args.source else 'live-package')
data.mkdir(parents=True, exist_ok=True)
os.environ['KECLOAD_DATA_DIR'] = str(data)
cancel = threading.Event()
media_items, output = [], []
last_stage = ['']

def emit(event):
    kind = event['type']
    if kind == 'media':
        media_items.append(event['media'])
        item = event['media']
        print(json.dumps({'title': item['title'], 'duration': item['duration'], 'heights': item['heights']}, ensure_ascii=True), flush=True)
    elif kind == 'progress':
        stage = str(int(event.get('progress', 0) * 100) // 10)
        if stage != last_stage[0]:
            print('Download progress:', event.get('downloaded'), '/', event.get('total'), flush=True)
            last_stage[0] = stage
    elif kind == 'done':
        output.append(event['path'])
        print('Saved:', ascii(event['path']), flush=True)
    elif kind in {'processing', 'warning', 'analysis_done'}:
        print(json.dumps(event, ensure_ascii=True), flush=True)

def run(payload):
    if args.source:
        return ProcessRunner().run(payload, emit, cancel)
    exe = args.exe or project / 'dist' / 'KecLoad' / 'KecLoad.exe'
    with patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'executable', str(exe)):
        return ProcessRunner().run(payload, emit, cancel)

run({'action': 'analyze', 'url': args.url})
assert media_items, 'No media returned'
(data / 'analysis.json').write_text(json.dumps(media_items, ensure_ascii=False, indent=2), encoding='utf-8')
if not args.analyze_only:
    options = DownloadOptions(format=args.format, quality=args.quality,
                              folder=str((args.folder or project / 'Downloads').resolve()), compatible=args.format == 'MP4')
    run({'action': 'download', 'media': media_items[0], 'options': asdict(options)})
    assert len(output) == 1 and Path(output[0]).is_file(), output
    details = probe(Path(output[0]))
    assert any(s.get('codec_type') == 'audio' for s in details.get('streams', [])), details
    report = {'url': args.url, 'path': output[0], 'bytes': Path(output[0]).stat().st_size, 'probe': details,
              'packaged': not args.source, 'options': asdict(options)}
    (data / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    if args.record_history:
        from kecload.models import Job, Status
        from kecload.storage import History
        history = History(Path(os.environ['LOCALAPPDATA']) / 'KecLoad' / 'history.sqlite3')
        history.record(Job(Media(**media_items[0]), options, status=Status.DONE,
                           progress=1, filename=output[0]))
    print(json.dumps(report, ensure_ascii=True), flush=True)
