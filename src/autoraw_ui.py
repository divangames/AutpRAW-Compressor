"""Palettes and Tk controls for the AutoRAW workspace."""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk


PALETTES = {
    "light": dict(
        BG="#f5f7fb", PANEL="#ffffff", PANEL_L="#e9eef6",
        SURFACE="#ffffff", BORDER="#d5dde9", TEXT="#172337", TEXT2="#52627a",
        ACCENT="#1d5bcf", ACCENT_H="#184dab", SEL="#deeaff",
        INPUT="#f9fbfe", BTN="#ffffff", BTN_P="#dce6f4",
        PRIMARY="#225ed1", PRIMARY_H="#1a51ba", PRIMARY_P="#164397",
        ON_PRIMARY="#ffffff", DISABLED="#e8edf5", MUTED="#62728a",
        SL_TRACK="#b2bfd2", SL_ACTIVE="#2765d9",
        SL_THUMB="#ffffff", SL_THUMB_BD="#245fc9",
        PREVIEW_BG="#e4e9f1", SCROLL="#899ab2",
        SUCCESS="#166c49", WARNING="#805515", ERROR="#aa352b",
    ),
    "dark": dict(
        BG="#191919", PANEL="#202020", PANEL_L="#383838",
        SURFACE="#222222", BORDER="#3a3a3a", TEXT="#f2f2f2", TEXT2="#b6b6b6",
        ACCENT="#d3d3d3", ACCENT_H="#ebebeb", SEL="#383838",
        INPUT="#252525", BTN="#2c2c2c", BTN_P="#454545",
        PRIMARY="#dddddd", PRIMARY_H="#eeeeee", PRIMARY_P="#c3c3c3",
        ON_PRIMARY="#191919", DISABLED="#282828", MUTED="#929292",
        SL_TRACK="#707070", SL_ACTIVE="#c7c7c7",
        SL_THUMB="#eaeaea", SL_THUMB_BD="#979797",
        PREVIEW_BG="#171717", SCROLL="#747474",
        SUCCESS="#8ad2a6", WARNING="#f2c176", ERROR="#ff9d90",
    ),
    "night_sky": dict(
        BG="#141b25", PANEL="#1b2532", PANEL_L="#2b384b",
        SURFACE="#202c3b", BORDER="#344357", TEXT="#ecf1f8", TEXT2="#a7b5ca",
        ACCENT="#8ab6ff", ACCENT_H="#afceff", SEL="#253f65",
        INPUT="#151e29", BTN="#243141", BTN_P="#32445c",
        PRIMARY="#8ab6ff", PRIMARY_H="#a3c6ff", PRIMARY_P="#76a5f2",
        ON_PRIMARY="#102340", DISABLED="#232e3d", MUTED="#8493a8",
        SL_TRACK="#596c85", SL_ACTIVE="#8ab6ff",
        SL_THUMB="#c8ddff", SL_THUMB_BD="#5589dc",
        PREVIEW_BG="#101720", SCROLL="#60738e",
        SUCCESS="#74d2a6", WARNING="#f2c176", ERROR="#ff9d90",
    ),
}


