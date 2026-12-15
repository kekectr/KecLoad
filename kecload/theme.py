"""Colours, widget defaults and icons shared by every page. Pairs are (light, dark)."""
from functools import lru_cache
import os
from pathlib import Path

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFont

# The dark background and the blue come from the KecLoad logo badge.
BG = ("#F4F7FC", "#0A111B")
SIDEBAR = ("#FFFFFF", "#0E1724")
CARD = ("#FFFFFF", "#121D2C")
FIELD = ("#F4F7FC", "#0C1522")
BORDER = ("#DDE5F0", "#22324A")
TEXT = ("#13203A", "#EAF1FC")
MUTED = ("#5A6A85", "#93A5C2")
ACCENT = ("#2563EB", "#2F6BFF")
HOVER = ("#1D4FD0", "#1F57E0")
SOFT = ("#E9EFF9", "#1C2B41")
SOFT_HOVER = ("#DBE5F5", "#263956")
SELECTED = ("#DFE9FF", "#17305C")
SELECTED_TEXT = ("#1D4FD0", "#7FB0FF")
SUCCESS = ("#0E8A5F", "#3DDC97")
WARNING = ("#A15C00", "#FFC069")
DANGER = ("#C7303F", "#FF7B87")

# Code points shared by Segoe Fluent Icons and Segoe MDL2 Assets.
ICONS = {
    "home": 0xE80F, "link": 0xE71B, "history": 0xE81C, "convert": 0xE8AB, "settings": 0xE713,
    "download": 0xE896, "paste": 0xE77F, "folder": 0xE8B7, "file": 0xE8A5, "search": 0xE721,
    "add": 0xE710, "pause": 0xE769, "play": 0xE768, "more": 0xE712, "delete": 0xE74D,
    "refresh": 0xE72C, "save": 0xE74E, "copy": 0xE8C8, "close": 0xE711,
    "down": 0xE70D, "up": 0xE70E, "checked": 0xE73A, "unchecked": 0xE739,
}


def apply_widget_theme():
    ctk.set_default_color_theme("blue")
    theme = ctk.ThemeManager.theme
    white = ("#FFFFFF", "#FFFFFF")
    updates = {
        "CTk": {"fg_color": BG},
        "CTkToplevel": {"fg_color": BG},
        "CTkFrame": {"fg_color": CARD, "top_fg_color": CARD, "border_color": BORDER},
        "CTkButton": {"fg_color": ACCENT, "hover_color": HOVER, "corner_radius": 8},
        "CTkLabel": {"text_color": TEXT},
        "CTkEntry": {"fg_color": FIELD, "border_color": BORDER, "border_width": 1, "corner_radius": 8,
                     "text_color": TEXT, "placeholder_text_color": MUTED},
        "CTkTextbox": {"fg_color": FIELD, "border_color": BORDER, "text_color": TEXT},
        "CTkCheckBox": {"fg_color": ACCENT, "hover_color": HOVER, "border_color": MUTED, "border_width": 2,
                        "checkmark_color": white, "text_color": TEXT},
        "CTkSwitch": {"fg_color": ("#C3CEDF", "#33455F"), "progress_color": ACCENT,
                      "text_color": TEXT},
        "CTkOptionMenu": {"fg_color": SOFT, "button_color": SOFT, "button_hover_color": SOFT_HOVER,
                          "text_color": TEXT, "corner_radius": 8},
        "CTkSegmentedButton": {"fg_color": SOFT, "text_color": TEXT, "selected_color": ACCENT, "selected_hover_color": HOVER,
                               "unselected_color": SOFT, "unselected_hover_color": SOFT_HOVER, "corner_radius": 8},
        "CTkProgressBar": {"fg_color": SOFT, "progress_color": ACCENT, "border_width": 0},
        "CTkScrollbar": {"button_color": ("#C3CEDF", "#2B3D57"), "button_hover_color": ("#A9B8CF", "#3A5175")},
        "DropdownMenu": {"fg_color": CARD, "hover_color": SOFT_HOVER, "text_color": TEXT},
    }
    theme["CTkFont"]["family"] = "Segoe UI"
    for widget, values in updates.items():
        theme[widget].update({key: list(value) if isinstance(value, tuple) else value for key, value in values.items()})


class Segmented(ctk.CTkSegmentedButton):
    """Segmented button whose selected segment keeps white text in the light theme."""

    def _select_button_by_value(self, value):
        super()._select_button_by_value(value)
        if value in self._buttons_dict:
            self._buttons_dict[value].configure(text_color="#FFFFFF")

    def _unselect_button_by_value(self, value):
        super()._unselect_button_by_value(value)
        if value in self._buttons_dict:
            self._buttons_dict[value].configure(text_color=TEXT)


class Switch(ctk.CTkSwitch):
    """Switch whose knob stays visible on a white card."""

    def _draw(self, no_color_updates=False):
        self._button_color = self._button_hover_color = (HOVER[0] if self._check_state else "#7486A3", "#FFFFFF")
        super()._draw()


@lru_cache
def _font(size):
    # Segoe Fluent Icons ships with Windows 11, MDL2 Assets with Windows 10.
    for name in ("SegoeIcons.ttf", "segmdl2.ttf"):
        path = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Fonts" / name
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return None


def glyph(name, size, color):
    """Render an icon as a PIL image, or None where the system icon font is missing."""
    font = _font(size)
    if font is None:
        return None
    image = Image.new("RGBA", (size, size), color + "00")
    ImageDraw.Draw(image).text((size / 2, size / 2), chr(ICONS[name]), font=font, fill=color, anchor="mm")
    return image


@lru_cache
def icon(name, color=TEXT, size=16):
    pair = (color, color) if isinstance(color, str) else color
    light, dark = (glyph(name, size * 4, shade) for shade in pair)
    return ctk.CTkImage(light, dark, size=(size, size)) if light else None
