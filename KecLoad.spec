# Build a complete folder; keep CustomTkinter fonts/themes and yt-dlp EJS data.
from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

yd_data, yd_bins, yd_hidden = collect_all('yt_dlp')
ejs_data, ejs_bins, ejs_hidden = collect_all('yt_dlp_ejs')
datas = collect_data_files('customtkinter') + yd_data + ejs_data
datas += copy_metadata('yt-dlp') + copy_metadata('yt-dlp-ejs')
datas += [('assets', 'assets'), ('README.md', '.')]
a = Analysis(['main.py'], pathex=[], binaries=yd_bins + ejs_bins, datas=datas,
             hiddenimports=yd_hidden + ejs_hidden, hookspath=[], runtime_hooks=[],
             excludes=['pytest', 'unittest'], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='KecLoad',
          icon='assets/kecload.ico',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=False, disable_windowed_traceback=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='KecLoad')
