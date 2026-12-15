"""Native Explorer file drops for the Tk top-level window on Windows."""
import ctypes
from ctypes import wintypes
import logging
import os


class FileDrop:
    def __init__(self, root, receive):
        self.hwnd = None
        if os.name != "nt":
            return
        try:
            self._install(root, receive)
        except (OSError, AttributeError):
            logging.exception("Windows sürükle-bırak başlatılamadı")

    def _install(self, root, receive):
        shell = ctypes.WinDLL("shell32")
        common = ctypes.WinDLL("comctl32")
        user = ctypes.WinDLL("user32")
        uint_ptr, long_ptr = ctypes.c_size_t, ctypes.c_ssize_t
        subclass = ctypes.WINFUNCTYPE(long_ptr, wintypes.HWND, wintypes.UINT,
                                      uint_ptr, long_ptr, uint_ptr, uint_ptr)
        user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        user.GetAncestor.restype = wintypes.HWND
        shell.DragAcceptFiles.argtypes = (wintypes.HWND, wintypes.BOOL)
        shell.DragAcceptFiles.restype = None
        shell.DragFinish.argtypes = (wintypes.HANDLE,)
        shell.DragFinish.restype = None
        shell.DragQueryFileW.argtypes = (wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
        shell.DragQueryFileW.restype = wintypes.UINT
        common.SetWindowSubclass.argtypes = (wintypes.HWND, subclass, uint_ptr, uint_ptr)
        common.SetWindowSubclass.restype = wintypes.BOOL
        common.RemoveWindowSubclass.argtypes = (wintypes.HWND, subclass, uint_ptr)
        common.RemoveWindowSubclass.restype = wintypes.BOOL
        common.DefSubclassProc.argtypes = (wintypes.HWND, wintypes.UINT, uint_ptr, long_ptr)
        common.DefSubclassProc.restype = long_ptr
        root.update_idletasks()
        hwnd = user.GetAncestor(root.winfo_id(), 2)  # GA_ROOT includes Tk's native wrapper.

        @subclass
        def handle(window, message, wparam, lparam, identifier, data):
            if message != 0x0233:  # WM_DROPFILES
                return common.DefSubclassProc(window, message, wparam, lparam)
            try:
                count = shell.DragQueryFileW(wparam, 0xFFFFFFFF, None, 0)
                paths = []
                for index in range(count):
                    length = shell.DragQueryFileW(wparam, index, None, 0)
                    buffer = ctypes.create_unicode_buffer(length + 1)
                    shell.DragQueryFileW(wparam, index, buffer, len(buffer))
                    paths.append(buffer.value)
                root.after_idle(lambda: receive(paths))
            except Exception:
                logging.exception("Bırakılan dosyalar okunamadı")
            finally:
                shell.DragFinish(wparam)
            return 0

        if hwnd and common.SetWindowSubclass(hwnd, handle, 1, 0):
            self.hwnd, self.handle = hwnd, handle
            self.shell, self.common = shell, common
            shell.DragAcceptFiles(hwnd, True)

    def close(self):
        if self.hwnd:
            self.shell.DragAcceptFiles(self.hwnd, False)
            self.common.RemoveWindowSubclass(self.hwnd, self.handle, 1)
            self.hwnd = None

