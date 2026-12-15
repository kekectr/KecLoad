"""Windows desktop entry point and frozen worker dispatch."""
import os
from pathlib import Path
import sys


def use_bundled_tools():
    """The installer ships FFmpeg and Node.js in "tools"; prefer them over PATH."""
    tools = Path(sys.executable).resolve().parent / "tools"
    if getattr(sys, "frozen", False) and tools.is_dir():
        os.environ["PATH"] = str(tools) + os.pathsep + os.environ.get("PATH", "")


def main():
    use_bundled_tools()
    if "--worker" in sys.argv:
        from kecload.worker import main as worker_main
        return worker_main()
    from kecload.storage import setup_logging
    setup_logging()
    if sys.platform == "win32":
        import ctypes
        if getattr(sys, "frozen", False):
            # Setup and uninstall ask to close KecLoad while this name exists.
            # Windows releases it when the process ends.
            ctypes.windll.kernel32.CreateMutexW(None, False, "KecLoad.Desktop")
        else:
            # Otherwise the taskbar groups a source run under Python's own icon.
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("KecLoad.Desktop")
    from kecload.ui import App
    app = App()
    app.mainloop()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        import logging
        logging.exception("KecLoad başlatılamadı")
        from tkinter import Tk, messagebox
        root = Tk()
        root.withdraw()
        messagebox.showerror("KecLoad başlatılamadı", "Uygulama başlatılamadı. Python bağımlılıklarını ve %LOCALAPPDATA%\\KecLoad\\kecload.log dosyasını kontrol edin.")
        root.destroy()
        raise