def work_area(widget: tk.Widget) -> tuple[int, int, int, int]:
    """Bounds of the monitor containing the widget, excluding the taskbar."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class MonitorInfo(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        monitor_from_window = ctypes.windll.user32.MonitorFromWindow
        monitor_from_window.argtypes = (wintypes.HWND, wintypes.DWORD)
        monitor_from_window.restype = wintypes.HMONITOR
        monitor = monitor_from_window(widget.winfo_id(), 2)  # MONITOR_DEFAULTTONEAREST
        bounds = MonitorInfo(cbSize=ctypes.sizeof(MonitorInfo))
        get_monitor_info = ctypes.windll.user32.GetMonitorInfoW
        get_monitor_info.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MonitorInfo))
        get_monitor_info.restype = wintypes.BOOL
        if monitor and get_monitor_info(monitor, ctypes.byref(bounds)):
            rect = bounds.rcWork
            return rect.left, rect.top, rect.right, rect.bottom

    left, top = widget.winfo_vrootx(), widget.winfo_vrooty()
    return left, top, left + widget.winfo_vrootwidth(), top + widget.winfo_vrootheight()


def _rounded_tile(fill: str, outline: str, width: int) -> Image.Image:
    size, scale = 18, 4
    image = Image.new("RGBA", (size * scale, size * scale))
    if fill or outline:
        ImageDraw.Draw(image).rounded_rectangle(
            (0, 0, size * scale - 1, size * scale - 1),
            radius=6 * scale, fill=fill or "#00000000", outline=outline or None,
            width=width * scale,
        )
    return image.resize((size, size), Image.Resampling.LANCZOS)


def style_buttons(
    root: tk.Tk,
    style: ttk.Style,
    colors: dict[str, str],
    images: dict[tuple[str, str], ImageTk.PhotoImage],
) -> None:
    """Draw button backgrounds while retaining ttk focus and activation."""
    for name, normal, hover, pressed, border, ink, padding in (
        ("TButton", "BTN", "PANEL_L", "BTN_P", "BORDER", "TEXT", (12, 6)),
        ("Accent.TButton", "PRIMARY", "PRIMARY_H", "PRIMARY_P", "", "ON_PRIMARY", (14, 6)),
        ("Ghost.TButton", "", "PANEL_L", "BTN_P", "BORDER", "TEXT", (12, 6)),
        ("Menu.TButton", "", "PANEL_L", "BTN_P", "", "TEXT", (10, 4)),
        ("Icon.TButton", "BTN", "PANEL_L", "BTN_P", "BORDER", "TEXT", (7, 4)),
        ("Badge.TButton", "PANEL_L", "SEL", "BTN_P", "", "TEXT", (7, 2)),
        ("Selected.Badge.TButton", "SEL", "BTN_P", "PANEL_L", "", "ACCENT", (7, 2)),
    ):
        edge = colors[border] if border else ""
        for state, fill, outline, weight in (
            ("normal", normal, edge, 1),
            ("active", hover, edge, 1),
            ("pressed", pressed, edge, 1),
            ("focus", normal, colors["ACCENT"], 2),
            ("focus active", hover, colors["ACCENT"], 2),
            ("focus pressed", pressed, colors["ACCENT"], 2),
            ("disabled", "DISABLED", "", 1),
        ):
            key = name, state
            tile = _rounded_tile(colors[fill] if fill else "", outline, weight)
            if key in images:
                # Clear transparent corners when a theme replaces the tile.
                root.tk.call(str(images[key]), "blank")
                images[key].paste(tile)
            else:
                images[key] = ImageTk.PhotoImage(tile, master=root)

        element = "AutoRaw." + name + ".tile"
        if element not in style.element_names():
            style.element_create(
                element, "image", images[name, "normal"],
                *((state, images[name, state]) for state in (
                    "disabled", "focus pressed", "pressed", "focus active", "focus", "active",
                )),
                border=7, padding=0, sticky="nswe",
            )
        style.layout(name, [(element, {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [
                ("Button.label", {"sticky": "nswe"}),
            ]}),
        ]})])
        style.configure(
            name, padding=padding, foreground=colors[ink], width=0,
            background=colors["BG"] if name == "Menu.TButton" else colors["PANEL"],
            font=("Segoe UI", 9, "bold") if name == "Accent.TButton" else ("Segoe UI", 9),
            anchor="center",
        )
        style.map(name, foreground=[("disabled", colors["MUTED"])])


def line_icon(master: tk.Misc, name: str, color: str, size: int = 16) -> ImageTk.PhotoImage:
    """Small, monochrome toolbar icons drawn on a 16-unit grid."""
    strokes = {
        "folder": [((1.5, 4), (6.5, 4), (8, 5.5), (14.5, 5.5), (14.5, 12.5),
                    (1.5, 12.5), (1.5, 4))],
        "close": [((4, 4), (12, 12)), ((4, 12), (12, 4))],
        "frame": [((2, 6), (2, 2), (6, 2)), ((10, 2), (14, 2), (14, 6)),
                  ((14, 10), (14, 14), (10, 14)), ((6, 14), (2, 14), (2, 10))],
    }
    unit = 4 * size / 16
    image = Image.new("RGBA", (size * 4, size * 4))
    pen = ImageDraw.Draw(image)
    for points in strokes[name]:
        pen.line([(int(x * unit), int(y * unit)) for x, y in points],
                 fill=color, width=round(unit * 1.4), joint="curve")
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=master)
