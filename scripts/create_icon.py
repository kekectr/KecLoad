"""Copy the brand assets the application uses out of KecLoad_Logo_Paketi.zip."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from PIL import Image

project = Path(__file__).resolve().parent.parent
assets = project / "assets"
root = "KecLoad_Logo_Paketi/"

with ZipFile(project / "KecLoad_Logo_Paketi.zip") as package:
    (assets / "kecload.ico").write_bytes(package.read(root + "04_Windows_ICO/kecload_renkli_rozet.ico"))
    # The coloured wordmark is partly white, so the light theme uses the black one.
    for source, target in (("01_Renkli/Yatay_Logo/kecload_yatay_renkli_seffaf.png", "logo-dark.png"),
                           ("03_Siyah/Yatay_Logo/kecload_yatay_siyah_seffaf.png", "logo-light.png")):
        image = Image.open(BytesIO(package.read(root + source))).convert("RGBA")
        image = image.crop(image.getchannel("A").getbbox())
        image.thumbnail((640, 640), Image.Resampling.LANCZOS)
        image.save(assets / target, optimize=True)
