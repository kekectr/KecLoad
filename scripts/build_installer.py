"""Bundle dist/KecLoad with FFmpeg and Node.js into dist/KecLoad-Kurulum.exe."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image

project = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project))
from kecload import __version__

stage = project / "build" / "installer"
NOTICE = """KecLoad ile birlikte dağıtılan üçüncü taraf programlar
======================================================

FFmpeg (ffmpeg.exe, ffprobe.exe)
  {ffmpeg}
  Lisans: GNU GPL v3 (FFmpeg-LICENSE.txt)
  Kaynak kodu ve derleme bilgisi: FFmpeg-README.txt, https://ffmpeg.org, https://www.gyan.dev/ffmpeg/builds/

Node.js (node.exe)
  {node}
  Telif hakkı: Node.js contributors, Joyent, Inc. ve diğerleri
  Lisans: MIT ve içerdiği bileşenlerin lisansları
  Tam lisans metni ve kaynak kodu: https://github.com/nodejs/node/blob/{node}/LICENSE

Bu programlar değiştirilmeden, ayrı süreçler olarak çalıştırılır.
"""


def tool(name):
    found = shutil.which(name)
    if not found:
        raise SystemExit(f"{name} bulunamadı; kurulum paketine eklenemez.")
    return Path(found).resolve()  # winget exposes FFmpeg through links


def first_line(path, option):
    return subprocess.run([path, option], capture_output=True, text=True, check=True).stdout.splitlines()[0].strip()


def find_compiler():
    roots = [Path(os.environ["LOCALAPPDATA"]) / "Programs", Path(os.environ["ProgramFiles(x86)"]), Path(os.environ["ProgramFiles"])]
    candidates = [root / "Inno Setup 6" / "ISCC.exe" for root in roots]
    compiler = shutil.which("ISCC") or next((path for path in candidates if path.is_file()), None)
    if not compiler:
        raise SystemExit("Inno Setup 6 bulunamadı: winget install JRSoftware.InnoSetup")
    return compiler


def wizard_images():
    background = (11, 17, 26)
    badge = Image.open(project / "assets" / "kecload.ico").convert("RGBA")
    logo = Image.open(project / "assets" / "logo-dark.png").convert("RGBA")
    large = Image.new("RGB", (328, 628), background)
    logo.thumbnail((270, 270), Image.Resampling.LANCZOS)
    large.paste(logo, ((328 - logo.width) // 2, (628 - logo.height) // 2), logo)
    large.save(stage / "wizard.bmp")
    badge.thumbnail((110, 110), Image.Resampling.LANCZOS)
    small = Image.new("RGB", (110, 110), "white")
    small.paste(badge, (0, 0), badge)
    small.save(stage / "wizard-small.bmp")


def main():
    if not (project / "dist" / "KecLoad" / "KecLoad.exe").is_file():
        raise SystemExit("Önce build_windows.bat ile uygulamayı derleyin.")
    compiler = find_compiler()
    ffmpeg, ffprobe, node = tool("ffmpeg"), tool("ffprobe"), tool("node")
    license_folder = ffmpeg.parent.parent
    shutil.rmtree(stage, ignore_errors=True)
    tools = stage / "tools"
    tools.mkdir(parents=True)
    for path in (ffmpeg, ffprobe, node):
        shutil.copy2(path, tools / path.name)
    # FFmpeg's licence has to travel with the binaries, so a missing file stops the build.
    shutil.copy2(license_folder / "LICENSE", tools / "FFmpeg-LICENSE.txt")
    shutil.copy2(license_folder / "README.txt", tools / "FFmpeg-README.txt")
    (tools / "UCUNCU-TARAF-LISANSLARI.txt").write_text(
        NOTICE.format(ffmpeg=first_line(ffmpeg, "-version"), node=first_line(node, "--version")), encoding="utf-8-sig")
    wizard_images()
    subprocess.run([str(compiler), "/Qp", f"/DAppVersion={__version__}", f"/DStageDir={stage}",
                    str(project / "installer" / "KecLoad.iss")], check=True)
    output = project / "dist" / "KecLoad-Kurulum.exe"
    print(f"Hazır: {output} ({output.stat().st_size / 1024 ** 2:.0f} MB)")


if __name__ == "__main__":
    main()
