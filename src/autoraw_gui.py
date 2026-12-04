from __future__ import annotations

import json
import os
import sys
import queue
import subprocess
import threading
from contextlib import contextmanager
from tempfile import NamedTemporaryFile
from concurrent.futures import ThreadPoolExecutor, as_completed

# Windows: locale cp1251 ломает чтение stdout wmic/nvidia-smi/дроплетов в _readerthread
_SUBPROC_TEXT = dict(capture_output=True, text=True, encoding="utf-8", errors="replace")
import time
import math
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable
from tkinter import filedialog, messagebox, ttk

import socket

try:
    import psutil as _psutil  # type: ignore[import-not-found]
except ImportError:
    _psutil = None  # type: ignore[assignment]

try:
    import pynvml as _pynvml  # type: ignore[import-not-found]
    _pynvml.nvmlInit()
    _GPU_HANDLE = _pynvml.nvmlDeviceGetHandleByIndex(0)
    _HAS_GPU = True
except Exception:
    _pynvml = None  # type: ignore[assignment]
    _GPU_HANDLE = None
    _HAS_GPU = False

try:
    import windnd  # type: ignore[import-not-found]
except Exception:
    windnd = None

from PIL import Image, ImageCms, ImageEnhance, ImageOps, ImageTk

from app_paths import ensure_ui_config, resource_path, ui_config_path
from outmax_catalog import (
    DEFAULT_PARSER_URLS,
    OutmaxCatalog,
    ProductCatalog,
    import_local_file,
    label_export_dir,
    load_catalog,
    local_sysbar_text,
    normalize_parser_urls,
    parser_sysbar_text,
    refresh_catalog_async,
    save_catalog,
    sysbar_text as outmax_sysbar_text,
)
from version import APP_NAME, APP_TITLE, version_string
from updater import (
    RELEASES_PAGE,
    UpdateInfo,
    can_install_update,
    fetch_latest_update,
    github_download_token,
    github_token_missing_message,
    run_update,
)
from feedback_service import (
    FEEDBACK_TITLES,
    FeedbackContext,
    FeedbackPayload,
    FeedbackType,
    attachments_from_clipboard,
    collect_system_specs,
    flush_pending_queue,
    load_feedback_contact,
    load_zona_data,
    save_feedback_contact,
    submit_feedback,
)
from autoraw_crop import (
    CANVAS_SIZE,
    LAYOUT_RULES,
    Box,
    compute_auto_crop_box,
    detect_object_on_image,
    frame_id,
    image_files,
    open_preview,
    target_aspect,
)
from ps_window import run_droplet_subprocess, wait_for_output_stable


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".nef", ".dng"}
PREVIEW_SIZE = (700, 525)
RIGHT_PANEL_W = 320
COLORCOR_PANEL_W = 288
THUMB_SIZE = (138, 104)
ZOOM_MIN = 0.2
ZOOM_MAX = 3.0
WORKSPACE_ZOOM_MIN = 0.5
WORKSPACE_ZOOM_MAX = 2.5
WORKSPACE_ZOOM_STEP = 0.1
try:
    _RESAMPLE = Image.Resampling.LANCZOS
except AttributeError:
    _RESAMPLE = Image.LANCZOS

# ── Palettes (Light / Dark) ──────────────────────────────────────
_PALETTES: dict[str, dict[str, str]] = {
    "dark": dict(
        BG="#141414", PANEL="#1e1e1e", PANEL_L="#2a2a2a",
        SURFACE="#232323", BORDER="#363636",
        TEXT="#e0e0e0", TEXT2="#7a7a7a",
        ACCENT="#4d9cf5", ACCENT_H="#70b5ff",
        SEL="#1a3d6b", INPUT="#111111", BTN="#2e2e2e",
        SL_TRACK="#0a0a0a", SL_ACTIVE="#4d9cf5",
        SL_THUMB="#9ca8b4", SL_THUMB_BD="#606878",
        PREVIEW_BG="#080808",
    ),
    "light": dict(
        BG="#f0f0f0", PANEL="#e2e2e2", PANEL_L="#d0d0d0",
        SURFACE="#e8e8e8", BORDER="#c0c0c0",
        TEXT="#1a1a1a", TEXT2="#565656",
        ACCENT="#0078d4", ACCENT_H="#0063b1",
        SEL="#cce4ff", INPUT="#fafafa", BTN="#d4d4d4",
        SL_TRACK="#b8b8b8", SL_ACTIVE="#0078d4",
        SL_THUMB="#484848", SL_THUMB_BD="#808080",
        PREVIEW_BG="#1a1a1a",
    ),
}

# Mutable globals – updated by _apply_palette()
FIG_BG      = "#1c1c1c"
FIG_PANEL   = "#252525"
FIG_PANEL_L = "#303030"
FIG_SURFACE = "#2b2b2b"
FIG_BORDER  = "#3d3d3d"
FIG_TEXT    = "#d4d4d4"
FIG_TEXT2   = "#888888"
FIG_ACCENT  = "#4b9ef0"
FIG_ACCENT_H= "#6cb3ff"
FIG_SEL     = "#1f4275"
FIG_INPUT   = "#1a1a1a"
FIG_BTN     = "#3c3c3c"
FIG_SUCCESS = "#3dba6c"
SL_TRACK    = "#111111"
SL_ACTIVE   = "#4b9ef0"
SL_THUMB    = "#a0a8b0"
SL_THUMB_BD = "#6a7280"
_PREVIEW_BG = "#0b0c0f"
_DARK_MODE  = True


def _detect_system_dark() -> bool:
    """Return True when Windows Apps use dark mode (via registry)."""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        winreg.CloseKey(key)
        return val == 0   # 0 = dark, 1 = light
    except Exception:
        return True


def _apply_palette(mode: str) -> None:
    """Overwrite the mutable FIG_* / SL_* globals with the chosen palette."""
    global FIG_BG, FIG_PANEL, FIG_PANEL_L, FIG_SURFACE, FIG_BORDER
    global FIG_TEXT, FIG_TEXT2, FIG_ACCENT, FIG_ACCENT_H, FIG_SEL
    global FIG_INPUT, FIG_BTN, SL_TRACK, SL_ACTIVE, SL_THUMB, SL_THUMB_BD
    global _PREVIEW_BG, _DARK_MODE
    p = _PALETTES[mode]
    FIG_BG      = p["BG"];      FIG_PANEL   = p["PANEL"]; FIG_PANEL_L = p["PANEL_L"]
    FIG_SURFACE = p["SURFACE"]; FIG_BORDER  = p["BORDER"]
    FIG_TEXT    = p["TEXT"];    FIG_TEXT2   = p["TEXT2"]
    FIG_ACCENT  = p["ACCENT"];  FIG_ACCENT_H= p["ACCENT_H"]
    FIG_SEL     = p["SEL"];     FIG_INPUT   = p["INPUT"]; FIG_BTN = p["BTN"]
    SL_TRACK    = p["SL_TRACK"]; SL_ACTIVE  = p["SL_ACTIVE"]
    SL_THUMB    = p["SL_THUMB"]; SL_THUMB_BD= p["SL_THUMB_BD"]
    _PREVIEW_BG = p["PREVIEW_BG"]
    _DARK_MODE  = (mode == "dark")


class JobControl:
    """Пауза / отмена фоновой задачи и учёт времени без пауз."""

    def __init__(self) -> None:
        self.cancelled = False
        self.paused = False
        self._segment_start = 0.0
        self._active_elapsed = 0.0

    def reset(self) -> None:
        self.cancelled = False
        self.paused = False
        self._segment_start = time.monotonic()
        self._active_elapsed = 0.0

    def pause(self) -> None:
        if not self.paused and not self.cancelled:
            self._active_elapsed += time.monotonic() - self._segment_start
            self.paused = True

    def resume(self) -> None:
        if self.paused and not self.cancelled:
            self.paused = False
            self._segment_start = time.monotonic()

    def cancel(self) -> None:
        self.cancelled = True
        self.paused = False

    def wait_if_paused(self) -> None:
        while self.paused and not self.cancelled:
            time.sleep(0.08)

    def active_elapsed(self) -> float:
        if self.paused:
            return self._active_elapsed
        return self._active_elapsed + (time.monotonic() - self._segment_start)

    def should_stop(self, token: int, current_token: int) -> bool:
        self.wait_if_paused()
        return self.cancelled or token != current_token


def _load_config() -> dict:
    ensure_ui_config()
    try:
        return json.loads(ui_config_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_config(data: dict) -> None:
    ensure_ui_config()
    try:
        ui_config_path().write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except Exception:
        pass


def _load_theme_choice() -> str:
    v = _load_config().get("theme", "system")
    return v if v in ("dark", "light", "system") else "system"


def _save_theme_choice(choice: str) -> None:
    cfg = _load_config()
    cfg["theme"] = choice
    _save_config(cfg)


def _load_export_mode_choice() -> str:
    """Доступные RAW-режимы; устаревшее значение `standard` сводится к `new`."""
    v = str(_load_config().get("export_mode", "new") or "new")
    return v if v in RAW_EXPORT_MODES else EXPORT_MODE_NEW


def _save_export_mode_choice(choice: str) -> None:
    cfg = _load_config()
    cfg["export_mode"] = choice
    _save_config(cfg)


def _load_load_mode_choice() -> str:
    v = _load_config().get("load_mode", "fast")
    return v if v in ("standard", "fast") else "fast"


def _save_load_mode_choice(choice: str) -> None:
    cfg = _load_config()
    cfg["load_mode"] = choice
    _save_config(cfg)


def _load_outmax_label_products() -> bool:
    return bool(_load_config().get("outmax_label_products", False))


def _save_outmax_label_products(enabled: bool) -> None:
    cfg = _load_config()
    cfg["outmax_label_products"] = enabled
    _save_config(cfg)


def _load_parser_urls() -> list[str]:
    urls = _load_config().get("outmax_parser_urls")
    if isinstance(urls, list):
        return normalize_parser_urls(urls)
    return list(DEFAULT_PARSER_URLS)


def _save_parser_urls(urls: list[str]) -> None:
    cfg = _load_config()
    cfg["outmax_parser_urls"] = normalize_parser_urls(urls)
    _save_config(cfg)


def _load_frame_layouts() -> dict[str, dict[str, float]]:
    raw = _load_config().get("frame_layout")
    if not isinstance(raw, dict):
        return {}
    layouts: dict[str, dict[str, float]] = {}
    for frame, values in raw.items():
        if not isinstance(values, dict):
            continue
        try:
            layouts[str(frame)] = {
                "offset_x": float(values.get("offset_x", 0.0)),
                "offset_y": float(values.get("offset_y", 0.0)),
                "zoom": float(values.get("zoom", 1.0)),
                "rotation": float(values.get("rotation", 0.0)),
            }
        except (TypeError, ValueError):
            continue
    return layouts


EXPORT_MODE_NEW = "new"
EXPORT_MODE_SHADOWS_20 = "shadows_20"
EXPORT_MODE_OTHER_COLOR = "other_color"
EXPORT_MODE_DARK = "black_sneakers"

EXPORT_MODE_LABELS = {
    EXPORT_MODE_NEW: "Стандартная обувь",
    EXPORT_MODE_DARK: "Тёмная обувь",
    EXPORT_MODE_SHADOWS_20: "Тени +20",
    EXPORT_MODE_OTHER_COLOR: "Фото без света",
}

RAW_EXPORT_MODES = tuple(EXPORT_MODE_LABELS)

LOAD_MODE_LABELS = {
    "standard": "Старый",
    "fast": "Быстрый",
}


@dataclass(frozen=True)
class LoadProfile:
    preview_max_side: int
    parallel_workers: int
    skip_search_match_if_named: bool
    lazy_crop: bool
    fast_nef_read: bool


LOAD_PROFILES: dict[str, LoadProfile] = {
    "standard": LoadProfile(
        preview_max_side=2600,
        parallel_workers=1,
        skip_search_match_if_named=False,
        lazy_crop=False,
        fast_nef_read=False,
    ),
    "fast": LoadProfile(
        preview_max_side=1200,
        parallel_workers=4,
        skip_search_match_if_named=True,
        lazy_crop=True,
        fast_nef_read=True,
    ),
}


def load_profile_for(mode: str) -> LoadProfile:
    return LOAD_PROFILES.get(mode, LOAD_PROFILES["fast"])


# Apply initial palette so module-level constants are set before class creation
_apply_palette("dark")
REFERENCE_DIR = resource_path("reference", "Sneakers")
SEARCH_REFERENCE_DIR = REFERENCE_DIR / "search"
ETALON_REFERENCE_DIR = REFERENCE_DIR / "original" / "etalon"
WORKING_MAX_SIDE = 2600
STANDARD_PROFILE = "Adobe Стандарт"
STANDARD_EXPOSURE = -7
STANDARD_CONTRAST = 2
STANDARD_SHADOWS = 95
STANDARD_HIGHLIGHTS = 0
STANDARD_BLACKS = 8
STANDARD_SATURATION = 3
STANDARD_TEMPERATURE = 5017
STANDARD_TINT = 0
DROPLETS_DIR = resource_path("droplets")
DROPLETS_BRACING_DIRNAME = "Bracing Light"
DROPLETS_SHADOW20_DIRNAME = "Shadow20"
RAW_DROPLET_NAME = "RAW.exe"
DROPLET_BY_FRAME = {
    "01": "01_drop.exe",
    "02": "02-03-04-08_drop.exe",
    "03": "02-03-04-08_drop.exe",
    "04": "02-03-04-08_drop.exe",
    "08": "02-03-04-08_drop.exe",
    "05": "05-06-07_drop.exe",
    "06": "05-06-07_drop.exe",
    "07": "05-06-07_drop.exe",
}
DROPLET_RUN_ORDER = (
    "01_drop.exe",
    "02-03-04-08_drop.exe",
    "05-06-07_drop.exe",
)
RAW_PNG_TIMEOUT_S = 180.0
RAW_PNG_STABLE_QUIET_S = 2.0


def is_raw_export_mode(mode: str) -> bool:
    """Эти режимы экспорта идут через RAW.exe и полный PNG."""
    return mode in RAW_EXPORT_MODES


def droplets_dir_for_export_mode(mode: str) -> Path:
    """Каталог пост-дроплетов для выбранного режима."""
    if mode == EXPORT_MODE_DARK:
        return DROPLETS_DIR / "Black Sneakers"
    if mode == EXPORT_MODE_OTHER_COLOR:
        return DROPLETS_DIR / DROPLETS_BRACING_DIRNAME
    return DROPLETS_DIR


def raw_droplet_for_export_mode(mode: str) -> Path:
    """Путь к RAW.exe: «Тени +20» имеет свой предварительный дроплет."""
    if mode == EXPORT_MODE_SHADOWS_20:
        return DROPLETS_DIR / DROPLETS_SHADOW20_DIRNAME / RAW_DROPLET_NAME
    return droplets_dir_for_export_mode(mode) / RAW_DROPLET_NAME


@dataclass
class FrameState:
    path: Path
    frame: str
    image: Image.Image
    crop_box: Box
    match_score: float | None = None
    checked: bool = True
    offset_x: float = 0.0
    offset_y: float = 0.0
    zoom: float = 1.0
    rotation: float = 0.0
    profile: str = STANDARD_PROFILE
    exposure: int = STANDARD_EXPOSURE
    contrast: int = STANDARD_CONTRAST
    shadows: int = STANDARD_SHADOWS
    highlights: int = STANDARD_HIGHLIGHTS
    blacks: int = STANDARD_BLACKS
    saturation: int = STANDARD_SATURATION
    temperature: int = STANDARD_TEMPERATURE
    tint: int = STANDARD_TINT
    thumb_cache: Image.Image | None = None
    crop_pending: bool = False


@dataclass
class FolderState:
    path: Path
    checked: bool = True
    frames: list[FrameState] | None = None
    image_count: int | None = None


def frame_sort_key(path: Path) -> tuple[int, str]:
    frame = frame_id(path)
    return (int(frame) if frame.isdigit() else 999, path.name.lower())


def direct_image_files(folder: Path) -> list[Path]:
    files = [path for path in sorted(folder.iterdir(), key=lambda p: p.name.lower()) if path.is_file()]
    images = [path for path in files if path.suffix.lower() in IMAGE_EXTENSIONS]
    if not images:
        images = list(image_files(folder))

    priority = {".nef": 0, ".dng": 1, ".jpg": 2, ".jpeg": 2, ".png": 3, ".tif": 4, ".tiff": 4}
    by_frame: dict[str, Path] = {}
    for path in images:
        frame = frame_id(path)
        current = by_frame.get(frame)
        if current is None or priority.get(path.suffix.lower(), 9) < priority.get(current.suffix.lower(), 9):
            by_frame[frame] = path

    return sorted(by_frame.values(), key=frame_sort_key)


def _image_count_from_names(names: Iterable[str]) -> int:
    priority = {".nef": 0, ".dng": 1, ".jpg": 2, ".jpeg": 2, ".png": 3, ".tif": 4, ".tiff": 4}
    by_frame: dict[str, str] = {}
    for name in names:
        ext = Path(name).suffix.lower()
        if ext not in IMAGE_EXTENSIONS:
            continue
        frame = frame_id(Path(name))
        current = by_frame.get(frame)
        if current is None or priority.get(ext, 9) < priority.get(Path(current).suffix.lower(), 9):
            by_frame[frame] = name
    return min(8, len(by_frame))


def folder_image_count(folder: Path) -> int:
    try:
        names = [entry.name for entry in folder.iterdir() if entry.is_file()]
    except OSError:
        return 0
    count = _image_count_from_names(names)
    if count:
        return count
    return min(8, sum(1 for _ in image_files(folder)))


ALL_FRAME_NUMBERS = tuple(f"{index:02d}" for index in range(1, 9))
# signature_distance above this → match too weak for auto-assign (confidence < 55%)
MATCH_SCORE_THRESHOLD = 0.45


def _frames_unambiguous_from_names(loaded: list[tuple[Path, Image.Image]]) -> bool:
    frames: list[str] = []
    for path, _img in loaded:
        frame = frame_id(path)
        if not (frame.isdigit() and 1 <= int(frame) <= 8):
            return False
        frames.append(frame)
    return len(frames) == len(set(frames))


def missing_frame_numbers(assigned: Iterable[str]) -> list[str]:
    """Frame slots 01..08 with no assigned photo."""
    used = {frame for frame in assigned if frame.isdigit() and 1 <= int(frame) <= 8}
    return [frame for frame in ALL_FRAME_NUMBERS if frame not in used]


def _format_missing_frames(frames: list[str]) -> str:
    if not frames:
        return ""
    return ", ".join(str(int(frame)) for frame in frames)


def assign_frame_numbers(
    loaded: list[tuple[Path, Image.Image]],
    profile: LoadProfile,
) -> list[tuple[Path, Image.Image, str, float | None]]:
    # Incomplete sets must use visual search — filenames are often sequential 01..N.
    if (
        profile.skip_search_match_if_named
        and len(loaded) == len(ALL_FRAME_NUMBERS)
        and _frames_unambiguous_from_names(loaded)
    ):
        result = [(path, img, frame_id(path), None) for path, img in loaded]
        return sorted(result, key=lambda item: (int(item[2]) if item[2].isdigit() else 999, item[0].name.lower()))
    return assign_frames_by_search(loaded)


def _open_preview_for_profile(path: Path, profile: LoadProfile) -> Image.Image:
    return open_preview(path, max_side=profile.preview_max_side, fast_raw=profile.fast_nef_read)


def load_preview_images(
    paths: list[Path],
    profile: LoadProfile,
    *,
    on_progress: Callable[[int, int, Path], None] | None = None,
) -> list[tuple[Path, Image.Image]]:
    loaded: list[tuple[Path, Image.Image]] = []
    total = len(paths)
    if total == 0:
        return loaded

    if profile.parallel_workers <= 1:
        for index, path in enumerate(paths, start=1):
            if on_progress:
                on_progress(index, total, path)
            try:
                loaded.append((path, _open_preview_for_profile(path, profile)))
            except Exception:
                pass
        return loaded

    order: dict[Path, int] = {path: index for index, path in enumerate(paths)}
    results: dict[int, tuple[Path, Image.Image]] = {}
    done = 0
    with ThreadPoolExecutor(max_workers=profile.parallel_workers) as pool:
        futures = {pool.submit(_open_preview_for_profile, path, profile): path for path in paths}
        for future in as_completed(futures):
            path = futures[future]
            done += 1
            if on_progress:
                on_progress(done, total, path)
            try:
                results[order[path]] = (path, future.result())
            except Exception:
                pass
    return [results[index] for index in sorted(results)]


def ensure_frame_crop(state: FrameState, aspect: float) -> None:
    if not state.crop_pending:
        return
    state.crop_box = crop_box_for_assigned_frame(state.path, state.image, aspect, state.frame)
    state.crop_pending = False
    state.thumb_cache = None


def upgrade_frame_for_export(state: FrameState, aspect: float) -> None:
    if max(state.image.size) < WORKING_MAX_SIDE:
        state.image = open_preview(state.path, max_side=WORKING_MAX_SIDE, fast_raw=False)
    state.crop_box = crop_box_for_assigned_frame(state.path, state.image, aspect, state.frame)
    state.crop_pending = False
    state.thumb_cache = None


def build_frame_states(
    loaded: list[tuple[Path, Image.Image]],
    aspect: float,
    profile: LoadProfile,
) -> list[FrameState]:
    assignments = assign_frame_numbers(loaded, profile)
    frames: list[FrameState] = []
    for path, img, frame, score in assignments:
        if profile.lazy_crop:
            state = FrameState(
                path=path,
                frame=frame,
                image=img,
                crop_box=Box(0, 0, img.width, img.height),
                match_score=score,
                crop_pending=True,
            )
        else:
            state = FrameState(
                path=path,
                frame=frame,
                image=img,
                crop_box=crop_box_for_assigned_frame(path, img, aspect, frame),
                match_score=score,
            )
        apply_saved_frame_layout(state)
        frames.append(state)
    return frames


MATCH_SIZE = (96, 72)
_SEARCH_SIGNATURES: dict[str, tuple[list[float], list[float], tuple[float, float, float, float]]] | None = None


def _frame_label_from_path(path: Path) -> str | None:
    frame = frame_id(path)
    return frame if frame.isdigit() and 1 <= int(frame) <= 99 else None


def _fit_gray_vector(img: Image.Image) -> list[float]:
    gray = ImageOps.autocontrast(img.convert("L"))
    gray = ImageOps.fit(gray, MATCH_SIZE, Image.Resampling.LANCZOS)
    return [px / 255.0 for px in gray.tobytes()]


def _image_signature(img: Image.Image) -> tuple[list[float], list[float], tuple[float, float, float, float]]:
    oriented = ImageOps.exif_transpose(img).convert("RGB")
    full_vec = _fit_gray_vector(oriented)
    box, _ = detect_object_on_image(oriented, None)

    if box is None:
        obj = oriented
        geom = (1.0, 1.0, 0.5, 0.5)
    else:
        pad_x = int(box.width * 0.08)
        pad_y = int(box.height * 0.08)
        crop_box = Box(
            box.left - pad_x,
            box.top - pad_y,
            box.right + pad_x,
            box.bottom + pad_y,
        ).clamp(oriented.width, oriented.height)
        obj = oriented.crop((crop_box.left, crop_box.top, crop_box.right, crop_box.bottom))
        geom = (
            box.width / max(1, oriented.width),
            box.height / max(1, oriented.height),
            (box.left + box.right) / (2 * max(1, oriented.width)),
            (box.top + box.bottom) / (2 * max(1, oriented.height)),
        )

    return full_vec, _fit_gray_vector(obj), geom


def _vector_distance(a: list[float], b: list[float]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / max(1, min(len(a), len(b)))


def _signature_distance(
    a: tuple[list[float], list[float], tuple[float, float, float, float]],
    b: tuple[list[float], list[float], tuple[float, float, float, float]],
) -> float:
    full_a, obj_a, geom_a = a
    full_b, obj_b, geom_b = b
    geom = sum(abs(x - y) for x, y in zip(geom_a, geom_b)) / 4.0
    return _vector_distance(full_a, full_b) * 0.35 + _vector_distance(obj_a, obj_b) * 0.55 + geom * 0.10


def _load_search_signatures() -> dict[str, tuple[list[float], list[float], tuple[float, float, float, float]]]:
    global _SEARCH_SIGNATURES
    if _SEARCH_SIGNATURES is not None:
        return _SEARCH_SIGNATURES

    signatures: dict[str, tuple[list[float], list[float], tuple[float, float, float, float]]] = {}
    if SEARCH_REFERENCE_DIR.is_dir():
        for path in sorted(SEARCH_REFERENCE_DIR.iterdir(), key=frame_sort_key):
            if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            frame = _frame_label_from_path(path)
            if not frame:
                continue
            try:
                with Image.open(path) as img:
                    signatures[frame] = _image_signature(img)
            except Exception:
                continue

    _SEARCH_SIGNATURES = signatures
    return signatures


def _best_match_for_index(
    pairs: list[tuple[float, int, str]],
    index: int,
) -> tuple[str, float] | None:
    best: tuple[str, float] | None = None
    for score, pair_index, frame in pairs:
        if pair_index != index:
            continue
        if best is None or score < best[1]:
            best = (frame, score)
    return best


def assign_frames_by_search(
    loaded: list[tuple[Path, Image.Image]],
) -> list[tuple[Path, Image.Image, str, float | None]]:
    """Assign source images to frame numbers using reference/Sneakers/search."""
    refs = _load_search_signatures()
    if not refs:
        return [(path, img, frame_id(path), None) for path, img in loaded]

    source_sigs: list[tuple[int, tuple[list[float], list[float], tuple[float, float, float, float]]]] = []
    for index, (_path, img) in enumerate(loaded):
        try:
            source_sigs.append((index, _image_signature(img)))
        except Exception:
            continue

    pairs: list[tuple[float, int, str]] = []
    for index, sig in source_sigs:
        for frame, ref_sig in refs.items():
            pairs.append((_signature_distance(sig, ref_sig), index, frame))
    pairs.sort(key=lambda item: item[0])

    assigned_by_index: dict[int, tuple[str, float]] = {}
    used_frames: set[str] = set()
    for score, index, frame in pairs:
        if score > MATCH_SCORE_THRESHOLD:
            continue
        if index in assigned_by_index or frame in used_frames:
            continue
        assigned_by_index[index] = (frame, score)
        used_frames.add(frame)
        if len(assigned_by_index) == min(len(loaded), len(refs)):
            break

    result: list[tuple[Path, Image.Image, str, float | None]] = []
    for index, (path, img) in enumerate(loaded):
        if index in assigned_by_index:
            frame, score = assigned_by_index[index]
        else:
            name_frame = frame_id(path)
            if (
                name_frame.isdigit()
                and 1 <= int(name_frame) <= 8
                and name_frame not in used_frames
            ):
                frame, score = name_frame, None
                used_frames.add(frame)
            else:
                best = _best_match_for_index(pairs, index)
                if best is not None and best[0] not in used_frames:
                    frame, score = best
                    used_frames.add(frame)
                else:
                    frame, score = frame_id(path), best[1] if best else None
        result.append((path, img, frame, score))

    return sorted(result, key=lambda item: (int(item[2]) if item[2].isdigit() else 999, item[0].name.lower()))


def crop_box_for_assigned_frame(path: Path, img: Image.Image, aspect: float, frame: str) -> Box:
    fake_path = Path(f"{frame}{path.suffix}")
    return compute_auto_crop_box(fake_path, img, aspect)


def frame_badge_text(state: FrameState) -> str:
    score_text = ""
    if state.match_score is not None:
        confidence = max(0, min(99, int(round((1.0 - state.match_score) * 100))))
        score_text = f" · {confidence}%"
    return f"  {state.frame}{score_text}"


def reapply_frame_assignment(
    state: FrameState,
    aspect: float,
    frame: str,
    *,
    match_score: float | None = None,
) -> None:
    state.frame = frame
    state.match_score = match_score
    state.crop_box = crop_box_for_assigned_frame(state.path, state.image, aspect, frame)
    state.crop_pending = False
    apply_saved_frame_layout(state)
    state.thumb_cache = None


def assign_frame_to_index(
    frames: list[FrameState],
    index: int,
    new_frame: str,
    aspect: float,
) -> int | None:
    """Assign frame number to one photo; swap numbers if the slot is taken."""
    if not (0 <= index < len(frames)):
        return None
    if not (new_frame.isdigit() and 1 <= int(new_frame) <= 8):
        return None
    new_frame = f"{int(new_frame):02d}"

    current = frames[index]
    if current.frame == new_frame:
        return None

    other_index: int | None = None
    for i, state in enumerate(frames):
        if i != index and state.frame == new_frame:
            other_index = i
            break

    old_frame = current.frame
    reapply_frame_assignment(current, aspect, new_frame, match_score=None)
    if other_index is not None:
        reapply_frame_assignment(frames[other_index], aspect, old_frame, match_score=None)
    return other_index


def apply_saved_frame_layout(state: FrameState) -> None:
    layout = _load_frame_layouts().get(state.frame)
    if not layout:
        return
    state.offset_x = layout["offset_x"]
    state.offset_y = layout["offset_y"]
    state.zoom = layout["zoom"]
    state.rotation = layout["rotation"]


def persist_frame_layout(state: FrameState) -> None:
    cfg = _load_config()
    layouts = cfg.setdefault("frame_layout", {})
    if not isinstance(layouts, dict):
        layouts = {}
        cfg["frame_layout"] = layouts
    layouts[state.frame] = {
        "offset_x": state.offset_x,
        "offset_y": state.offset_y,
        "zoom": state.zoom,
        "rotation": state.rotation,
    }
    _save_config(cfg)


def frame_state_from_assignment(
    path: Path,
    img: Image.Image,
    aspect: float,
    frame: str,
    score: float | None,
) -> FrameState:
    state = FrameState(
        path=path,
        frame=frame,
        image=img,
        crop_box=crop_box_for_assigned_frame(path, img, aspect, frame),
        match_score=score,
    )
    apply_saved_frame_layout(state)
    return state


def export_name_for_frame(frame: FrameState) -> str:
    if frame.frame.isdigit():
        return f"{int(frame.frame)}.jpg"
    return f"{frame.path.stem}.jpg"


EXPORT_STATE_FILE = ".autoraw-export-state.json"


def _export_state_path(output_dir: Path) -> Path:
    return output_dir / EXPORT_STATE_FILE


def _load_export_state(output_dir: Path) -> dict[str, object]:
    path = _export_state_path(output_dir)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return raw if isinstance(raw, dict) else {}


def _load_export_state_for_mode(output_dir: Path, export_mode: str) -> dict[str, object]:
    """Возобновлять можно только checkpoint того же режима экспорта."""
    state = _load_export_state(output_dir)
    if not state:
        return {}
    # Checkpoint-файлы до добавления поля относятся к текущему режиму «Стандартный».
    saved_mode = str(state.get("export_mode", EXPORT_MODE_NEW))
    return state if saved_mode == export_mode else {}


@contextmanager
def _atomic_export_file(target: Path):
    temp = NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False)
    path = Path(temp.name)
    try:
        with temp:
            yield temp
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)


def _save_export_state(output_dir: Path, state: dict[str, object]) -> None:
    data = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True)
    with _atomic_export_file(_export_state_path(output_dir)) as temp:
        temp.write(data.encode("utf-8"))


def _state_raw_outputs(state: dict[str, object]) -> dict[str, str]:
    raw = state.get("raw_outputs")
    if not isinstance(raw, dict):
        raw = {}
        state["raw_outputs"] = raw
    normalized = {str(key): str(value) for key, value in raw.items()}
    raw.clear()
    raw.update(normalized)
    return raw


def _state_files(state: dict[str, object], key: str) -> set[str]:
    value = state.get(key)
    if not isinstance(value, list):
        value = []
        state[key] = value
    return {str(item) for item in value}


def _state_set_files(state: dict[str, object], key: str, files: set[str]) -> None:
    state[key] = sorted(files, key=str.lower)


def _nef_state_key(path: Path) -> str:
    return str(path.resolve()).lower()


def _has_export_checkpoint(folder: Path, export_mode: str | None = None) -> bool:
    output_dir = folder / folder.name
    state = (
        _load_export_state_for_mode(output_dir, export_mode)
        if export_mode is not None
        else _load_export_state(output_dir)
    )
    if not state:
        return False
    raw_outputs = _state_raw_outputs(state)
    if any(Path(path).is_file() for path in raw_outputs.values()):
        return True
    exported_outputs = _state_files(state, "exported_outputs")
    if any((output_dir / name).is_file() for name in exported_outputs):
        return True
    droplet_outputs = _state_files(state, "droplet_outputs")
    return any((output_dir / name).is_file() for name in droplet_outputs)


def _format_stage_timings(stage_timings: dict[str, float]) -> list[str]:
    order = (
        ("raw", "RAW"),
        ("crop", "Кадрирование"),
        ("droplet", "Дроплеты"),
    )
    lines: list[str] = []
    for key, label in order:
        value = float(stage_timings.get(key, 0.0) or 0.0)
        if value > 0:
            lines.append(f"{label}: {value:.1f} сек")
    return lines


def _format_stage_timings_short(stage_timings: dict[str, float]) -> str:
    parts: list[str] = []
    raw = float(stage_timings.get("raw", 0.0) or 0.0)
    crop = float(stage_timings.get("crop", 0.0) or 0.0)
    droplet = float(stage_timings.get("droplet", 0.0) or 0.0)
    if raw > 0:
        parts.append(f"R {raw:.1f}")
    if crop > 0:
        parts.append(f"C {crop:.1f}")
    if droplet > 0:
        parts.append(f"D {droplet:.1f}")
    return " · ".join(parts)


def nef_source_path(frame: FrameState) -> Path | None:
    path = frame.path
    if path.suffix.lower() in {".nef", ".dng"}:
        return path
    for ext in (".nef", ".NEF", ".dng", ".DNG"):
        candidate = path.with_suffix(ext)
        if candidate.is_file():
            return candidate
    return None


def _snapshot_pngs(folder: Path) -> dict[Path, tuple[int, int]]:
    snapshot: dict[Path, tuple[int, int]] = {}
    for path in folder.glob("*.png"):
        if not path.is_file():
            continue
        stat = path.stat()
        snapshot[path] = (stat.st_mtime_ns, stat.st_size)
    return snapshot


def _find_droplet_png(
    before: dict[Path, tuple[int, int]],
    folder: Path,
    *,
    timeout_s: float = 60.0,
) -> Path | None:
    """PNG после RAW.exe: новый или перезаписанный (имя может отличаться от NEF)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        candidates: list[Path] = []
        for path in folder.glob("*.png"):
            if not path.is_file():
                continue
            stat = path.stat()
            key = (stat.st_mtime_ns, stat.st_size)
            prev = before.get(path)
            if prev is None or prev != key:
                if stat.st_size > 0:
                    candidates.append(path)
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            return max(candidates, key=lambda p: p.stat().st_mtime_ns)
        time.sleep(0.15)
    return None


def scale_crop_box(box: Box, from_size: tuple[int, int], to_size: tuple[int, int]) -> Box:
    if from_size[0] <= 0 or from_size[1] <= 0:
        return box
    sx = to_size[0] / from_size[0]
    sy = to_size[1] / from_size[1]
    return Box(
        int(math.floor(box.left * sx)),
        int(math.floor(box.top * sy)),
        int(math.ceil(box.right * sx)),
        int(math.ceil(box.bottom * sy)),
    )


def _load_export_source_image(path: Path) -> Image.Image:
    with Image.open(path) as img:
        img.load()
        return ImageOps.exif_transpose(img).convert("RGB")


@dataclass(frozen=True)
class _RenderPlan:
    source_box: Box
    source_size: tuple[int, int]
    sample_size: tuple[int, int]
    output_size: tuple[int, int]
    sample_left: float
    sample_top: float
    scale_src: float


def min_zoom_for_crop(
    box: Box,
    image_size: tuple[int, int],
    output_size: tuple[int, int] = CANVAS_SIZE,
) -> float:
    """Most zoomed-out slider value before the viewport exceeds the source image."""
    width, height = image_size
    if width <= 0 or height <= 0 or box.width <= 0 or box.height <= 0:
        return ZOOM_MIN

    target_ar = output_size[0] / output_size[1]
    limits = (
        box.width / width,
        box.height / height,
        box.width / max(1.0, height * target_ar),
        box.height * target_ar / max(1.0, width),
    )
    return max(ZOOM_MIN, max(limits))


def _compute_render_plan(
    state: FrameState,
    source_size: tuple[int, int],
    box: Box,
    output_size: tuple[int, int],
) -> _RenderPlan | None:
    width, height = source_size
    box = box.clamp(width, height)
    if box.width <= 0 or box.height <= 0:
        return None

    zoom = max(ZOOM_MIN, float(state.zoom or 1.0))
    rotation = float(state.rotation or 0.0)
    if abs(rotation) < 0.05:
        rotation = 0.0

    theta = abs(math.radians(rotation))
    sin_t = abs(math.sin(theta))
    cos_t = abs(math.cos(theta))

    if rotation:
        zoom = max(1.0, zoom)

    viewport_w = max(1.0, box.width / zoom)
    viewport_h = max(1.0, box.height / zoom)

    target_ar = output_size[0] / output_size[1]
    if viewport_w / viewport_h > target_ar:
        viewport_h = viewport_w / target_ar
    else:
        viewport_w = viewport_h * target_ar

    base_cx = (box.left + box.right) / 2.0
    base_cy = (box.top + box.bottom) / 2.0
    canvas_w, canvas_h = float(CANVAS_SIZE[0]), float(CANVAS_SIZE[1])
    dx_screen = state.offset_x * viewport_w / canvas_w
    dy_screen = state.offset_y * viewport_h / canvas_h
    cx = base_cx - dx_screen
    cy = base_cy - dy_screen

    rot_bbox_w = cos_t * viewport_w + sin_t * viewport_h
    rot_bbox_h = sin_t * viewport_w + cos_t * viewport_h
    min_cx = rot_bbox_w / 2.0
    max_cx = float(width) - rot_bbox_w / 2.0
    min_cy = rot_bbox_h / 2.0
    max_cy = float(height) - rot_bbox_h / 2.0
    if min_cx > max_cx:
        cx = float(width) / 2.0
    else:
        cx = max(min_cx, min(max_cx, cx))
    if min_cy > max_cy:
        cy = float(height) / 2.0
    else:
        cy = max(min_cy, min(max_cy, cy))

    if rotation:
        rot_factor_x = (cos_t * float(output_size[0]) + sin_t * float(output_size[1])) / max(1.0, float(output_size[0]))
        rot_factor_y = (sin_t * float(output_size[0]) + cos_t * float(output_size[1])) / max(1.0, float(output_size[1]))
        sample_size = (
            max(output_size[0], int(math.ceil(output_size[0] * rot_factor_x))),
            max(output_size[1], int(math.ceil(output_size[1] * rot_factor_y))),
        )
    else:
        sample_size = output_size

    scale_src = viewport_w / output_size[0]
    sample_left = cx - (sample_size[0] * scale_src) / 2.0
    sample_top = cy - (sample_size[1] * scale_src) / 2.0
    sample_right = cx + (sample_size[0] * scale_src) / 2.0
    sample_bottom = cy + (sample_size[1] * scale_src) / 2.0
    source_box = Box(
        int(math.floor(sample_left)),
        int(math.floor(sample_top)),
        int(math.ceil(sample_right)),
        int(math.ceil(sample_bottom)),
    ).clamp(width, height)
    return _RenderPlan(
        source_box=source_box,
        source_size=(width, height),
        sample_size=sample_size,
        output_size=output_size,
        sample_left=sample_left,
        sample_top=sample_top,
        scale_src=viewport_w / output_size[0],
    )


def _render_frame_from_path(
    state: FrameState,
    source_path: Path,
    crop_box: Box,
    size: tuple[int, int] = CANVAS_SIZE,
) -> Image.Image:
    with Image.open(source_path) as opened:
        opened = ImageOps.exif_transpose(opened)
        plan = _compute_render_plan(state, opened.size, crop_box, size)
        if plan is None:
            return Image.new("RGB", size, "white")

        # Decode only the local region needed for the current viewport instead
        # of keeping a full-resolution export image in memory for every frame.
        region = opened.crop(
            (
                plan.source_box.left,
                plan.source_box.top,
                plan.source_box.right,
                plan.source_box.bottom,
            )
        ).convert("RGB")
        shifted_crop = Box(
            crop_box.left - plan.source_box.left,
            crop_box.top - plan.source_box.top,
            crop_box.right - plan.source_box.left,
            crop_box.bottom - plan.source_box.top,
        )
        shifted_plan = _RenderPlan(
            source_box=Box(
                0,
                0,
                plan.source_box.width,
                plan.source_box.height,
            ),
            source_size=region.size,
            sample_size=plan.sample_size,
            output_size=plan.output_size,
            sample_left=plan.sample_left - plan.source_box.left,
            sample_top=plan.sample_top - plan.source_box.top,
            scale_src=plan.scale_src,
        )
        return _render_frame_with_plan(state, region, shifted_crop, shifted_plan, size)


def _save_export_jpeg(output: Image.Image, output_path: Path) -> None:
    save_kwargs = dict(
        format="JPEG",
        quality=98,
        subsampling=0,
        optimize=False,
        progressive=True,
    )
    icc = _srgb_icc_profile()
    if icc:
        save_kwargs["icc_profile"] = icc
    with _atomic_export_file(output_path) as temp:
        output.save(temp, **save_kwargs)


def position_frame_number(index: int) -> str:
    return f"{index + 1:02d}"


def apply_frame_numbers_by_order(frames: list[FrameState], aspect: float) -> None:
    """Renumber frames 01..N by list order and refresh crop rules for each slot."""
    apply_frame_numbers_at_indices(frames, aspect, range(len(frames)))


def apply_frame_numbers_at_indices(
    frames: list[FrameState],
    aspect: float,
    indices: range | list[int] | tuple[int, ...],
) -> None:
    """Renumber only the listed slots and refresh their crop rules."""
    for index in indices:
        if not (0 <= index < len(frames)):
            continue
        state = frames[index]
        frame_num = position_frame_number(index)
        state.frame = frame_num
        state.crop_box = crop_box_for_assigned_frame(state.path, state.image, aspect, frame_num)
        state.crop_pending = False
        apply_saved_frame_layout(state)
        state.thumb_cache = None
        state.match_score = None


def has_direct_sources(folder: Path) -> bool:
    try:
        return any(path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS for path in folder.iterdir())
    except OSError:
        return False


def is_export_folder(path: Path) -> bool:
    return path.parent.name == path.name


def discover_source_folders(root: Path) -> list[Path]:
    root = root.resolve()
    folders: list[Path] = []
    seen: set[Path] = set()

    def try_add(folder: Path, names: list[str] | None = None) -> None:
        key = folder.resolve()
        if key in seen or is_export_folder(folder):
            return
        if names is not None:
            has_images = _image_count_from_names(names) > 0
        else:
            has_images = has_direct_sources(folder)
        if not has_images:
            return
        seen.add(key)
        folders.append(folder)

    try:
        root_names = [entry.name for entry in root.iterdir() if entry.is_file()]
    except OSError:
        root_names = []
    try_add(root, root_names)

    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        dirnames.sort(key=lambda name: name.lower())
        current = Path(dirpath)
        if current == root:
            continue
        try_add(current, filenames)

    return sorted(folders, key=lambda p: str(p).lower())


def fit_image(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    fitted = img.copy()
    fitted.thumbnail(size, Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", size, "white")
    left = (size[0] - fitted.width) // 2
    top = (size[1] - fitted.height) // 2
    canvas.paste(fitted, (left, top))
    return canvas


_SRGB_ICC_CACHE: bytes | None = None


def _srgb_icc_profile() -> bytes:
    """Байты sRGB ICC-профиля для встраивания в экспорт.

    Без профиля цветоуправляемые просмотрщики (Windows Photos, браузеры) и
    мониторы с широким охватом показывают JPEG контрастнее/насыщеннее, чем
    неуправляемое превью в приложении. Явный sRGB убирает это расхождение.
    """
    global _SRGB_ICC_CACHE
    if _SRGB_ICC_CACHE is None:
        try:
            _SRGB_ICC_CACHE = ImageCms.ImageCmsProfile(
                ImageCms.createProfile("sRGB")
            ).tobytes()
        except Exception:
            _SRGB_ICC_CACHE = b""
    return _SRGB_ICC_CACHE


def _render_frame_with_plan(
    state: FrameState,
    source: Image.Image,
    crop_box: Box,
    plan: _RenderPlan,
    size: tuple[int, int],
) -> Image.Image:
    rotation = float(state.rotation or 0.0)
    if abs(rotation) < 0.05:
        rotation = 0.0
    frame = source.transform(
        plan.sample_size,
        Image.Transform.AFFINE,
        (plan.scale_src, 0.0, plan.sample_left, 0.0, plan.scale_src, plan.sample_top),
        resample=Image.Resampling.BICUBIC,
    )

    if rotation:
        frame = frame.rotate(rotation, resample=Image.Resampling.BICUBIC, expand=False)
        crop_left = max(0, (plan.sample_size[0] - size[0]) // 2)
        crop_top = max(0, (plan.sample_size[1] - size[1]) // 2)
        frame = frame.crop((crop_left, crop_top, crop_left + size[0], crop_top + size[1]))

    return frame


def render_frame(
    state: FrameState,
    size: tuple[int, int] = CANVAS_SIZE,
    *,
    source_image: Image.Image | None = None,
    crop_box: Box | None = None,
) -> Image.Image:
    # Render from the full source image, not from pre-cropped preview pixels.
    # This keeps repositioning smooth and prevents white side stripes from
    # appearing too early when the user adjusts the frame.
    source = source_image if source_image is not None else state.image
    box = crop_box if crop_box is not None else state.crop_box
    plan = _compute_render_plan(state, source.size, box, size)
    if plan is None:
        return Image.new("RGB", size, "white")
    return _render_frame_with_plan(state, source, box, plan, size)


def _channel_mult(img: Image.Image, r_mult: float, g_mult: float, b_mult: float) -> Image.Image:
    r, g, b = img.split()

    def apply_mult(ch: Image.Image, mult: float) -> Image.Image:
        lut = [max(0, min(255, int(i * mult))) for i in range(256)]
        return ch.point(lut)

    return Image.merge("RGB", (apply_mult(r, r_mult), apply_mult(g, g_mult), apply_mult(b, b_mult)))


def _clamp_int(value: int, min_value: int, max_value: int) -> int:
    return max(min_value, min(max_value, int(value)))


def _tone_mask(luma: Image.Image, *, start: int, end: int) -> Image.Image:
    span = max(1, end - start)
    return luma.point(lambda v, s=start, e=end, sp=span: max(0, min(255, int((v - s) * 255 / sp))))


def apply_standard_look(
    img: Image.Image,
    *,
    exposure: int = STANDARD_EXPOSURE,
    contrast: int = STANDARD_CONTRAST,
    shadows: int = STANDARD_SHADOWS,
    highlights: int = STANDARD_HIGHLIGHTS,
    blacks: int = STANDARD_BLACKS,
    saturation: int = STANDARD_SATURATION,
    temperature: int = STANDARD_TEMPERATURE,
    tint: int = STANDARD_TINT,
) -> Image.Image:
    exposure = _clamp_int(exposure, -30, 30)
    contrast = _clamp_int(contrast, -100, 100)
    shadows = _clamp_int(shadows, -100, 100)
    highlights = _clamp_int(highlights, -100, 100)
    blacks = _clamp_int(blacks, -100, 100)
    saturation = _clamp_int(saturation, -100, 100)
    temperature = _clamp_int(temperature, 2000, 10000)
    tint = _clamp_int(tint, -100, 100)

    result = img
    if exposure:
        result = ImageEnhance.Brightness(result).enhance(1.0 + exposure / 100.0)

    if contrast:
        result = ImageEnhance.Contrast(result).enhance(1.0 + contrast / 100.0)

    luma = result.convert("L")

    if shadows:
        lifted = ImageEnhance.Brightness(result).enhance(1.0 + shadows / 100.0)
        shadow_mask = ImageOps.invert(luma).point(lambda v: max(0, min(255, int(v * 0.42))))
        result = Image.composite(lifted, result, shadow_mask)
        luma = result.convert("L")

    if highlights:
        hi_adj = ImageEnhance.Brightness(result).enhance(1.0 + highlights / 150.0)
        hi_mask = _tone_mask(luma, start=155, end=240)
        result = Image.composite(hi_adj, result, hi_mask)
        luma = result.convert("L")

    if blacks:
        blk_adj = ImageEnhance.Brightness(result).enhance(1.0 + blacks / 120.0)
        blk_mask = luma.point(lambda v: max(0, min(255, int((72 - v) * 255 / 72))))
        result = Image.composite(blk_adj, result, blk_mask)

    temp_delta = (temperature - 6500) / 2500.0
    r_mult = 1.0 + 0.015 * temp_delta
    b_mult = 1.0 - 0.015 * temp_delta
    g_mult = 1.0

    tint_delta = tint / 100.0
    r_mult *= 1.0 + 0.006 * tint_delta
    b_mult *= 1.0 + 0.006 * tint_delta
    g_mult *= 1.0 - 0.010 * tint_delta

    r_mult = max(0.85, min(1.15, r_mult))
    g_mult = max(0.85, min(1.15, g_mult))
    b_mult = max(0.85, min(1.15, b_mult))

    result = _channel_mult(result, r_mult=r_mult, g_mult=g_mult, b_mult=b_mult)

    if saturation:
        result = ImageEnhance.Color(result).enhance(1.0 + saturation / 100.0)

    return result


def apply_frame_colorcor(img: Image.Image, state: FrameState) -> Image.Image:
    return apply_standard_look(
        img,
        exposure=state.exposure,
        contrast=state.contrast,
        shadows=state.shadows,
        highlights=state.highlights,
        blacks=state.blacks,
        saturation=state.saturation,
        temperature=state.temperature,
        tint=state.tint,
    )


class AutoRawGui(tk.Tk):
    def __init__(self, initial_folder: Path | None = None) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1440x900")
        self.minsize(1260, 780)

        self.root_folder: Path | None = None
        self.folder_states: dict[Path, FolderState] = {}
        self.selected_folder: Path | None = None
        self.selected_index = 0
        self.preview_photo: ImageTk.PhotoImage | None = None
        self.preview_workspace_scale = 1.0
        self.thumb_photos: list[ImageTk.PhotoImage] = []
        # (px, py, base_offset_x, base_offset_y, base_rotation)
        self.drag_start: tuple[int, int, float, float, float] | None = None
        self._space_held = False
        self._preview_panning = False
        self._updating_controls = False
        self.worker_events: queue.Queue[tuple] = queue.Queue()
        self.load_token = 0
        self.loading_frames = False
        self.pending_folder: Path | None = None
        self._folder_row_widgets: dict[Path, dict] = {}
        self.drop_window: tk.Toplevel | None = None
        self._drop_queue: queue.Queue[list] = queue.Queue()
        self._drop_close_win: tk.Toplevel | None = None
        self._last_drop_key: tuple[str, ...] = ()
        self._last_drop_time = 0.0
        self._menu_popups: list[tk.Toplevel] = []
        self.thumb_btns: list[tk.Label] = []
        self.thumb_cards: list[tk.Frame] = []
        self.thumb_badges: list[tk.Label] = []
        self._thumb_drag: dict[str, int | bool] | None = None
        self._thumb_drop_index: int | None = None
        self._thumb_reorder_busy = False
        self._thumb_reorder_token = 0
        self._thumb_swap_from: int | None = None
        self._colorcor_win: tk.Toplevel | None = None
        self._export_job = JobControl()
        self._export_running = False
        self._export_token = 0
        self._update_skipped_session: set[str] = set()
        self._pending_update: UpdateInfo | None = None
        self._update_badge_timer: str | None = None
        self._update_badge_on = False
        self._banner_toast: tk.Toplevel | None = None
        self._banner_toast_timer: str | None = None
        self._banner_toast_photo: ImageTk.PhotoImage | None = None
        self._update_check_win: tk.Toplevel | None = None
        self._outmax_catalog: ProductCatalog | None = load_catalog()

        # Theme – must be set before _build_ui() applies palette
        self._theme_choice: str = _load_theme_choice()
        self._export_mode_choice: str = _load_export_mode_choice()
        self._load_mode_choice: str = _load_load_mode_choice()
        self.use_droplet_var = tk.BooleanVar(value=True)
        self.use_autoaction_var = tk.BooleanVar(value=False)
        dark = self._resolve_dark(self._theme_choice)
        _apply_palette("dark" if dark else "light")
        self._init_colorcor_vars()

        self._etalon_path: str | None = _load_config().get("etalon")
        self._menubar_frame: tk.Frame | None = None
        self._toolbar_bar: tk.Frame | None = None

        self._folder_scroll_pixels = 0.0
        self._folder_scroll_timer = None
        self.bind("<MouseWheel>", self._on_folder_list_wheel, add="+")
        self._build_ui()
        ensure_ui_config()
        self._set_window_icon()
        self.bind("<Map>", lambda _e: self._schedule_dark_titlebar(), add="+")
        self.after_idle(self._schedule_dark_titlebar)
        self.after(50, self._enable_drop_target)
        self.after(50, self._poll_drop_queue)
        self.after(100, self.process_worker_events)
        self.after(500, self._start_sysmon)
        self.after(800, self._start_outmax_refresh)
        self.after(2000, self._startup_update_check)
        self.after(4000, self._flush_feedback_queue)

        if initial_folder:
            self.add_folders([initial_folder])

    def _resolve_dark(self, choice: str) -> bool:
        """Return True (dark mode) for the given theme choice string."""
        if choice == "dark":
            return True
        if choice == "light":
            return False
        return _detect_system_dark()

    def _change_theme(self, choice: str) -> None:
        """Switch theme, persist to config, and rebuild the entire UI."""
        # Save current edits into FrameState before destroying widgets
        if hasattr(self, "offset_x"):
            self._save_controls_to_current()

        self._theme_choice = choice
        _save_theme_choice(choice)
        _apply_palette("dark" if self._resolve_dark(choice) else "light")

        # Snapshot mutable state (folder images are preserved inside FolderState)
        saved_root     = self.root_folder
        saved_states   = self.folder_states
        saved_folder   = self.selected_folder
        saved_idx      = self.selected_index
        saved_loading  = self.loading_frames
        saved_token    = self.load_token
        colorcor_win   = getattr(self, "_colorcor_win", None)
        if colorcor_win is not None and colorcor_win.winfo_exists():
            colorcor_win.destroy()
        self._colorcor_win = None

        # Destroy all widgets and rebuild with updated FIG_* globals
        self._menubar_frame = None
        for w in self.winfo_children():
            w.destroy()

        self._build_ui()
        self._set_window_icon()
        self._schedule_dark_titlebar()
        self.after(50, self._enable_drop_target)

        # Restore state
        self.root_folder    = saved_root
        self.folder_states  = saved_states
        self.selected_folder = saved_folder
        self.selected_index  = saved_idx
        self.loading_frames  = saved_loading
        self.load_token      = saved_token

        if saved_root:
            self.drop_var.set(str(saved_root))
            if self.folder_states:
                self.render_folder_tree()
                if saved_folder and saved_folder in self.folder_states:
                    self._set_folder_row_selected(saved_folder)
                    fs = self.folder_states[saved_folder]
                    if fs.frames is not None:
                        self.render_thumbnails()
                        n = len(fs.frames)
                        idx = max(0, min(saved_idx, n - 1)) if n else 0
                        self.select_frame(idx, save_previous=False)

    def _change_export_mode(self, mode: str) -> None:
        if mode == self._export_mode_choice:
            return
        self._export_mode_choice = mode
        _save_export_mode_choice(mode)
        if is_raw_export_mode(mode) and self.use_colorcor_var.get():
            self.use_colorcor_var.set(False)
            self.on_colorcor_toggle()
        if self._menubar_frame is not None:
            self._menubar_frame.destroy()
            self._menubar_frame = None
        self._build_menubar(before=self._toolbar_bar)
        for folder in self.folder_states:
            self._refresh_folder_checkpoint_badge(folder)
        label = EXPORT_MODE_LABELS.get(mode, mode)
        self.set_progress(self.progress_var.get(), f"Режим экспорта: {label}")

    def _change_load_mode(self, mode: str) -> None:
        if mode == self._load_mode_choice:
            return
        self._load_mode_choice = mode
        _save_load_mode_choice(mode)
        self.load_token += 1
        for folder_state in self.folder_states.values():
            folder_state.frames = None
        if self._menubar_frame is not None:
            self._menubar_frame.destroy()
            self._menubar_frame = None
        self._build_menubar(before=self._toolbar_bar)
        label = LOAD_MODE_LABELS.get(mode, mode)
        self.set_progress(self.progress_var.get(), f"Режим загрузки: {label}")
        if self.selected_folder and self.selected_folder in self.folder_states:
            self.select_folder(self.selected_folder)
        for folder in self.folder_states:
            self._refresh_folder_checkpoint_badge(folder)

    def _set_window_icon(self, window: tk.Tk | tk.Toplevel | None = None) -> None:
        """Apply app icon to root or any child dialog."""
        target = window or self
        icon_path = resource_path("assets", "image", "icon_autoraw_gui.ico")
        if not icon_path.is_file():
            return
        try:
            target.iconbitmap(str(icon_path))
        except tk.TclError:
            pass

    def _prepare_dialog_window(self, window: tk.Toplevel) -> None:
        """Apply common dark-window integration to Toplevel dialogs."""
        self._set_window_icon(window)
        self._schedule_dark_titlebar(window)
        window.bind("<Map>", lambda _e, w=window: self._schedule_dark_titlebar(w), add="+")
        window.after_idle(lambda w=window: self._schedule_dark_titlebar(w))

    def _setup_theme(self) -> None:
        self.configure(bg=FIG_BG)

        # Kill ALL native tk highlight/border artifacts globally
        self.option_add("*highlightThickness",   0)
        self.option_add("*highlightBackground",  FIG_BG)
        self.option_add("*highlightColor",       FIG_ACCENT)
        self.option_add("*borderWidth",          0)
        self.option_add("*relief",               "flat")
        self.option_add("*Background",           FIG_PANEL)
        self.option_add("*Foreground",           FIG_TEXT)
        self.option_add("*selectBackground",     FIG_SEL)
        self.option_add("*selectForeground",     "#ffffff")
        self.option_add("*insertBackground",     FIG_TEXT)
        self.option_add("*activeBackground",     FIG_PANEL_L)
        self.option_add("*activeForeground",     "#ffffff")

        # ── Force dark theme on ALL tk.Menu instances ─────────────
        self.option_add("*Menu.background",          FIG_PANEL,  "widgetDefault")
        self.option_add("*Menu.foreground",          FIG_TEXT,   "widgetDefault")
        self.option_add("*Menu.activeBackground",    FIG_PANEL_L, "widgetDefault")
        self.option_add("*Menu.activeForeground",    "#ffffff",  "widgetDefault")
        self.option_add("*Menu.disabledForeground",  FIG_TEXT2,  "widgetDefault")
        self.option_add("*Menu.selectColor",         FIG_ACCENT, "widgetDefault")
        self.option_add("*Menu.relief",              "flat",     "widgetDefault")
        self.option_add("*Menu.borderWidth",         0,          "widgetDefault")
        self.option_add("*Menu.activeBorderWidth",   0,          "widgetDefault")
        self.option_add("*Menu.font",     ("Segoe UI", 10),      "widgetDefault")
        self.option_add("*Menu.tearOff",             0,          "widgetDefault")

        # Tk/ttk dropdown popups use a hidden Listbox on Windows.
        self.option_add("*Listbox.background",          FIG_PANEL,   "widgetDefault")
        self.option_add("*Listbox.foreground",          FIG_TEXT,    "widgetDefault")
        self.option_add("*Listbox.selectBackground",    FIG_PANEL_L, "widgetDefault")
        self.option_add("*Listbox.selectForeground",    "#ffffff",   "widgetDefault")
        self.option_add("*Listbox.highlightThickness",  0,           "widgetDefault")
        self.option_add("*Listbox.borderWidth",         1,           "widgetDefault")
        self.option_add("*Listbox.relief",              "flat",      "widgetDefault")
        self.option_add("*TCombobox*Listbox.background",       FIG_PANEL,   "widgetDefault")
        self.option_add("*TCombobox*Listbox.foreground",       FIG_TEXT,    "widgetDefault")
        self.option_add("*TCombobox*Listbox.selectBackground", FIG_PANEL_L, "widgetDefault")
        self.option_add("*TCombobox*Listbox.selectForeground", "#ffffff",   "widgetDefault")

        st = ttk.Style(self)
        st.theme_use("clam")

        # ── Global reset — kill all borders/highlights ─────────────
        st.configure(".",
            background=FIG_PANEL,
            foreground=FIG_TEXT,
            font=("Segoe UI", 10),
            borderwidth=0,
            relief="flat",
            bordercolor=FIG_BORDER,
            lightcolor=FIG_PANEL,
            darkcolor=FIG_PANEL,
            highlightthickness=0,
            highlightbackground=FIG_BG,
            highlightcolor=FIG_ACCENT,
            focuscolor="",
        )
        st.configure("TFrame",  background=FIG_PANEL,
                     borderwidth=0, relief="flat",
                     lightcolor=FIG_PANEL, darkcolor=FIG_PANEL)
        st.configure("TLabel",  background=FIG_PANEL, foreground=FIG_TEXT,
                     borderwidth=0)

        # ── Buttons ────────────────────────────────────────────────
        st.configure("TButton",
            background=FIG_BTN,
            foreground=FIG_TEXT,
            padding=(10, 5),
            relief="flat",
            borderwidth=0,
            focuscolor="",
            lightcolor=FIG_BTN,
            darkcolor=FIG_BTN,
        )
        st.map("TButton",
            background=[("active", FIG_PANEL_L), ("pressed", "#222222")],
            foreground=[("active", "#ffffff"),   ("pressed", "#ffffff")],
            lightcolor=[("active", FIG_PANEL_L)],
            darkcolor= [("active", FIG_PANEL_L)],
        )
        st.configure("Accent.TButton",
            background=FIG_ACCENT,
            foreground="#ffffff",
            padding=(12, 5),
            relief="flat",
            borderwidth=0,
            focuscolor="",
            lightcolor=FIG_ACCENT,
            darkcolor=FIG_ACCENT,
        )
        st.map("Accent.TButton",
            background=[("active", FIG_ACCENT_H), ("pressed", "#2a6dbf")],
            lightcolor=[("active", FIG_ACCENT_H)],
            darkcolor= [("active", FIG_ACCENT_H)],
        )
        st.configure("Ghost.TButton",
            background=FIG_PANEL,
            foreground=FIG_TEXT2,
            padding=(10, 5),
            relief="flat",
            borderwidth=1,
            focuscolor="",
            lightcolor=FIG_BORDER,
            darkcolor=FIG_BORDER,
        )
        st.map("Ghost.TButton",
            background=[("active", FIG_PANEL_L), ("pressed", FIG_PANEL_L)],
            foreground=[("active", FIG_TEXT), ("pressed", FIG_TEXT)],
            lightcolor=[("active", FIG_BORDER)],
            darkcolor=[("active", FIG_BORDER)],
        )

        # ── Treeview — Win11 Explorer dark style ───────────────────
        _TV_BG = FIG_BG          # dark background like Win11 explorer
        _TV_SEL = FIG_ACCENT     # accent-blue row selection
        st.configure("Treeview",
            background=_TV_BG,
            foreground=FIG_TEXT,
            fieldbackground=_TV_BG,
            borderwidth=0,
            relief="flat",
            rowheight=28,
            lightcolor=_TV_BG,
            darkcolor=_TV_BG,
            bordercolor=_TV_BG,
            padding=(2, 0),
        )
        st.configure("Treeview.Heading",
            background=_TV_BG,
            foreground=FIG_TEXT2,
            borderwidth=0,
            relief="flat",
            font=("Segoe UI", 9),
            lightcolor=_TV_BG,
            darkcolor=_TV_BG,
            bordercolor=_TV_BG,
        )
        st.map("Treeview",
            background=[
                ("selected", "focus",   _TV_SEL),
                ("selected", "!focus",  FIG_PANEL_L),
                ("active",              FIG_PANEL_L),
            ],
            foreground=[
                ("selected", "#ffffff"),
            ],
            lightcolor=[("selected", _TV_SEL)],
            darkcolor= [("selected", _TV_SEL)],
        )
        st.map("Treeview.Heading",
            background=[("active", FIG_PANEL_L)],
            relief=[("active", "flat")],
        )
        # Remove focus dashed rectangle and separator lines
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

        # ── Progress bar ───────────────────────────────────────────
        st.configure("TProgressbar",
            background=FIG_ACCENT,
            troughcolor=FIG_INPUT,
            borderwidth=0,
            thickness=4,
            lightcolor=FIG_ACCENT,
            darkcolor=FIG_ACCENT,
        )
        st.configure("Horizontal.TProgressbar",
            background=FIG_ACCENT,
            troughcolor=FIG_INPUT,
            borderwidth=0,
            thickness=4,
            lightcolor=FIG_ACCENT,
            darkcolor=FIG_ACCENT,
        )
        st.layout("ExportQueue.Horizontal.TProgressbar", st.layout("Horizontal.TProgressbar"))
        st.configure("ExportQueue.Horizontal.TProgressbar",
            background=FIG_BORDER,
            troughcolor=FIG_INPUT,
            borderwidth=0,
            thickness=4,
            lightcolor=FIG_BORDER,
            darkcolor=FIG_BORDER,
        )
        st.layout("ExportDone.Horizontal.TProgressbar", st.layout("Horizontal.TProgressbar"))
        st.configure("ExportDone.Horizontal.TProgressbar",
            background=FIG_SUCCESS,
            troughcolor=FIG_SUCCESS,
            borderwidth=0,
            thickness=4,
            lightcolor=FIG_SUCCESS,
            darkcolor=FIG_SUCCESS,
        )

        # ── Entry ──────────────────────────────────────────────────
        st.configure("TEntry",
            fieldbackground=FIG_INPUT,
            foreground=FIG_TEXT,
            insertcolor=FIG_TEXT,
            borderwidth=1,
            relief="flat",
            bordercolor=FIG_BORDER,
            lightcolor=FIG_INPUT,
            darkcolor=FIG_INPUT,
        )
        st.map("TEntry",
            fieldbackground=[("focus", FIG_PANEL_L)],
            bordercolor=[("focus", FIG_ACCENT)],
            lightcolor=[("focus", FIG_ACCENT)],
        )

        # ── Spinbox ────────────────────────────────────────────────
        st.configure("TSpinbox",
            fieldbackground=FIG_INPUT,
            foreground=FIG_TEXT,
            insertcolor=FIG_TEXT,
            background=FIG_BTN,
            arrowcolor=FIG_TEXT2,
            borderwidth=1,
            relief="flat",
            bordercolor=FIG_BORDER,
            lightcolor=FIG_INPUT,
            darkcolor=FIG_INPUT,
        )
        st.map("TSpinbox",
            fieldbackground=[("focus", FIG_PANEL_L)],
            bordercolor=[("focus", FIG_ACCENT)],
        )

        # ── Combobox ───────────────────────────────────────────────
        st.configure("TCombobox",
            fieldbackground=FIG_INPUT,
            foreground=FIG_TEXT,
            background=FIG_BTN,
            selectbackground=FIG_SEL,
            arrowcolor=FIG_TEXT2,
            borderwidth=1,
            relief="flat",
            bordercolor=FIG_BORDER,
            lightcolor=FIG_INPUT,
            darkcolor=FIG_INPUT,
        )
        st.map("TCombobox",
            fieldbackground=[("readonly", FIG_INPUT)],
            background=[("active", FIG_PANEL_L)],
            bordercolor=[("focus", FIG_ACCENT), ("readonly", FIG_BORDER)],
            selectbackground=[("readonly", "")],
            selectforeground=[("readonly", FIG_TEXT)],
        )

        # ── Checkbuttons ───────────────────────────────────────────
        st.configure("TCheckbutton",
            background=FIG_PANEL,
            foreground=FIG_TEXT,
            indicatorcolor=FIG_INPUT,
            focuscolor="",
        )
        st.map("TCheckbutton",
            background=[("active", FIG_PANEL)],
            indicatorcolor=[("selected", FIG_ACCENT)],
        )
        st.configure("Dark.TCheckbutton",
            background=FIG_BG,
            foreground=FIG_TEXT,
            indicatorcolor=FIG_INPUT,
            focuscolor="",
        )
        st.map("Dark.TCheckbutton",
            background=[("active", FIG_BG)],
            indicatorcolor=[("selected", FIG_ACCENT)],
        )

        # ── Scrollbar — Win11 Explorer style ──────────────────────
        # Slim (idle): 4 px, no arrows, semi-transparent thumb
        # Wide (hover): 12 px, arrows appear, thumb becomes solid
        _SB_SLIM_W  = 4
        _SB_WIDE_W  = 12
        _SB_THUMB   = "#505050"   # idle thumb
        _SB_THUMB_H = "#787878"   # hover/active thumb
        _SB_TROUGH  = FIG_BG      # slim trough — blends into bg
        _SB_TROUGH_W = FIG_PANEL_L  # wide trough — slightly visible

        # --- Slim layouts (no arrows) --------------------------------
        for _orient, _sticky in [("Vertical", "ns"), ("Horizontal", "ew")]:
            st.layout(f"Win11Slim.{_orient}.TScrollbar", [
                (f"{_orient}.Scrollbar.trough", {
                    "sticky": _sticky,
                    "children": [
                        (f"{_orient}.Scrollbar.thumb", {
                            "expand": "1", "sticky": "nswe",
                        }),
                    ],
                }),
            ])
            st.configure(f"Win11Slim.{_orient}.TScrollbar",
                background=_SB_THUMB,
                troughcolor=_SB_TROUGH,
                bordercolor=_SB_TROUGH,
                lightcolor=_SB_TROUGH,
                darkcolor=_SB_TROUGH,
                gripcount=0, relief="flat", borderwidth=0, width=_SB_SLIM_W,
            )
            st.map(f"Win11Slim.{_orient}.TScrollbar",
                background=[("active", _SB_THUMB_H), ("pressed", FIG_ACCENT)],
            )

        # --- Wide layouts (with up/down arrows) ----------------------
        st.layout("Win11Wide.Vertical.TScrollbar", [
            ("Vertical.Scrollbar.trough", {
                "sticky": "ns",
                "children": [
                    ("Vertical.Scrollbar.uparrow",   {"side": "top",    "sticky": ""}),
                    ("Vertical.Scrollbar.thumb",      {"expand": "1",    "sticky": "nswe"}),
                    ("Vertical.Scrollbar.downarrow",  {"side": "bottom", "sticky": ""}),
                ],
            }),
        ])
        st.configure("Win11Wide.Vertical.TScrollbar",
            background=_SB_THUMB_H,
            troughcolor=_SB_TROUGH_W,
            bordercolor=_SB_TROUGH_W,
            lightcolor=_SB_TROUGH_W,
            darkcolor=_SB_TROUGH_W,
            arrowcolor=FIG_TEXT2,
            arrowsize=11,
            gripcount=0, relief="flat", borderwidth=0, width=_SB_WIDE_W,
        )
        st.map("Win11Wide.Vertical.TScrollbar",
            background=[("active", FIG_ACCENT), ("pressed", FIG_ACCENT_H)],
            arrowcolor=[("active", FIG_TEXT)],
        )

        st.layout("Win11Wide.Horizontal.TScrollbar", [
            ("Horizontal.Scrollbar.trough", {
                "sticky": "ew",
                "children": [
                    ("Horizontal.Scrollbar.leftarrow",  {"side": "left",  "sticky": ""}),
                    ("Horizontal.Scrollbar.thumb",       {"expand": "1",   "sticky": "nswe"}),
                    ("Horizontal.Scrollbar.rightarrow",  {"side": "right", "sticky": ""}),
                ],
            }),
        ])
        st.configure("Win11Wide.Horizontal.TScrollbar",
            background=_SB_THUMB_H,
            troughcolor=_SB_TROUGH_W,
            bordercolor=_SB_TROUGH_W,
            lightcolor=_SB_TROUGH_W,
            darkcolor=_SB_TROUGH_W,
            arrowcolor=FIG_TEXT2,
            arrowsize=11,
            gripcount=0, relief="flat", borderwidth=0, width=_SB_WIDE_W,
        )
        st.map("Win11Wide.Horizontal.TScrollbar",
            background=[("active", FIG_ACCENT), ("pressed", FIG_ACCENT_H)],
            arrowcolor=[("active", FIG_TEXT)],
        )

        # Keep legacy Vertical/Horizontal.TScrollbar as slim aliases
        for _orient, _sticky in [("Vertical", "ns"), ("Horizontal", "ew")]:
            st.layout(f"{_orient}.TScrollbar", [
                (f"{_orient}.Scrollbar.trough", {
                    "sticky": _sticky,
                    "children": [
                        (f"{_orient}.Scrollbar.thumb", {
                            "expand": "1", "sticky": "nswe",
                        }),
                    ],
                }),
            ])
            st.configure(f"{_orient}.TScrollbar",
                background=_SB_THUMB,
                troughcolor=_SB_TROUGH,
                bordercolor=_SB_TROUGH,
                lightcolor=_SB_TROUGH,
                darkcolor=_SB_TROUGH,
                gripcount=0, relief="flat", borderwidth=0, width=_SB_SLIM_W,
            )

        # ── Apply Windows dark title bar (also after window is mapped) ──
        self._schedule_dark_titlebar()

    def _schedule_dark_titlebar(self, window: tk.Tk | tk.Toplevel | None = None) -> None:
        """Re-apply DWM title bar when HWND is ready (Map / idle / short delay)."""
        target = window or self
        self._apply_dark_titlebar(target)
        target.after(50, lambda w=target: self._apply_dark_titlebar(w))

    def _apply_dark_titlebar(self, window: tk.Tk | tk.Toplevel | None = None) -> None:
        """Force Windows dark-mode title bar via DWM API."""
        if sys.platform != "win32":
            return
        target = window or self
        dark = self._resolve_dark(self._theme_choice)
        try:
            import ctypes

            user32 = ctypes.windll.user32
            dwmapi = ctypes.windll.dwmapi
            target.update_idletasks()
            hwnd = user32.GetParent(target.winfo_id())
            if not hwnd:
                hwnd = target.winfo_id()
            val = ctypes.c_int(1 if dark else 0)
            for attr in (20, 19):  # Win10 20H1+ / older preview builds
                dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(val), ctypes.sizeof(val),
                )
            # Title bar / border tint (BGR) — matches current app palette.
            if dark:
                caption_bgr = 0x00141414
                text_bgr = 0x00f0f0f0
            else:
                caption_bgr = 0x00f0f0f0
                text_bgr = 0x00141414
            caption = ctypes.c_int(caption_bgr)
            text = ctypes.c_int(text_bgr)
            for attr, value in ((34, caption), (35, caption), (36, text)):
                dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(value), ctypes.sizeof(value),
                )
        except Exception:
            pass

    def _style_all_menus(self, menu: tk.Menu | None = None) -> None:
        """Apply current palette to menubar and every cascade submenu."""
        root_menu = menu
        if root_menu is None:
            try:
                menu_name = self.cget("menu")
                if not menu_name:
                    return
                root_menu = self.nametowidget(menu_name)
            except (tk.TclError, KeyError):
                return
        if not isinstance(root_menu, tk.Menu):
            return

        opts: dict[str, object] = dict(
            bg=FIG_PANEL,
            fg=FIG_TEXT,
            activebackground=FIG_PANEL_L,
            activeforeground="#ffffff",
            disabledforeground=FIG_TEXT2,
            selectcolor=FIG_ACCENT,
            relief="flat",
            bd=0,
            borderwidth=0,
            activeborderwidth=0,
        )
        try:
            root_menu.configure(**opts)  # type: ignore[arg-type]
        except tk.TclError:
            pass
        try:
            last = root_menu.index("end")
        except tk.TclError:
            return
        if last is None:
            return
        for i in range(last + 1):
            try:
                if root_menu.type(i) != "cascade":
                    continue
                sub = root_menu.nametowidget(root_menu.entrycget(i, "menu"))
                if isinstance(sub, tk.Menu):
                    self._style_all_menus(sub)
            except tk.TclError:
                continue

    def _close_custom_menus(self, from_level: int = 0) -> None:
        """Close custom dropdown popups from the requested nesting level."""
        popups = getattr(self, "_menu_popups", [])
        for popup in popups[from_level:]:
            try:
                popup.destroy()
            except tk.TclError:
                pass
        self._menu_popups = popups[:from_level]

    def _widget_inside_menu_popup(self, widget: tk.Widget) -> bool:
        while widget is not None:
            if widget in getattr(self, "_menu_popups", []):
                return True
            if bool(getattr(widget, "_autoraw_menubar_item", False)):
                return True
            widget = widget.master  # type: ignore[assignment]
        return False

    def _ensure_global_click_handler(self) -> None:
        """Bind a single global <Button-1> handler that closes open menus on outside clicks."""
        if getattr(self, "_menu_global_click_bound", False):
            return
        self._menu_global_click_bound = True

        def _on_global_click(event: tk.Event) -> None:
            if self._menu_popups and not self._widget_inside_menu_popup(event.widget):
                self._close_custom_menus()

        self.bind_all("<Button-1>", _on_global_click, add="+")

    def _show_custom_menu(
        self,
        anchor: tk.Widget,
        items: list[dict[str, object]],
        *,
        x: int | None = None,
        y: int | None = None,
        level: int = 0,
    ) -> tk.Toplevel:
        """Cursor-like dark dropdown without native Windows white borders."""
        self._close_custom_menus(level)
        if level == 0:
            self._ensure_global_click_handler()

        popup = tk.Toplevel(self)
        popup.overrideredirect(True)
        popup.configure(bg=FIG_BORDER)
        popup.transient(self)

        body = tk.Frame(popup, bg=FIG_PANEL, bd=0, highlightthickness=0)
        body.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)

        row_width = 262

        def set_row_active(row: tk.Frame, active: bool) -> None:
            bg = FIG_PANEL_L if active else FIG_PANEL
            row.configure(bg=bg)
            for child in row.winfo_children():
                if isinstance(child, tk.Widget):
                    child.configure(bg=bg)

        for item in items:
            if item.get("separator"):
                tk.Frame(body, bg=FIG_BORDER, height=1, bd=0).pack(
                    fill=tk.X, padx=0, pady=4
                )
                continue

            label = str(item.get("label", ""))
            shortcut = str(item.get("shortcut", ""))
            children = item.get("children")
            command = item.get("command")

            row = tk.Frame(body, bg=FIG_PANEL, height=26, width=row_width,
                           bd=0, highlightthickness=0, cursor="hand2")
            row.pack(fill=tk.X, padx=4, pady=0)
            row.pack_propagate(False)

            if "checked" in item:
                tk.Label(row, text="✓" if item["checked"] else "", width=2,
                         bg=FIG_PANEL, fg=FIG_ACCENT, font=("Segoe UI", 10)).pack(side=tk.LEFT)
            tk.Label(row, text=label, bg=FIG_PANEL, fg=FIG_TEXT,
                     font=("Segoe UI", 9), anchor=tk.W, padx=10).pack(
                side=tk.LEFT, fill=tk.BOTH, expand=True
            )
            if children:
                tk.Label(row, text="›", bg=FIG_PANEL, fg=FIG_TEXT2,
                         font=("Segoe UI", 12), padx=10).pack(side=tk.RIGHT)
            elif shortcut:
                tk.Label(row, text=shortcut, bg=FIG_PANEL, fg=FIG_TEXT2,
                         font=("Segoe UI", 8), padx=10).pack(side=tk.RIGHT)

            def on_enter(_event: tk.Event, row=row, children=children) -> None:
                set_row_active(row, True)
                if isinstance(children, list):
                    self._show_custom_menu(
                        row,
                        children,  # type: ignore[arg-type]
                        x=row.winfo_rootx() + row.winfo_width() - 2,
                        y=row.winfo_rooty() - 1,
                        level=level + 1,
                    )
                else:
                    self._close_custom_menus(level + 1)

            def on_leave(_event: tk.Event, row=row, children=children) -> None:
                if not children:
                    set_row_active(row, False)

            def on_click(_event: tk.Event, command=command) -> str:
                if callable(command):
                    self._close_custom_menus()
                    command()
                return "break"

            for widget in (row, *row.winfo_children()):
                widget.bind("<Enter>", on_enter)
                widget.bind("<Leave>", on_leave)
                widget.bind("<Button-1>", on_click)

        if x is None:
            x = anchor.winfo_rootx()
        if y is None:
            y = anchor.winfo_rooty() + anchor.winfo_height()

        popup.geometry(f"+{x}+{y}")
        popup.update_idletasks()
        popup.lift(self)
        try:
            popup.attributes("-topmost", True)
            popup.after(120, lambda: popup.attributes("-topmost", False))
        except tk.TclError:
            pass
        try:
            popup.focus_force()
        except tk.TclError:
            pass
        popup.bind("<Escape>", lambda _e: self._close_custom_menus())

        self._menu_popups.append(popup)
        return popup

    def _make_menubar_item(self, parent: tk.Widget, text: str, items: list[dict[str, object]]) -> tk.Label:
        """Dark custom menubar item; native Windows menubar cannot be recolored."""
        item = tk.Label(
            parent,
            text=text,
            bg=FIG_BG,
            fg=FIG_TEXT,
            padx=10,
            pady=3,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        item._autoraw_menubar_item = True  # type: ignore[attr-defined]

        def set_active(active: bool) -> None:
            item.configure(bg=FIG_PANEL_L if active else FIG_BG,
                           fg="#ffffff" if active else FIG_TEXT)

        def show_menu(_event: tk.Event | None = None) -> str:
            set_active(True)
            self._show_custom_menu(item, items)
            self.after(120, lambda: set_active(False))
            return "break"

        item.bind("<Enter>", lambda _e: set_active(True))
        item.bind("<Leave>", lambda _e: set_active(False))
        item.bind("<Button-1>", show_menu)
        item.bind("<Return>", show_menu)
        item.bind("<space>", show_menu)
        item.configure(takefocus=1)
        item.pack(side=tk.LEFT, padx=(2, 0))
        return item

    def _win11_sb(
        self,
        parent: tk.Widget,
        orient: str = tk.VERTICAL,
        **kw: object,
    ) -> ttk.Scrollbar:
        """Win11-style scrollbar: 4 px idle, expands to 12 px with arrows on hover."""
        o = "Vertical" if orient == tk.VERTICAL else "Horizontal"
        slim = f"Win11Slim.{o}.TScrollbar"
        wide = f"Win11Wide.{o}.TScrollbar"

        sb = ttk.Scrollbar(parent, orient=orient, style=slim, **kw)  # type: ignore[arg-type]
        sb.bind("<Enter>", lambda _e: sb.configure(style=wide))
        sb.bind("<Leave>", lambda _e: sb.configure(style=slim))
        return sb

    def _section_label(self, parent: tk.Widget, text: str) -> None:
        bg = str(parent.cget("bg"))
        row = tk.Frame(parent, bg=bg)
        row.pack(fill=tk.X, padx=10, pady=(10, 6))
        # accent pip
        tk.Frame(row, bg=FIG_ACCENT, width=3, height=14).pack(side=tk.LEFT, padx=(0, 6))
        tk.Label(row, text=text.upper(), bg=bg,
                 fg=FIG_TEXT2, font=("Segoe UI", 8, "bold")).pack(side=tk.LEFT, anchor=tk.W)

    def _hsep(self, parent: tk.Widget) -> None:
        tk.Frame(parent, bg=FIG_BORDER, height=1).pack(fill=tk.X)

    def _rounded_rect(
        self,
        canvas: tk.Canvas,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        radius: int,
        *,
        fill: str,
        outline: str,
        width: int = 1,
    ) -> None:
        points = [
            x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
            x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
            x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
        ]
        canvas.create_polygon(points, smooth=True, splinesteps=16, fill=fill, outline=outline, width=width)

    def _draw_check(self, canvas: tk.Canvas, checked: bool) -> None:
        canvas.delete("all")
        bg = str(canvas.cget("bg"))
        if checked:
            # filled accent square + white tick
            self._rounded_rect(canvas, 1, 1, 19, 19, 4,
                                fill=FIG_ACCENT, outline=FIG_ACCENT, width=1)
            canvas.create_line(5, 10, 8, 14, 15, 6,
                                fill="#ffffff", width=2,
                                capstyle=tk.ROUND, joinstyle=tk.ROUND)
        else:
            # transparent interior, always-visible border (FIG_TEXT2 = medium gray)
            self._rounded_rect(canvas, 1, 1, 19, 19, 4,
                                fill=bg, outline=FIG_TEXT2, width=1)
        canvas.configure(highlightthickness=0)

    def _make_check(
        self,
        parent: tk.Widget,
        checked: bool,
        command,
        *,
        bg: str = FIG_BG,
        tooltip_text: str | None = None,
    ) -> tk.Canvas:
        canvas = tk.Canvas(parent, width=20, height=20, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        canvas._checked = checked  # type: ignore[attr-defined]
        self._draw_check(canvas, checked)

        def toggle(_event: tk.Event | None = None) -> str:
            new_value = not bool(getattr(canvas, "_checked", False))
            canvas._checked = new_value  # type: ignore[attr-defined]
            self._draw_check(canvas, new_value)
            command(new_value)
            return "break"

        canvas.bind("<Button-1>", toggle)
        canvas.bind("<Return>", toggle)
        canvas.bind("<space>", toggle)
        canvas.bind("<Enter>", lambda _e: canvas.configure(bg=FIG_PANEL_L if bg == FIG_BG else bg))
        canvas.bind("<Leave>", lambda _e: canvas.configure(bg=bg))
        canvas.configure(takefocus=1)
        if tooltip_text:
            canvas.bind("<FocusIn>", lambda _e: self.set_progress(self.progress_var.get(), tooltip_text))
        return canvas

    def _draw_switch(self, canvas: tk.Canvas, enabled: bool) -> None:
        canvas.delete("all")
        track = FIG_ACCENT if enabled else FIG_INPUT
        knob_x = 32 if enabled else 12
        self._rounded_rect(canvas, 1, 2, 47, 24, 12, fill=track, outline=FIG_BORDER if not enabled else track, width=1)
        canvas.create_oval(knob_x - 8, 5, knob_x + 8, 21, fill="#ffffff", outline="")
        canvas.create_text(62, 13, text="ВКЛ" if enabled else "ВЫКЛ", fill=FIG_TEXT if enabled else FIG_TEXT2,
                           font=("Segoe UI", 8, "bold"), anchor=tk.W)

    def _draw_modern_switch(self, canvas: tk.Canvas, enabled: bool, *, hover: bool = False) -> None:
        """Компактный переключатель в стиле Win11 / iOS."""
        canvas.delete("all")
        track_off = "#404040" if not hover else "#4a4a4a"
        track_on = FIG_ACCENT_H if hover else FIG_ACCENT
        track = track_on if enabled else track_off
        outline = track_on if enabled else FIG_BORDER
        self._rounded_rect(canvas, 1, 2, 45, 22, 11, fill=track, outline=outline, width=1)
        knob_x = 33 if enabled else 13
        canvas.create_oval(knob_x - 8, 4, knob_x + 8, 20, fill="#ffffff", outline="", tags="knob")
        if enabled:
            canvas.create_oval(knob_x - 7, 5, knob_x + 7, 19, fill="#ffffff", outline=FIG_ACCENT, width=1)

    def _make_switch(
        self,
        parent: tk.Widget,
        variable: tk.BooleanVar,
        command,
        *,
        modern: bool = False,
    ) -> tk.Canvas:
        w, h = (46, 24) if modern else (92, 26)
        canvas = tk.Canvas(parent, width=w, height=h, bg=FIG_PANEL, highlightthickness=0, bd=0, cursor="hand2")
        canvas._hover = False  # type: ignore[attr-defined]

        def redraw() -> None:
            if modern:
                self._draw_modern_switch(canvas, bool(variable.get()), hover=bool(canvas._hover))
            else:
                self._draw_switch(canvas, bool(variable.get()))

        redraw()

        def toggle(_event: tk.Event | None = None) -> str:
            variable.set(not bool(variable.get()))
            redraw()
            command()
            return "break"

        canvas.bind("<Button-1>", toggle)
        canvas.bind("<Return>", toggle)
        canvas.bind("<space>", toggle)
        canvas.bind("<Enter>", lambda _e: (setattr(canvas, "_hover", True), redraw()))
        canvas.bind("<Leave>", lambda _e: (setattr(canvas, "_hover", False), redraw()))
        canvas.configure(takefocus=1)
        return canvas

    def _build_menubar(self, *, before: tk.Widget | None = None) -> None:
        """Dark custom menubar — native Windows menubar ignores Tk colors."""
        try:
            self.config(menu="")
        except tk.TclError:
            pass

        menubar = tk.Frame(self, bg=FIG_BG, height=25, bd=0, highlightthickness=0)
        self._menubar_frame = menubar
        pack_kw: dict[str, object] = dict(fill=tk.X)
        if before is not None:
            pack_kw["before"] = before
        menubar.pack(**pack_kw)  # type: ignore[arg-type]
        menubar.pack_propagate(False)
        inner = tk.Frame(menubar, bg=FIG_BG, bd=0, highlightthickness=0)
        inner.pack(side=tk.LEFT, fill=tk.Y, padx=(4, 0))
        tk.Frame(menubar, bg=FIG_BORDER, height=1, bd=0).pack(side=tk.BOTTOM, fill=tk.X)

        # ── Вид ─────────────────────────────────────────────────────
        theme_items: list[dict[str, object]] = []
        for _lbl, _mode in (
            ("☀  Светлая", "light"),
            ("🌙  Тёмная",  "dark"),
            ("⚙  Как в системе", "system"),
        ):
            _is_cur = (self._theme_choice == _mode)
            theme_items.append(
                dict(
                    label=("✓  " if _is_cur else "    ") + _lbl,
                    command=lambda m=_mode: self._change_theme(m),
                )
            )
        view_items: list[dict[str, object]] = [
            dict(label="Тема", children=theme_items),
        ]
        self._make_menubar_item(inner, "Вид", view_items)

        # ── Настройки ────────────────────────────────────────────────
        export_mode_items: list[dict[str, object]] = []
        for _mode, _lbl in EXPORT_MODE_LABELS.items():
            _is_cur = self._export_mode_choice == _mode
            export_mode_items.append(
                dict(
                    label=_lbl, checked=_is_cur,
                    command=lambda m=_mode: self._change_export_mode(m),
                )
            )
        load_mode_items: list[dict[str, object]] = []
        for _lbl, _mode in (
            ("Быстрый", "fast"),
            ("Старый", "standard"),
        ):
            _is_cur = self._load_mode_choice == _mode
            load_mode_items.append(
                dict(
                    label=("✓  " if _is_cur else "    ") + _lbl,
                    command=lambda m=_mode: self._change_load_mode(m),
                )
            )
        settings_items: list[dict[str, object]] = [
            dict(label="Режим экспорта", children=export_mode_items),
            dict(label="Режим загрузки", children=load_mode_items),
            dict(separator=True),
            dict(label="Уведомления от Zona…", command=self.show_zona_settings),
        ]
        self._make_menubar_item(inner, "Настройки", settings_items)

        # ── Инструменты ─────────────────────────────────────────────
        enable_tools_items: list[dict[str, object]] = [
            dict(
                label=("✓  " if self.use_droplet_var.get() else "    ") + "Дроплет",
                command=self._toggle_use_droplet,
            ),
            dict(
                label=("✓  " if self.use_autoaction_var.get() else "    ") + "АвтоЭкшен",
                command=self._toggle_use_autoaction,
            ),
        ]
        tools_items: list[dict[str, object]] = [
            dict(label="Включить инструменты", children=enable_tools_items),
            dict(separator=True),
            dict(label="Цветокор…", command=self.show_colorcor_window),
            dict(label="Сбросить все checkpoint", command=self._reset_all_checkpoints),
            dict(separator=True),
            dict(label="АвтоЭкшен…", command=self.launch_autoaction),
            dict(label="Парсер MAX…", command=self.show_outmax_settings),
        ]
        self._make_menubar_item(inner, "Инструменты", tools_items)

        # ── О программе ─────────────────────────────────────────────
        about_items: list[dict[str, object]] = [
            dict(label="Управление и горячие клавиши", shortcut="F1", command=self.show_hotkeys),
            dict(separator=True),
            dict(label="Проверить обновление…", command=self.check_updates),
            dict(separator=True),
            dict(label="Сообщить об ошибке…", command=lambda: self.show_feedback(FeedbackType.BUG)),
            dict(label="Предложить улучшение…", command=lambda: self.show_feedback(FeedbackType.FEATURE)),
            dict(separator=True),
            dict(label="Инструкция", command=self.show_manual),
            dict(label="Что изменилось", command=self.show_changelog),
            dict(label="О программе", command=self.show_about),
        ]
        self._make_menubar_item(inner, "О программе", about_items)

    def _build_ui(self) -> None:
        self._setup_theme()
        self._build_menubar()

        # F1 hotkey — show hotkeys dialog
        self.bind("<F1>", lambda _e: self.show_hotkeys())
        self.bind_all("<KeyPress-space>", self._preview_space_press)
        self.bind_all("<KeyRelease-space>", self._preview_space_release)

        # ── Path / action toolbar ─────────────────────────────────────
        bar = tk.Frame(self, bg=FIG_PANEL, height=44)
        self._toolbar_bar = bar
        bar.pack(fill=tk.X)
        bar.pack_propagate(False)
        tk.Frame(bar, bg=FIG_BORDER, height=1).pack(side=tk.BOTTOM, fill=tk.X)

        bar_inner = tk.Frame(bar, bg=FIG_PANEL)
        bar_inner.pack(fill=tk.BOTH, expand=True, padx=10, pady=6)

        self.drop_var = tk.StringVar(value="Перетащите папки для добавления…")
        self.drop_entry = ttk.Entry(bar_inner, textvariable=self.drop_var, font=("Segoe UI", 10))
        self.drop_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self._bind_entry_editing(self.drop_entry)

        ttk.Button(bar_inner, text="📂", width=3, command=self.pick_folder).pack(side=tk.LEFT, padx=(0, 4))

        self._export_actions = tk.Frame(bar_inner, bg=FIG_PANEL)
        self._export_actions.pack(side=tk.LEFT, padx=(2, 12))
        self.export_action_btn = ttk.Button(
            self._export_actions,
            text="Экспорт",
            style="Accent.TButton",
            width=11,
            command=self._on_export_action,
        )
        self.export_action_btn.pack(side=tk.LEFT)
        self.export_cancel_btn = ttk.Button(
            self._export_actions,
            text="Отмена",
            style="Ghost.TButton",
            width=9,
            command=self._cancel_export,
        )

        # ── Status bar ───────────────────────────────────────────────
        sb = tk.Frame(self, bg=FIG_BG, height=22)
        sb.pack(fill=tk.X)
        sb.pack_propagate(False)
        self.progress_var = tk.DoubleVar(value=0)
        self.progress_bar = ttk.Progressbar(sb, variable=self.progress_var, maximum=100, length=200)
        self.progress_bar.pack(side=tk.LEFT, padx=(10, 8), pady=4)
        self.progress_label = tk.StringVar(value="Готово")
        tk.Label(sb, textvariable=self.progress_label, bg=FIG_BG, fg=FIG_TEXT2,
                 font=("Segoe UI", 9)).pack(side=tk.LEFT)
        tk.Frame(self, bg=FIG_BORDER, height=1).pack(fill=tk.X)

        # ── System status bar (bottom) ───────────────────────────────
        tk.Frame(self, bg=FIG_BORDER, height=1).pack(side=tk.BOTTOM, fill=tk.X)
        sysbar = tk.Frame(self, bg=FIG_PANEL, height=24)
        sysbar.pack(side=tk.BOTTOM, fill=tk.X)
        sysbar.pack_propagate(False)
        self._build_sysbar(sysbar)

        # ── Main body ────────────────────────────────────────────────
        body = tk.Frame(self, bg=FIG_BG)
        body.pack(fill=tk.BOTH, expand=True)

        # ── Left: folder list ─────────────────────────────────────
        left = tk.Frame(body, bg=FIG_BG, width=300)
        left.pack(side=tk.LEFT, fill=tk.Y)
        left.pack_propagate(False)
        self._section_label(left, "Папки")

        _tree_frame = tk.Frame(left, bg=FIG_BG)
        _tree_frame.pack(fill=tk.BOTH, expand=True, padx=(6, 2), pady=(0, 6))

        self._folder_list_canvas = tk.Canvas(_tree_frame, bg=FIG_BG, highlightthickness=0, bd=0)
        _folder_sb = self._win11_sb(
            _tree_frame, orient=tk.VERTICAL,
            command=self._folder_list_canvas.yview,
        )
        self._folder_list_canvas.configure(yscrollcommand=_folder_sb.set)
        _folder_sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._folder_list_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._folder_list_inner = tk.Frame(self._folder_list_canvas, bg=FIG_BG)
        self._folder_list_window = self._folder_list_canvas.create_window(
            (0, 0), window=self._folder_list_inner, anchor=tk.NW,
        )

        def _folder_list_inner_configure(_event: tk.Event) -> None:
            self._folder_list_canvas.configure(scrollregion=self._folder_list_canvas.bbox("all"))

        def _folder_list_canvas_configure(event: tk.Event) -> None:
            self._folder_list_canvas.itemconfigure(self._folder_list_window, width=event.width)

        self._folder_list_inner.bind("<Configure>", _folder_list_inner_configure)
        self._folder_list_canvas.bind("<Configure>", _folder_list_canvas_configure)

        # left separator
        tk.Frame(body, bg=FIG_BORDER, width=1).pack(side=tk.LEFT, fill=tk.Y)

        # ── Right: thumbnails + info — pack RIGHT before center ───
        # (RIGHT items must be packed before the LEFT+expand center)
        right = tk.Frame(body, bg=FIG_BG, width=RIGHT_PANEL_W)
        right.pack(side=tk.RIGHT, fill=tk.Y)
        right.pack_propagate(False)

        # right separator
        tk.Frame(body, bg=FIG_BORDER, width=1).pack(side=tk.RIGHT, fill=tk.Y)

        self.info_var = tk.StringVar(value="Папка не загружена")

        # ── Etalon reference widget ──────────────────────────────────────
        _ref_w = RIGHT_PANEL_W - 16          # 8 px padding each side
        _ref_h = _ref_w * 3 // 4             # 4:3 to match output aspect
        self._ref_w = _ref_w
        self._ref_h = _ref_h
        self._ref_photo: ImageTk.PhotoImage | None = None

        # Header row for etalon — icon + label, clean flat Win11 style
        _ref_hdr = tk.Frame(right, bg=FIG_BG)
        _ref_hdr.pack(fill=tk.X, padx=8, pady=(8, 4))
        tk.Frame(_ref_hdr, bg=FIG_ACCENT, width=3, height=14).pack(side=tk.LEFT, padx=(0, 6))
        tk.Label(_ref_hdr, text="ЭТАЛОН", bg=FIG_BG, fg=FIG_TEXT2,
                 font=("Segoe UI", 8, "bold")).pack(side=tk.LEFT)

        # Canvas — no outer border frame, border is drawn by the canvas bg contrast
        self.ref_canvas = tk.Canvas(
            right, width=_ref_w, height=_ref_h,
            bg=FIG_PANEL, highlightthickness=1,
            highlightbackground=FIG_BORDER, cursor="hand2",
        )
        self.ref_canvas.pack(padx=8, pady=(0, 6))
        self.ref_canvas.create_text(
            _ref_w // 2, _ref_h // 2 - 10,
            text="Эталон не загружен", fill=FIG_TEXT2,
            font=("Segoe UI", 10),
        )
        self.ref_canvas.create_text(
            _ref_w // 2, _ref_h // 2 + 10,
            text="Нажмите для выбора", fill=FIG_TEXT2,
            font=("Segoe UI", 8),
        )
        self.ref_canvas.bind("<Button-1>", lambda _e: self._pick_etalon())

        self._hsep(right)

        thumb_wrap = tk.Frame(right, bg=FIG_BG)
        thumb_wrap.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        self.thumb_canvas = tk.Canvas(thumb_wrap, bg=FIG_BG, highlightthickness=0, bd=0)
        thumb_scroll = self._win11_sb(
            thumb_wrap, orient=tk.VERTICAL, command=self.thumb_canvas.yview,
        )
        self.thumb_canvas.configure(yscrollcommand=thumb_scroll.set)
        thumb_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.thumb_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.thumbs = tk.Frame(self.thumb_canvas, bg=FIG_BG)
        self._thumb_canvas_window = self.thumb_canvas.create_window(
            (0, 0), window=self.thumbs, anchor=tk.NW,
        )
        self.thumbs.bind(
            "<Configure>",
            lambda _e: self.thumb_canvas.configure(scrollregion=self.thumb_canvas.bbox("all")),
        )
        self.thumb_canvas.bind(
            "<Configure>",
            lambda e: self.thumb_canvas.itemconfigure(self._thumb_canvas_window, width=e.width),
        )
        self.thumb_canvas.bind("<MouseWheel>", self._on_thumb_mousewheel)
        self.thumbs.bind("<MouseWheel>", self._on_thumb_mousewheel)

        # ── Center: canvas + transform controls ───────────────────
        self.center_frame = tk.Frame(body, bg=FIG_BG)
        self.center_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        center = self.center_frame

        preview_wrap = tk.Frame(center, bg=FIG_BG)
        preview_wrap.pack(fill=tk.BOTH, expand=True)
        preview_wrap.grid_rowconfigure(0, weight=1)
        preview_wrap.grid_columnconfigure(0, weight=1)

        self.preview = tk.Canvas(
            preview_wrap,
            width=PREVIEW_SIZE[0],
            height=PREVIEW_SIZE[1],
            bg=_PREVIEW_BG,
            highlightthickness=0,
        )
        self.preview.grid(row=0, column=0, sticky="nsew")
        preview_scroll_y = ttk.Scrollbar(preview_wrap, orient=tk.VERTICAL, command=self.preview.yview)
        preview_scroll_x = ttk.Scrollbar(preview_wrap, orient=tk.HORIZONTAL, command=self.preview.xview)
        preview_scroll_y.grid(row=0, column=1, sticky="ns")
        preview_scroll_x.grid(row=1, column=0, sticky="ew")
        self.preview.configure(
            xscrollcommand=preview_scroll_x.set,
            yscrollcommand=preview_scroll_y.set,
        )
        self.preview.bind("<ButtonPress-1>", self.start_drag)
        self.preview.bind("<B1-Motion>",     self.drag_preview)
        self.preview.bind("<ButtonRelease-1>", self.stop_drag)
        self.preview.bind("<MouseWheel>",    self.mousewheel_zoom)
        self.preview.bind("<Left>",  lambda _e: self.nudge_current(-1, 0))
        self.preview.bind("<Right>", lambda _e: self.nudge_current(1, 0))
        self.preview.bind("<Up>",    lambda _e: self.nudge_current(0, -1))
        self.preview.bind("<Down>",  lambda _e: self.nudge_current(0, 1))

        # ── Bottom controls panel ────────────────────────────────────
        bottom = tk.Frame(center, bg=FIG_PANEL)
        bottom.pack(fill=tk.X)
        tk.Frame(bottom, bg=FIG_BORDER, height=1).pack(fill=tk.X)

        # ── Sliders + reset ──────────────────────────────────────────
        ctrl_wrap = tk.Frame(bottom, bg=FIG_PANEL)
        ctrl_wrap.pack(fill=tk.X, padx=16, pady=(10, 0))

        # row 1 — position
        row1 = tk.Frame(ctrl_wrap, bg=FIG_PANEL)
        row1.pack(fill=tk.X)
        self.offset_x = self._slider(row1, "X",       -450,  450,     self.update_current, "{:.0f}")
        self.offset_y = self._slider(row1, "Y",       -350,  350,     self.update_current, "{:.0f}")
        # row 2 — transform
        row2 = tk.Frame(ctrl_wrap, bg=FIG_PANEL)
        row2.pack(fill=tk.X, pady=(6, 0))
        self.zoom     = self._slider(row2, "Масштаб",  ZOOM_MIN, ZOOM_MAX, self.update_current, "{:.2f}")
        self.rotation = self._slider(
            row2,
            "Поворот",
            -20,
            20,
            self.update_current,
            "{:.1f}°",
            resolution=0.1,
        )
        self.zoom.set(1.0)

        rb = tk.Frame(ctrl_wrap, bg=FIG_PANEL)
        rb.pack(fill=tk.X, pady=(2, 10))
        ttk.Button(rb, text="Сбросить кадр",  command=self.reset_current).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(rb, text="Сбросить папку", command=self.reset_folder).pack(side=tk.LEFT)

        self.after_idle(self._sync_export_ui)

    def _init_colorcor_vars(self) -> None:
        if hasattr(self, "use_colorcor_var"):
            return
        self.profile_var = tk.StringVar(value=STANDARD_PROFILE)
        self.exposure_var = tk.IntVar(value=STANDARD_EXPOSURE)
        self.contrast_var = tk.IntVar(value=STANDARD_CONTRAST)
        self.shadows_var = tk.IntVar(value=STANDARD_SHADOWS)
        self.highlights_var = tk.IntVar(value=STANDARD_HIGHLIGHTS)
        self.blacks_var = tk.IntVar(value=STANDARD_BLACKS)
        self.saturation_var = tk.IntVar(value=STANDARD_SATURATION)
        self.temperature_var = tk.IntVar(value=STANDARD_TEMPERATURE)
        self.tint_var = tk.IntVar(value=STANDARD_TINT)
        self.use_colorcor_var = tk.BooleanVar(value=False)

    def _sync_colorcor_switch(self) -> None:
        sw = getattr(self, "colorcor_switch", None)
        if sw is None:
            return
        try:
            if not sw.winfo_exists():
                return
        except tk.TclError:
            return
        self._draw_modern_switch(
            sw,
            bool(self.use_colorcor_var.get()),
            hover=bool(getattr(sw, "_hover", False)),
        )

    def _build_colorcor_panel(self, parent: tk.Frame) -> None:
        head = tk.Frame(parent, bg=FIG_PANEL)
        head.pack(fill=tk.X, padx=12, pady=(10, 6))
        pip_row = tk.Frame(head, bg=FIG_PANEL)
        pip_row.pack(side=tk.LEFT)
        tk.Frame(pip_row, bg=FIG_ACCENT, width=3, height=14).pack(side=tk.LEFT, padx=(0, 6))
        tk.Label(pip_row, text="ЦВЕТОКОР", bg=FIG_PANEL, fg=FIG_TEXT2,
                 font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        head_right = tk.Frame(head, bg=FIG_PANEL)
        head_right.pack(side=tk.RIGHT)
        self.colorcor_switch = self._make_switch(
            head_right, self.use_colorcor_var, self.on_colorcor_toggle, modern=True
        )
        self.colorcor_switch.pack(side=tk.LEFT)

        tk.Frame(parent, bg=FIG_BORDER, height=1).pack(fill=tk.X)

        scroll_wrap = tk.Frame(parent, bg=FIG_PANEL)
        scroll_wrap.pack(fill=tk.BOTH, expand=True)
        cc_canvas = tk.Canvas(scroll_wrap, bg=FIG_PANEL, highlightthickness=0, bd=0)
        cc_scroll = self._win11_sb(scroll_wrap, orient=tk.VERTICAL, command=cc_canvas.yview)
        cc_canvas.configure(yscrollcommand=cc_scroll.set)
        cc_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        cc_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        cc_inner = tk.Frame(cc_canvas, bg=FIG_PANEL)
        cc_window = cc_canvas.create_window((0, 0), window=cc_inner, anchor=tk.NW, width=COLORCOR_PANEL_W - 20)

        def _on_inner_configure(_event: tk.Event | None = None) -> None:
            cc_canvas.configure(scrollregion=cc_canvas.bbox("all"))

        def _on_canvas_configure(event: tk.Event) -> None:
            cc_canvas.itemconfigure(cc_window, width=max(1, event.width))

        cc_inner.bind("<Configure>", _on_inner_configure)
        cc_canvas.bind("<Configure>", _on_canvas_configure)
        cc_canvas.bind("<MouseWheel>", lambda e: cc_canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))

        sliders = [
            ("Экспозиция", -30, 30, "{:.0f}", self.exposure_var),
            ("Контраст", -100, 100, "{:.0f}", self.contrast_var),
            ("Тени", -100, 100, "{:.0f}", self.shadows_var),
            ("Света", -100, 100, "{:.0f}", self.highlights_var),
            ("Чёрные", -100, 100, "{:.0f}", self.blacks_var),
            ("Насыщенность", -100, 100, "{:.0f}", self.saturation_var),
            ("Температура", 2000, 10000, "{:.0f}K", self.temperature_var),
            ("Оттенок", -100, 100, "{:.0f}", self.tint_var),
        ]
        for label, start, end, fmt, var in sliders:
            self._slider(
                cc_inner,
                label,
                start,
                end,
                self.update_current,
                fmt,
                stacked=True,
                existing_var=var,
                editable=True,
            )

        foot = tk.Frame(parent, bg=FIG_PANEL)
        foot.pack(fill=tk.X, padx=12, pady=(4, 10))
        ttk.Button(foot, text="Сохранить", command=self.save_color_settings).pack(fill=tk.X, pady=(0, 4))
        ttk.Button(foot, text="Сбросить", command=self.reset_color_settings).pack(fill=tk.X, pady=(0, 4))
        ttk.Button(foot, text="Применить к папке", command=self.apply_look_to_folder).pack(fill=tk.X)

    def show_colorcor_window(self) -> None:
        if self._colorcor_win is not None and self._colorcor_win.winfo_exists():
            self._colorcor_win.deiconify()
            self._colorcor_win.lift()
            self._colorcor_win.focus_set()
            return

        win = tk.Toplevel(self)
        self._colorcor_win = win
        win.title("Цветокор")
        win.geometry(f"{COLORCOR_PANEL_W + 24}x560")
        win.minsize(COLORCOR_PANEL_W + 24, 420)
        win.resizable(True, True)
        win.configure(bg=FIG_BG)
        win.transient(self)
        self._prepare_dialog_window(win)

        def _close() -> None:
            self._colorcor_win = None
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", _close)

        panel = tk.Frame(win, bg=FIG_PANEL)
        panel.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        if is_raw_export_mode(self._export_mode_choice):
            hint = tk.Frame(panel, bg=FIG_PANEL_L, padx=10, pady=8)
            hint.pack(fill=tk.X, padx=12, pady=(0, 8))
            tk.Label(
                hint,
                text="При экспорте цветокор из GUI не применяется — коррекция в RAW-дроплете выбранного режима.",
                bg=FIG_PANEL_L,
                fg=FIG_TEXT2,
                font=("Segoe UI", 8),
                wraplength=COLORCOR_PANEL_W - 8,
                justify=tk.LEFT,
            ).pack(anchor="w")

        self._build_colorcor_panel(panel)

        btn_row = tk.Frame(win, bg=FIG_BG)
        btn_row.pack(fill=tk.X, padx=12, pady=(0, 12))
        ttk.Button(btn_row, text="Закрыть", command=_close).pack(side=tk.RIGHT)

    def _refresh_menubar(self) -> None:
        if self._menubar_frame is not None:
            self._menubar_frame.destroy()
            self._menubar_frame = None
        self._build_menubar(before=self._toolbar_bar)

    def _toggle_use_droplet(self) -> None:
        new = not self.use_droplet_var.get()
        self.use_droplet_var.set(new)
        if new:
            self.use_autoaction_var.set(False)
        self._refresh_menubar()

    def _toggle_use_autoaction(self) -> None:
        new = not self.use_autoaction_var.get()
        self.use_autoaction_var.set(new)
        if new:
            self.use_droplet_var.set(False)
        self._refresh_menubar()

    def _on_export_action(self) -> None:
        if self._export_running:
            self._toggle_export_pause()
        else:
            self.export_checked()

    def _sync_export_ui(self) -> None:
        if not hasattr(self, "export_action_btn"):
            return
        if not self._export_running:
            self.export_action_btn.config(text="Экспорт", style="Accent.TButton")
            self.export_cancel_btn.pack_forget()
            return
        label = "Продолжить" if self._export_job.paused else "Пауза"
        self.export_action_btn.config(text=label, style="Accent.TButton")
        if not self.export_cancel_btn.winfo_ismapped():
            self.export_cancel_btn.pack(side=tk.LEFT, padx=(6, 0))

    def _toggle_export_pause(self) -> None:
        if not self._export_running:
            return
        if self._export_job.paused:
            self._export_job.resume()
            self.set_progress(self.progress_var.get(), "Экспорт продолжен")
        else:
            self._export_job.pause()
            self.set_progress(self.progress_var.get(), "Экспорт на паузе")
        self._sync_export_ui()

    def _cancel_export(self) -> None:
        if not self._export_running:
            return
        self._export_job.cancel()
        self.set_progress(self.progress_var.get(), "Отмена экспорта…")

    def _toast_workarea_xy(self, toast_w: int, toast_h: int, margin: int = 14) -> tuple[int, int]:
        """Правый нижний угол рабочей области (над панелью задач)."""
        if sys.platform == "win32":
            try:
                import ctypes

                class _RECT(ctypes.Structure):
                    _fields_ = [
                        ("left", ctypes.c_long),
                        ("top", ctypes.c_long),
                        ("right", ctypes.c_long),
                        ("bottom", ctypes.c_long),
                    ]

                rect = _RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                    x = rect.right - toast_w - margin
                    y = rect.bottom - toast_h - margin
                    return max(rect.left, x), max(rect.top, y)
            except Exception:
                pass
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        return sw - toast_w - margin, sh - toast_h - margin - 48

    def _apply_toast_round_corners(
        self,
        win: tk.Toplevel,
        toast_w: int,
        toast_h: int,
        radius: int = 14,
    ) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            win.update_idletasks()
            hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
            rgn = gdi32.CreateRoundRectRgn(0, 0, toast_w + 1, toast_h + 1, radius, radius)
            user32.SetWindowRgn(hwnd, rgn, True)
        except Exception:
            pass

    def _close_update_check_win(self) -> None:
        if self._update_check_win is not None:
            try:
                self._update_check_win.destroy()
            except Exception:
                pass
            self._update_check_win = None

    def _close_banner_toast(self) -> None:
        if self._banner_toast_timer:
            try:
                self.after_cancel(self._banner_toast_timer)
            except Exception:
                pass
            self._banner_toast_timer = None
        if self._banner_toast is not None:
            try:
                self._banner_toast.destroy()
            except Exception:
                pass
            self._banner_toast = None
        self._banner_toast_photo = None

    def _show_banner_toast(
        self,
        *,
        banner_file: str,
        title: str,
        detail: str,
        primary_text: str,
        on_primary: Callable[[], None],
        secondary_text: str | None = None,
        on_secondary: Callable[[], None] | None = None,
        fallback_icon: str = "✓",
        auto_close_ms: int | None = 12000,
    ) -> None:
        """Toast в стиле системного уведомления с баннером из assets/image."""
        self._close_banner_toast()

        toast_w, hero_h = 380, 210
        margin = 14
        corner_r = 14

        # Dynamic body height based on actual content
        n_detail_lines = max(1, len(detail.splitlines())) if detail else 1
        _header_h = 48   # APP_NAME + top padding
        _title_h  = 42   # bold title + spacing
        _detail_h = n_detail_lines * 20
        _btn_h    = 58 if secondary_text else 50
        body_h = _header_h + _title_h + _detail_h + _btn_h
        # Enforce comfortable minimums
        body_h = max(body_h, 180 if secondary_text else 150)

        toast_h = hero_h + body_h

        win = tk.Toplevel(self)
        win.overrideredirect(True)
        win.configure(bg="#1a1a1a")
        win.attributes("-topmost", True)
        self._banner_toast = win

        shell = tk.Frame(win, bg="#1a1a1a", bd=0, highlightthickness=0)
        shell.pack(fill=tk.BOTH, expand=True)

        hero = tk.Canvas(shell, width=toast_w, height=hero_h, highlightthickness=0, bd=0, cursor="arrow")
        hero.pack(fill=tk.X)

        banner_path = resource_path("assets", "image", banner_file)
        if banner_path.is_file():
            src = Image.open(banner_path).convert("RGBA")
            fit = ImageOps.fit(src, (toast_w, hero_h), Image.Resampling.LANCZOS)
            self._banner_toast_photo = ImageTk.PhotoImage(fit)
            hero.create_image(0, 0, anchor=tk.NW, image=self._banner_toast_photo)
        else:
            hero.configure(bg=FIG_ACCENT)
            hero.create_text(
                toast_w // 2,
                hero_h // 2,
                text=fallback_icon,
                fill="#ffffff",
                font=("Segoe UI", 48, "bold"),
            )

        def _close(_event: tk.Event | None = None) -> None:
            if on_secondary is not None:
                on_secondary()
            else:
                self._close_banner_toast()

        # ── Modern close button ──────────────────────────────────────
        close_btn = tk.Label(
            hero,
            text="×",
            fg="#c8c8c8",
            bg="#242424",
            font=("Segoe UI", 13, "bold"),
            padx=7,
            pady=2,
            cursor="hand2",
        )
        hero.create_window(toast_w - 10, 10, window=close_btn, anchor=tk.NE)
        close_btn.bind("<Enter>", lambda _e: close_btn.configure(bg="#c0392b", fg="#ffffff"))
        close_btn.bind("<Leave>", lambda _e: close_btn.configure(bg="#242424", fg="#c8c8c8"))
        close_btn.bind("<Button-1>", _close)

        body = tk.Frame(shell, bg="#1a1a1a", width=toast_w)
        body.pack(fill=tk.X)

        head = tk.Frame(body, bg="#1a1a1a")
        head.pack(fill=tk.X, padx=16, pady=(12, 0))
        tk.Label(
            head,
            text=APP_NAME,
            bg="#1a1a1a",
            fg=FIG_TEXT2,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT)

        tk.Label(
            body,
            text=title,
            bg="#1a1a1a",
            fg="#ffffff",
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        ).pack(fill=tk.X, padx=16, pady=(8, 4))

        tk.Label(
            body,
            text=detail,
            bg="#1a1a1a",
            fg=FIG_TEXT2,
            font=("Segoe UI", 10),
            justify=tk.LEFT,
            anchor="w",
            wraplength=toast_w - 32,
        ).pack(fill=tk.X, padx=16)

        btn_row = tk.Frame(body, bg="#1a1a1a")
        btn_row.pack(fill=tk.X, padx=16, pady=(10, 14))

        def _primary(_event: tk.Event | None = None) -> None:
            on_primary()

        def _secondary(_event: tk.Event | None = None) -> None:
            if on_secondary is not None:
                on_secondary()

        def _subtle_btn(
            parent: tk.Frame,
            text: str,
            command: Callable[[], None],
            *,
            accent: bool = False,
        ) -> tk.Label:
            bg = "#2e2e2e" if accent else "#1a1a1a"
            fg = "#e0e0e0" if accent else "#7a7a7a"
            btn = tk.Label(
                parent,
                text=text,
                bg=bg,
                fg=fg,
                font=("Segoe UI", 9),
                padx=12,
                pady=5,
                cursor="hand2",
            )
            hover_bg = "#3a3a3a" if accent else "#242424"
            hover_fg = "#ffffff"

            def _enter(_e: tk.Event) -> None:
                btn.configure(bg=hover_bg, fg=hover_fg)

            def _leave(_e: tk.Event) -> None:
                btn.configure(bg=bg, fg=fg)

            btn.bind("<Button-1>", lambda _e: command())
            btn.bind("<Enter>", _enter)
            btn.bind("<Leave>", _leave)
            return btn

        if secondary_text:
            actions = tk.Frame(btn_row, bg="#1a1a1a")
            actions.pack(anchor="w")
            _subtle_btn(actions, primary_text, _primary, accent=True).pack(side=tk.LEFT, padx=(0, 8))
            _subtle_btn(actions, secondary_text, _secondary).pack(side=tk.LEFT)
        else:
            _subtle_btn(btn_row, primary_text, _primary).pack(anchor="w")

        win.update_idletasks()
        actual_h = shell.winfo_reqheight()
        toast_h = max(toast_h, actual_h)
        x, y = self._toast_workarea_xy(toast_w, toast_h, margin)
        win.geometry(f"{toast_w}x{toast_h}+{x}+{y}")
        self.after(30, lambda: self._apply_toast_round_corners(win, toast_w, toast_h, corner_r))

        if auto_close_ms is not None and secondary_text is None:
            self._banner_toast_timer = self.after(auto_close_ms, self._close_banner_toast)

    def _format_update_brief(self, info: UpdateInfo) -> str:
        lines = [
            f"Версия {info.version}",
            f"Сейчас установлено: {version_string()}",
        ]
        if info.size:
            lines.append(f"Размер: {info.size // (1024 * 1024)} МБ")
        lines.append("После установки приложение перезапустится.")
        return "\n".join(lines)

    def _show_github_auth_toast(self) -> None:
        def _open_settings() -> None:
            self._close_banner_toast()
            ensure_ui_config()
            try:
                if sys.platform == "win32":
                    os.startfile(str(ui_config_path()))  # noqa: S606
                else:
                    subprocess.run(["xdg-open", str(ui_config_path().parent)], check=False)
            except Exception:
                pass

        self._show_banner_toast(
            banner_file="MSG_Vers.png",
            title="Не удалось скачать обновление",
            detail=github_token_missing_message(),
            primary_text="Открыть настройки",
            on_primary=_open_settings,
            secondary_text="Позже",
            on_secondary=self._close_banner_toast,
            fallback_icon="!",
            auto_close_ms=None,
        )

    def _is_github_auth_error(self, err: str) -> bool:
        if github_download_token().strip():
            return False
        low = err.lower()
        return (
            ("токен" in low and "github" in low)
            or ("401" in low and "github" in low)
            or ("403" in low and "лимит" in low)
        )

    def _show_export_success_toast(
        self,
        exported: int,
        active_elapsed: float,
        droplet_processed: int,
        stage_timings: dict[str, float] | None = None,
    ) -> None:
        detail_lines = [
            f"Экспортировано файлов: {exported}",
            f"Рабочее время: {active_elapsed:.1f} сек (без пауз)",
        ]
        if droplet_processed:
            detail_lines.append(f"Через дроплеты: {droplet_processed}")
        if stage_timings:
            detail_lines.extend(_format_stage_timings(stage_timings))
        self._show_banner_toast(
            banner_file="MSG_Good.png",
            title="Кадрирование завершено",
            detail="\n".join(detail_lines),
            primary_text="Отлично",
            on_primary=self._close_banner_toast,
        )

    def _show_update_available_toast(
        self,
        info: UpdateInfo,
        on_install: Callable[[], None],
        on_later: Callable[[], None],
    ) -> None:
        self._show_banner_toast(
            banner_file="MSG_Vers.png",
            title="Доступно обновление",
            detail=self._format_update_brief(info),
            primary_text="Установить",
            on_primary=on_install,
            secondary_text="Позже",
            on_secondary=on_later,
            fallback_icon="↑",
            auto_close_ms=None,
        )

    def _set_export_controls(self, running: bool) -> None:
        self._export_running = running
        self._sync_export_ui()

    def _slider(
        self,
        parent: tk.Frame,
        label: str,
        start: float,
        end: float,
        command,
        fmt: str = "{:.0f}",
        compact: bool = False,
        stacked: bool = False,
        existing_var: tk.Variable | None = None,
        editable: bool = False,
        resolution: float | None = None,
    ) -> tk.DoubleVar:
        """Canvas slider — thin track, accent fill, round thumb.
        compact=True → smaller (used for colour-correction row).
        stacked=True → full-width row (side drawer).
        existing_var → reuse an existing IntVar/DoubleVar instead of creating a new one.
        editable=True → поле ввода числа справа от подписи.
        """
        TRACK_H  = 2 if compact else 3
        THUMB_R  = 5 if compact else 7
        CANVAS_H = 14 if compact else 20
        FONT_SZ  = 8 if compact else 9
        BG = FIG_PANEL
        fmt_suffix = "K" if fmt.rstrip().endswith("K") else ""

        col = tk.Frame(parent, bg=BG)
        if stacked:
            col.pack(fill=tk.X, padx=12, pady=(0, 8))
        else:
            col.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 12 if compact else 16))

        hdr = tk.Frame(col, bg=BG)
        hdr.pack(fill=tk.X, pady=(0, 1))
        tk.Label(hdr, text=label, bg=BG, fg=FIG_TEXT2,
                 font=("Segoe UI", FONT_SZ)).pack(side=tk.LEFT)
        val_str = tk.StringVar()
        var: tk.Variable = existing_var if existing_var is not None else tk.DoubleVar(value=0.0)
        syncing: dict[str, bool] = {"entry": False}

        def format_value() -> str:
            return fmt.format(var.get())

        val_str.set(format_value())

        if editable:
            value_entry = tk.Entry(
                hdr,
                textvariable=val_str,
                width=7 if fmt_suffix else 5,
                justify="right",
                bg=FIG_INPUT,
                fg=FIG_ACCENT,
                insertbackground=FIG_ACCENT,
                relief="flat",
                highlightthickness=1,
                highlightbackground=FIG_BORDER,
                highlightcolor=FIG_ACCENT,
                font=("Segoe UI", FONT_SZ, "bold"),
            )
            value_entry.pack(side=tk.RIGHT, ipady=1)

            def parse_entry(text: str) -> float | None:
                raw = text.strip().replace(",", ".")
                if not raw:
                    return None
                if fmt_suffix and raw.upper().endswith(fmt_suffix.upper()):
                    raw = raw[: -len(fmt_suffix)].strip()
                try:
                    return float(raw)
                except ValueError:
                    return None

            def commit_entry(_event: tk.Event | None = None) -> None:
                if syncing["entry"]:
                    return
                parsed = parse_entry(val_str.get())
                if parsed is None:
                    val_str.set(format_value())
                    return
                clamped = max(start, min(end, parsed))
                if isinstance(var, tk.IntVar):
                    var.set(int(round(clamped)))
                else:
                    var.set(clamped)
                val_str.set(format_value())
                command()

            value_entry.bind("<Return>", commit_entry)
            value_entry.bind("<FocusOut>", commit_entry)
            value_entry.bind("<FocusIn>", lambda _e: value_entry.after_idle(lambda: value_entry.select_range(0, tk.END)))
        else:
            tk.Label(hdr, textvariable=val_str, bg=BG, fg=FIG_ACCENT,
                     font=("Segoe UI", FONT_SZ, "bold"),
                     width=6 if compact else 7, anchor="e").pack(side=tk.RIGHT)

        c = tk.Canvas(col, height=CANVAS_H, bg=BG,
                      highlightthickness=0, bd=0, cursor="hand2")
        c.pack(fill=tk.X, pady=(1, 3 if compact else 4))

        resolution = resolution if resolution is not None else (0.01 if abs(end - start) <= 10 else 1.0)

        def _redraw(*_: object) -> None:
            w = c.winfo_width()
            if w < 6:
                return
            c.delete("all")
            cy  = CANVAS_H // 2
            r   = THUMB_R
            c.create_rectangle(r, cy - TRACK_H // 2,
                                w - r, cy + TRACK_H // 2 + 1,
                                fill=SL_TRACK, outline="", tags="track")
            ratio = max(0.0, min(1.0, (var.get() - start) / (end - start)))
            tx = r + ratio * (w - 2 * r)
            if tx > r + 1:
                c.create_rectangle(r, cy - TRACK_H // 2,
                                   tx, cy + TRACK_H // 2 + 1,
                                   fill=SL_ACTIVE, outline="", tags="active")
            c.create_oval(tx - r, cy - r, tx + r, cy + r,
                          fill=SL_THUMB, outline=SL_THUMB_BD, width=1, tags="thumb")

        def _val_from_x(x: int) -> float:
            w = c.winfo_width()
            r = THUMB_R
            ratio = max(0.0, min(1.0, (x - r) / max(1, w - 2 * r)))
            raw = start + ratio * (end - start)
            return round(raw / resolution) * resolution

        def _set(x: int) -> None:
            var.set(_val_from_x(x))
            command()

        def _on_scroll(event: tk.Event) -> None:
            step  = resolution * (10 if event.state & 0x1 else 1)
            delta = step if event.delta > 0 else -step
            var.set(max(start, min(end, var.get() + delta)))
            command()

        def _on_var_change(*_: object) -> None:
            syncing["entry"] = True
            val_str.set(format_value())
            syncing["entry"] = False
            c.after_idle(_redraw)

        c.bind("<Configure>",     _redraw)
        c.bind("<ButtonPress-1>", lambda e: _set(e.x))
        c.bind("<B1-Motion>",     lambda e: _set(e.x))
        c.bind("<MouseWheel>",    _on_scroll)
        var.trace_add("write", _on_var_change)

        return var  # type: ignore[return-value]

    def _on_thumb_mousewheel(self, event: tk.Event) -> None:
        if not self.thumb_canvas.winfo_exists():
            return
        self.thumb_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def pick_folder(self) -> None:
        folder = filedialog.askdirectory(title="Выберите папку для добавления")
        if folder:
            self.add_folders([Path(folder)])

    def _enable_drop_target(self) -> None:
        # windnd вызывает callback из потока Windows — только очередь, без Tk.
        if windnd is None:
            return
        try:
            windnd.hook_dropfiles(self, func=self._enqueue_drop_files, force_unicode=True)
            if hasattr(self, "drop_entry"):
                windnd.hook_dropfiles(self.drop_entry, func=self._enqueue_drop_files, force_unicode=True)
        except Exception:
            pass

    @staticmethod
    def _decode_dropped_files(files) -> list[str]:
        dropped: list[str] = []
        for item in files:
            if isinstance(item, bytes):
                try:
                    dropped.append(item.decode("utf-8"))
                except UnicodeDecodeError:
                    dropped.append(item.decode("mbcs", errors="replace"))
            else:
                dropped.append(str(item))
        return [item.strip().strip('"') for item in dropped if item.strip()]

    def _enqueue_drop_files(self, files) -> None:
        try:
            self._drop_queue.put_nowait(list(files))
        except Exception:
            pass

    def _poll_drop_queue(self) -> None:
        try:
            while True:
                raw_files = self._drop_queue.get_nowait()
                dropped = self._decode_dropped_files(raw_files)
                if not dropped:
                    continue
                key = tuple(dropped)
                now = time.monotonic()
                if key == self._last_drop_key and now - self._last_drop_time < 0.35:
                    continue
                self._last_drop_key = key
                self._last_drop_time = now
                self._apply_dropped_files(dropped)
        except queue.Empty:
            pass
        self.after(50, self._poll_drop_queue)

    def _paths_from_dropped(self, dropped: list[str]) -> list[Path]:
        dirs: list[Path] = []
        seen: set[Path] = set()
        for item in dropped:
            path = Path(item)
            if path.is_dir():
                candidate = path.resolve()
            elif path.is_file():
                candidate = path.parent.resolve()
            else:
                continue
            if candidate not in seen:
                seen.add(candidate)
                dirs.append(candidate)
        return dirs

    def _apply_dropped_files(self, dropped: list[str]) -> None:
        paths = self._paths_from_dropped(dropped)
        if not paths:
            folder = self._path_from_input(" ".join(f'"{item}"' for item in dropped))
            if folder is not None:
                paths = [folder.resolve()]
        if not paths:
            return
        close_win = self._drop_close_win
        self._drop_close_win = None
        if close_win is not None and close_win.winfo_exists():
            if self.drop_window is close_win:
                self.drop_window = None
            close_win.destroy()
        self.add_folders(paths)

    def open_drop_window(self) -> None:
        if self.drop_window and self.drop_window.winfo_exists():
            self.drop_window.lift()
            self.drop_window.focus_force()
            return

        win = tk.Toplevel(self)
        win.title("Дроп файлов")
        win.geometry("500x260")
        win.minsize(420, 220)
        win.transient(self)
        win.grab_set()
        win.configure(bg=FIG_BG)
        self._prepare_dialog_window(win)
        self.drop_window = win

        panel = tk.Frame(win, bg=FIG_PANEL,
                         highlightbackground=FIG_ACCENT, highlightthickness=2)
        panel.pack(fill=tk.BOTH, expand=True, padx=16, pady=16)
        label = tk.Label(
            panel,
            text="Перетащите одну или несколько папок\n\nОни добавятся в список слева",
            bg=FIG_PANEL,
            fg=FIG_TEXT,
            font=("Segoe UI", 12),
            justify=tk.CENTER,
        )
        label.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        buttons = tk.Frame(win, bg=FIG_BG)
        buttons.pack(fill=tk.X, padx=16, pady=(0, 12))
        ttk.Button(buttons, text="Выбрать папку…", command=lambda: self._pick_from_drop_window(win)).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Закрыть", command=win.destroy).pack(side=tk.RIGHT)

        def _cleanup() -> None:
            if self.drop_window is win:
                self.drop_window = None
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", _cleanup)

        if windnd is None:
            label.configure(text="windnd не найден.\nИспользуйте кнопку «Выбрать папку...»")
            return

        def on_drop(files) -> None:
            self._drop_close_win = win
            self._enqueue_drop_files(files)

        try:
            windnd.hook_dropfiles(win, func=on_drop, force_unicode=True)
            windnd.hook_dropfiles(panel, func=on_drop, force_unicode=True)
            windnd.hook_dropfiles(label, func=on_drop, force_unicode=True)
        except Exception:
            label.configure(text="Не удалось включить дроп в этом окне.\nИспользуйте кнопку «Выбрать папку...»")

    def _pick_from_drop_window(self, win: tk.Toplevel) -> None:
        folder = filedialog.askdirectory(title="Выберите папку для добавления")
        if not folder:
            return
        if win.winfo_exists():
            win.destroy()
        if self.drop_window is win:
            self.drop_window = None
        self.add_folders([Path(folder)])

    def _path_from_input(self, raw: str) -> Path | None:
        text = raw.strip()
        if not text:
            return None

        candidates: list[str] = []
        try:
            parts = self.tk.splitlist(text)
            candidates.extend([str(part) for part in parts if str(part).strip()])
        except tk.TclError:
            candidates.append(text)

        if not candidates:
            candidates.append(text)

        normalized: list[Path] = []
        for item in candidates:
            cleaned = item.strip().strip('"').strip("{}").strip()
            if not cleaned:
                continue
            normalized.append(Path(cleaned))

        if not normalized:
            return None

        for path in normalized:
            if path.exists():
                return path if path.is_dir() else path.parent

        first = normalized[0]
        return first if first.suffix == "" else first.parent

    def load_from_entry(self) -> None:
        folder = self._path_from_input(self.drop_var.get())
        if folder is None:
            messagebox.showerror(APP_NAME, "Укажите путь к папке или файлу.")
            return
        self.add_folders([folder])

    def _folder_state_keys(self) -> set[Path]:
        return {path.resolve() for path in self.folder_states}

    def _recompute_root_folder(self) -> None:
        if not self.folder_states:
            self.root_folder = None
            self.drop_var.set("Перетащите папки для добавления…")
            return
        paths = [str(path.resolve()) for path in self.folder_states]
        self.root_folder = Path(os.path.commonpath(paths))
        count = len(self.folder_states)
        if count == 1:
            only = next(iter(self.folder_states))
            self.drop_var.set(str(only))
        else:
            self.drop_var.set(f"{count} папок · {self.root_folder}")

    def add_folders(self, inputs: list[Path]) -> None:
        normalized: list[Path] = []
        seen: set[Path] = set()
        for raw in inputs:
            path = raw
            if path.is_file():
                path = path.parent
            if not path.is_dir():
                continue
            key = path.resolve()
            if key not in seen:
                seen.add(key)
                normalized.append(key)
        if not normalized:
            messagebox.showerror(APP_NAME, "Папка не найдена или не выбрана.")
            return

        self.load_token += 1
        token = self.load_token
        self.set_progress(0, "Добавляю папки...")
        threading.Thread(target=self.add_folders_worker, args=(token, normalized), daemon=True).start()

    def add_folders_worker(self, token: int, inputs: list[Path]) -> None:
        start_time = time.monotonic()
        found: list[Path] = []
        seen: set[Path] = set()
        try:
            for index, folder in enumerate(inputs, start=1):
                self.worker_events.put(
                    ("progress", token, index - 1, len(inputs), f"Сканирую {folder.name}", 0.0)
                )
                for source in discover_source_folders(folder):
                    key = source.resolve()
                    if key not in seen:
                        seen.add(key)
                        found.append(source)
            elapsed = time.monotonic() - start_time
            self.worker_events.put(("add_folders_done", token, found, elapsed))
        except Exception as exc:
            self.worker_events.put(("error", token, f"Ошибка добавления папок:\n{exc}"))

    def finish_add_folders(self, token: int, found: list[Path], elapsed: float) -> None:
        if token != self.load_token:
            return
        if not found:
            self.set_progress(self.progress_var.get(), "Папки с исходниками не найдены")
            messagebox.showinfo(APP_NAME, "Папки с исходниками не найдены.")
            return

        existing = self._folder_state_keys()
        added_paths: list[Path] = []
        for source_folder in found:
            key = source_folder.resolve()
            if key in existing:
                continue
            self.folder_states[key] = FolderState(path=source_folder)
            self.folder_states[key].image_count = folder_image_count(source_folder)
            existing.add(key)
            added_paths.append(source_folder)

        self._recompute_root_folder()
        self.render_folder_tree()

        total = len(self.folder_states)
        if added_paths:
            info = f"Добавлено: {len(added_paths)}, всего папок: {total} ({elapsed:.1f} сек)"
            self.set_progress(100, info)
            if self.selected_folder is None or self.selected_folder.resolve() not in self.folder_states:
                self.after(0, lambda p=added_paths[0].resolve(): self.select_folder(p))
            else:
                self.render_thumbnails()
        else:
            self.set_progress(100, f"Все папки уже в списке ({total})")
            messagebox.showinfo(APP_NAME, "Эти папки уже есть в списке.")

    def load_root(self, folder: Path) -> None:
        if folder.is_file():
            folder = folder.parent
        if not folder.exists() or not folder.is_dir():
            messagebox.showerror(APP_NAME, f"Папка не найдена:\n{folder}")
            return

        folder = folder.resolve()
        prev_root = self.root_folder.resolve() if self.root_folder else None
        if prev_root != folder:
            self.folder_states = {}
            self.selected_folder = None
            self.selected_index = 0

        self.load_token += 1
        token = self.load_token
        self.loading_frames = False
        self.pending_folder = None
        self.set_progress(0, "Ищу папки с исходниками...")
        self.root_folder = folder
        self.drop_var.set(str(folder))
        for widget in self._folder_list_inner.winfo_children():
            widget.destroy()
        self._folder_row_widgets.clear()
        self.clear_frames_view("Идет поиск папок...")

        threading.Thread(target=self.discover_worker, args=(token, folder), daemon=True).start()

    def discover_worker(self, token: int, folder: Path) -> None:
        start_time = time.monotonic()
        try:
            found = discover_source_folders(folder)
            elapsed = time.monotonic() - start_time
            self.worker_events.put(("discover_done", token, folder, found, elapsed))
        except Exception as exc:
            self.worker_events.put(("error", token, f"Ошибка поиска папок:\n{exc}"))

    def finish_discovery(self, token: int, folder: Path, found: list[Path], elapsed: float) -> None:
        if token != self.load_token:
            return
        if not found:
            self.set_progress(0, "Папки с исходниками не найдены")
            messagebox.showerror(APP_NAME, "Не найдено папок с исходниками")
            return

        old_states = self.folder_states
        self.folder_states = {}
        for source_folder in found:
            previous = old_states.get(source_folder)
            state = previous if previous else FolderState(path=source_folder)
            if state.image_count is None:
                state.image_count = folder_image_count(source_folder)
            self.folder_states[source_folder] = state

        self.render_folder_tree()
        self.set_progress(100, f"Найдено папок: {len(found)} за {elapsed:.1f} сек.")
        first_folder = found[0]
        self.after(0, lambda: self.select_folder(first_folder))

    def _on_folder_list_wheel(self, event: tk.Event) -> None:
        if not self._folder_list_canvas.winfo_exists():
            return
        x, y = self.winfo_pointerxy()
        widget = self.winfo_containing(x, y)
        if widget is None:
            return
        while widget is not None:
            if widget is self._folder_list_canvas:
                self._folder_scroll_pixels -= event.delta * 0.35
                if self._folder_scroll_timer is None:
                    self._advance_folder_scroll()
                return
            widget = widget.master  # type: ignore[assignment]

    def _advance_folder_scroll(self) -> None:
        self._folder_scroll_timer = None
        canvas = self._folder_list_canvas
        bounds = canvas.bbox("all")
        if not bounds or bounds[3] - bounds[1] <= canvas.winfo_height():
            self._folder_scroll_pixels = 0
            return
        remaining = self._folder_scroll_pixels
        step = remaining if abs(remaining) < 3 else remaining * 0.35
        canvas.yview_moveto(canvas.yview()[0] + step / (bounds[3] - bounds[1]))
        self._folder_scroll_pixels -= step
        if self._folder_scroll_pixels:
            self._folder_scroll_timer = self.after(16, self._advance_folder_scroll)

    def _folder_photo_count(self, folder: Path, state: FolderState) -> int:
        if state.image_count is not None:
            return state.image_count
        return min(8, len(direct_image_files(folder)))

    def _apply_folder_row_bg(self, row: dict, bg: str) -> None:
        row["row"].configure(bg=bg)
        row["bar_frame"].configure(bg=bg)
        row["name_lbl"].configure(bg=bg)
        row["count_lbl"].configure(bg=bg)
        row["status_lbl"].configure(bg=bg)
        row["chk"].configure(bg=bg)

    def _set_folder_row_selected(self, folder: Path | None) -> None:
        target = folder.resolve() if folder else None
        for path, row in self._folder_row_widgets.items():
            bg = FIG_SEL if target is not None and path == target else FIG_BG
            self._apply_folder_row_bg(row, bg)

    def _on_folder_check(self, folder: Path, checked: bool) -> None:
        state = self.folder_states.get(folder.resolve())
        if state:
            state.checked = checked

    def _on_folder_row_click(self, folder: Path, event: tk.Event) -> None:
        widget = event.widget
        if widget is self._folder_row_widgets[folder.resolve()]["chk"]:
            return
        while widget is not None:
            if getattr(widget, "_checked", None) is not None:
                return
            widget = widget.master  # type: ignore[assignment]
        self.select_folder(folder)

    def _show_folder_context_menu(self, folder: Path, event: tk.Event) -> str:
        self.select_folder(folder)
        menu = tk.Menu(self, tearoff=0, bg=FIG_PANEL, fg=FIG_TEXT, activebackground=FIG_PANEL_L)
        detail = self._folder_row_widgets.get(folder.resolve(), {}).get("export_detail")
        if detail:
            menu.add_command(label="Результат экспорта…",
                             command=lambda: messagebox.showinfo(folder.name, detail))
        has_checkpoint = _has_export_checkpoint(folder)
        menu.add_command(
            label="Сбросить checkpoint" if has_checkpoint else "Checkpoint не найден",
            state=tk.NORMAL if has_checkpoint else tk.DISABLED,
            command=lambda f=folder: self._reset_folder_checkpoint(f),
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def _clear_folder_checkpoint_file(self, folder: Path) -> bool:
        output_dir = folder / folder.name
        state_path = _export_state_path(output_dir)
        if not state_path.is_file():
            return False
        state_path.unlink()
        return True

    def _reset_folder_checkpoint(self, folder: Path) -> None:
        try:
            removed = self._clear_folder_checkpoint_file(folder)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Не удалось удалить checkpoint:\n{exc}")
            return
        self._refresh_folder_checkpoint_badge(folder)
        if removed:
            self.set_progress(self.progress_var.get(), f"Checkpoint сброшен: {folder.name}")
        else:
            self.set_progress(self.progress_var.get(), f"Checkpoint не найден: {folder.name}")

    def _reset_all_checkpoints(self) -> None:
        if self._export_running:
            messagebox.showwarning(APP_NAME, "Нельзя сбросить checkpoint во время экспорта.")
            return
        if not self.folder_states:
            messagebox.showinfo(APP_NAME, "Нет папок для сброса checkpoint.")
            return
        folders = [folder for folder in self.folder_states if _has_export_checkpoint(folder)]
        if not folders:
            messagebox.showinfo(APP_NAME, "В текущем корне нет checkpoint.")
            return
        root_name = self.root_folder.name if self.root_folder else "текущего корня"
        confirmed = messagebox.askyesno(
            APP_NAME,
            f"Сбросить checkpoint у {len(folders)} папок в {root_name}?",
        )
        if not confirmed:
            return
        removed = 0
        failed: list[str] = []
        for folder in folders:
            try:
                if self._clear_folder_checkpoint_file(folder):
                    removed += 1
            except OSError:
                failed.append(folder.name)
            self._refresh_folder_checkpoint_badge(folder)
        if failed:
            messagebox.showwarning(
                APP_NAME,
                "Не удалось удалить checkpoint у папок:\n" + "\n".join(failed),
            )
        self.set_progress(self.progress_var.get(), f"Checkpoint сброшен у папок: {removed}")

    def _refresh_folder_checkpoint_badge(self, folder: Path) -> None:
        row = self._folder_row_widgets.get(folder.resolve())
        if not row:
            return
        if self._export_running:
            return
        if is_raw_export_mode(self._export_mode_choice) and _has_export_checkpoint(
            folder, self._export_mode_choice
        ):
            row["status_var"].set("resume")
            row["status_lbl"].configure(fg=FIG_ACCENT)
        else:
            row["status_var"].set("")
            row["status_lbl"].configure(fg=FIG_TEXT2)

    def _create_folder_row(self, folder: Path, state: FolderState) -> None:
        key = folder.resolve()
        bg = FIG_SEL if self.selected_folder and self.selected_folder.resolve() == key else FIG_BG
        row_frame = tk.Frame(self._folder_list_inner, bg=bg, cursor="hand2")
        row_frame.pack(fill=tk.X, pady=1)

        chk = self._make_check(
            row_frame,
            state.checked,
            lambda value, f=key: self._on_folder_check(f, value),
            bg=bg,
            tooltip_text="Галочка включает/исключает папку из экспорта",
        )
        chk.pack(side=tk.LEFT, padx=(2, 4))

        name_lbl = tk.Label(
            row_frame,
            text=folder.name,
            bg=bg,
            fg=FIG_TEXT,
            font=("Segoe UI", 9),
            width=7,
            anchor=tk.W,
        )
        name_lbl.pack(side=tk.LEFT)

        photo_count = self._folder_photo_count(folder, state)
        count_lbl = tk.Label(
            row_frame,
            text=str(photo_count),
            bg=bg,
            fg=FIG_TEXT2,
            font=("Segoe UI", 8),
            width=2,
            anchor=tk.CENTER,
        )
        count_lbl.pack(side=tk.LEFT, padx=(0, 4))

        bar_frame = tk.Frame(row_frame, bg=bg)
        bar_frame.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))

        var = tk.DoubleVar(value=0)
        bar = ttk.Progressbar(
            bar_frame,
            variable=var,
            maximum=100,
            style="ExportQueue.Horizontal.TProgressbar",
        )

        status_var = tk.StringVar(value="")
        status_lbl = tk.Label(
            row_frame,
            textvariable=status_var,
            bg=bg,
            fg=FIG_TEXT2,
            font=("Segoe UI", 8),
            width=9,
            anchor=tk.E,
        )
        status_lbl.pack(side=tk.RIGHT, padx=(0, 2))

        click_targets = (row_frame, name_lbl, count_lbl, bar_frame, status_lbl)
        for target in click_targets:
            target.bind(
                "<Button-1>",
                lambda e, f=key: self._on_folder_row_click(f, e),
            )
            target.bind(
                "<Button-3>",
                lambda e, f=key: self._show_folder_context_menu(f, e),
            )

        self._folder_row_widgets[key] = {
            "row": row_frame,
            "chk": chk,
            "name_lbl": name_lbl,
            "count_lbl": count_lbl,
            "bar_frame": bar_frame,
            "bar": bar,
            "var": var,
            "status_var": status_var,
            "status_lbl": status_lbl,
        }
        self._refresh_folder_checkpoint_badge(folder)

    def render_folder_tree(self) -> None:
        for widget in self._folder_list_inner.winfo_children():
            widget.destroy()
        self._folder_row_widgets.clear()

        if not self.root_folder:
            return

        header = tk.Frame(self._folder_list_inner, bg=FIG_BG)
        header.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            header,
            text=f"📁 {self.root_folder.name}",
            bg=FIG_BG,
            fg=FIG_TEXT,
            font=("Segoe UI", 9, "bold"),
            anchor=tk.W,
        ).pack(side=tk.LEFT)
        n_folders = len(self.folder_states)
        if n_folders:
            tk.Label(
                header,
                text=f"{n_folders} папок",
                bg=FIG_BG,
                fg=FIG_TEXT2,
                font=("Segoe UI", 8),
                anchor=tk.E,
            ).pack(side=tk.RIGHT)

        for folder in sorted(self.folder_states.keys(), key=lambda p: p.name.lower()):
            self._create_folder_row(folder, self.folder_states[folder])

        if self.selected_folder and self.selected_folder.resolve() in self._folder_row_widgets:
            self._set_folder_row_selected(self.selected_folder)

    def select_folder(self, folder: Path) -> None:
        self._save_controls_to_current()
        key = folder.resolve()
        if key not in self.folder_states:
            return
        folder = key
        if self.loading_frames:
            self.pending_folder = folder
            self.set_progress(self.progress_var.get(), f"Дождитесь загрузки. Следующая папка: {folder.name}")
            return
        self.selected_folder = folder
        self._set_folder_row_selected(folder)
        state = self.folder_states[folder]
        if state.frames is None:
            self.start_load_frames(folder)
        else:
            self.selected_index = 0
            self.render_thumbnails()
            self.select_frame(0, save_previous=False)

    def start_load_frames(self, folder: Path) -> None:
        self.load_token += 1
        token = self.load_token
        self.loading_frames = True
        self.pending_folder = None
        self.clear_frames_view(f"Загружаю превью: {folder.name}")
        self.set_progress(0, f"Загружаю превью: {folder.name}")
        threading.Thread(target=self.load_frames_worker, args=(token, folder), daemon=True).start()

    def load_frames_worker(self, token: int, folder: Path) -> None:
        aspect = target_aspect(REFERENCE_DIR)
        profile = load_profile_for(self._load_mode_choice)
        paths = direct_image_files(folder)[:8]
        total = len(paths)
        start_time = time.monotonic()

        def on_progress(done: int, count: int, path: Path) -> None:
            elapsed = time.monotonic() - start_time
            eta = (elapsed / (done - 1) * (count - done + 1)) if done > 1 else 0.0
            self.worker_events.put(("progress", token, done - 1, count, f"Открываю {path.name}", eta))

        loaded = load_preview_images(paths, profile, on_progress=on_progress if total else None)
        loaded_paths = {path for path, _ in loaded}
        for path in paths:
            if path not in loaded_paths:
                self.worker_events.put(("warning", token, f"Не удалось открыть {path.name}"))

        if profile.lazy_crop:
            self.worker_events.put(("progress", token, total, total, "Готовлю превью кадров", 0.0))
        else:
            self.worker_events.put(("progress", token, total, total, "Определяю порядок кадров по search-эталонам", 0.0))
        frames = build_frame_states(loaded, aspect, profile)

        elapsed = time.monotonic() - start_time
        self.worker_events.put(("frames_done", token, folder, frames, elapsed, profile.lazy_crop))

    def finish_frames(self, token: int, folder: Path, frames: list[FrameState], elapsed: float, lazy_crop: bool = False) -> None:
        if token != self.load_token or folder not in self.folder_states:
            return
        self.loading_frames = False
        folder_state = self.folder_states[folder]
        folder_state.frames = frames
        folder_state.image_count = len(frames)
        self.selected_index = 0
        self.render_thumbnails()
        self.select_frame(0, save_previous=False)
        mode_label = LOAD_MODE_LABELS.get(self._load_mode_choice, self._load_mode_choice)
        missing = missing_frame_numbers(state.frame for state in frames)
        progress = f"Загружено кадров: {len(frames)} за {elapsed:.1f} сек ({mode_label})"
        if missing:
            progress += f" · нет кадров: {_format_missing_frames(missing)}"
        self.set_progress(100, progress)
        if lazy_crop:
            threading.Thread(target=self._crop_frames_worker, args=(token, folder), daemon=True).start()
        if self.pending_folder and self.pending_folder != folder:
            pending = self.pending_folder
            self.pending_folder = None
            self.after(50, lambda: self.select_folder(pending))

    def _crop_frames_worker(self, token: int, folder: Path) -> None:
        try:
            aspect = target_aspect(REFERENCE_DIR)
            folder_state = self.folder_states.get(folder)
            if not folder_state or not folder_state.frames:
                return
            for frame in folder_state.frames:
                if token != self.load_token:
                    return
                if frame.crop_pending:
                    ensure_frame_crop(frame, aspect)
            self.worker_events.put(("crops_done", token, folder))
        except Exception as exc:
            self.worker_events.put(("warning", token, f"Ошибка автокадра:\n{exc}"))

    def load_frames_for_folder(self, folder: Path) -> list[FrameState]:
        state = self.folder_states[folder]
        if state.frames is not None:
            return state.frames

        aspect = target_aspect(REFERENCE_DIR)
        profile = load_profile_for(self._load_mode_choice)
        paths = direct_image_files(folder)[:8]
        loaded = load_preview_images(paths, profile)
        frames = build_frame_states(loaded, aspect, profile)
        state.frames = frames
        state.image_count = len(frames)
        if profile.lazy_crop:
            for frame in frames:
                ensure_frame_crop(frame, aspect)
        return frames

    def clear_frames_view(self, message: str) -> None:
        for child in self.thumbs.winfo_children():
            child.destroy()
        self.thumb_photos = []
        self.thumb_cards = []
        self.thumb_badges = []
        self._thumb_drag = None
        self._thumb_drop_index = None
        self._thumb_swap_from = None
        if self._thumb_reorder_busy:
            self._stop_thumb_reorder_progress()
        self.info_var.set(message)
        self.preview.delete("all")

    def current_frames(self) -> list[FrameState]:
        if not self.selected_folder:
            return []
        return self.folder_states[self.selected_folder].frames or []

    def _highlight_selected_thumb(self) -> None:
        for i, btn in enumerate(self.thumb_btns):
            if not btn.winfo_exists():
                continue
            if i == self.selected_index:
                btn.configure(highlightbackground=FIG_ACCENT, highlightthickness=2, bd=0)
            else:
                btn.configure(highlightbackground=FIG_BORDER, highlightthickness=1, bd=0)
        for i, badge in enumerate(getattr(self, "thumb_badges", [])):
            if not badge.winfo_exists():
                continue
            badge.configure(bg=FIG_ACCENT if i == self.selected_index else FIG_BTN)

    def _frame_picker_items(self, index: int) -> list[dict[str, object]]:
        frames = self.current_frames()
        if not (0 <= index < len(frames)):
            return []
        current = frames[index]
        items: list[dict[str, object]] = []
        for frame_num in ALL_FRAME_NUMBERS:
            occupant_index: int | None = None
            for i, state in enumerate(frames):
                if state.frame == frame_num:
                    occupant_index = i
                    break
            if frame_num == current.frame:
                label = f"  {int(frame_num)}   текущий"
            elif occupant_index is not None:
                name = frames[occupant_index].path.name
                if len(name) > 14:
                    name = name[:11] + "…"
                label = f"  {int(frame_num)}   {name}"
            else:
                label = f"  {int(frame_num)}   —"
            items.append({
                "label": label,
                "command": lambda frame=frame_num, idx=index: self._assign_frame_manually(idx, frame),
            })
        return items

    def _show_frame_picker(self, index: int, anchor: tk.Widget) -> str:
        items = self._frame_picker_items(index)
        if not items:
            return "break"
        self._show_custom_menu(anchor, items)
        return "break"

    def _assign_frame_manually(self, index: int, new_frame: str) -> None:
        frames = self.current_frames()
        if not (0 <= index < len(frames)):
            return
        if frames[index].frame == new_frame:
            return

        self._save_controls_to_current()
        aspect = target_aspect(REFERENCE_DIR)
        other_index = assign_frame_to_index(frames, index, new_frame, aspect)
        if other_index is None and frames[index].frame != new_frame:
            return

        affected = {index}
        if other_index is not None:
            affected.add(other_index)

        for i in affected:
            self._refresh_thumb_card(i, refresh_image=True)

        if self.selected_index in affected:
            self.select_frame(self.selected_index, save_previous=False)
        else:
            self._highlight_selected_thumb()

        missing = missing_frame_numbers(state.frame for state in frames)
        folder_name = self.selected_folder.name if self.selected_folder else ""
        suffix = f" ({folder_name})" if folder_name else ""
        old_text = self.progress_label.get()
        base = old_text.split(" · нет кадров:")[0].split(" · ")[0]
        progress = f"{base}{suffix}: кадр {int(new_frame):02d}"
        if missing:
            progress += f" · нет кадров: {_format_missing_frames(missing)}"
        self.set_progress(self.progress_var.get(), progress)

    def _make_frame_badge(self, parent: tk.Widget, index: int, state: FrameState) -> tk.Label:
        is_selected = index == self.selected_index
        badge = tk.Label(
            parent,
            text=frame_badge_text(state),
            bg=FIG_ACCENT if is_selected else FIG_BTN,
            fg="#ffffff",
            font=("Segoe UI", 8, "bold"),
            padx=4,
            pady=1,
            cursor="hand2",
        )
        badge._autoraw_frame_badge = True  # type: ignore[attr-defined]
        badge.bind("<Button-1>", lambda _e, i=index, b=badge: self._show_frame_picker(i, b))
        badge.bind("<Enter>", lambda _e, b=badge: b.configure(bg=FIG_ACCENT))
        badge.bind(
            "<Leave>",
            lambda _e, b=badge, i=index: b.configure(
                bg=FIG_ACCENT if i == self.selected_index else FIG_BTN
            ),
        )
        return badge

    _THUMB_DRAG_THRESHOLD = 10

    def _thumb_index_at_root(self, x_root: int, y_root: int) -> int | None:
        for index, card in enumerate(self.thumb_cards):
            if not card.winfo_exists():
                continue
            cx = card.winfo_rootx()
            cy = card.winfo_rooty()
            cw = max(card.winfo_width(), 1)
            ch = max(card.winfo_height(), 1)
            if cx <= x_root < cx + cw and cy <= y_root < cy + ch:
                return index
        return None

    _THUMB_SWAP_COLOR = "#3ecf8e"

    def _set_thumb_drop_highlight(self, index: int | None, *, from_index: int | None = None) -> None:
        if self._thumb_drop_index == index and self._thumb_swap_from == from_index:
            return
        if self._thumb_drop_index is not None and 0 <= self._thumb_drop_index < len(self.thumb_cards):
            prev = self.thumb_cards[self._thumb_drop_index]
            if prev.winfo_exists():
                prev.configure(highlightbackground=FIG_BORDER, highlightthickness=1)
        self._thumb_drop_index = index
        self._thumb_swap_from = from_index
        if index is not None and 0 <= index < len(self.thumb_cards):
            card = self.thumb_cards[index]
            if card.winfo_exists():
                if from_index is not None and index != from_index:
                    card.configure(highlightbackground=self._THUMB_SWAP_COLOR, highlightthickness=3)
                else:
                    card.configure(highlightbackground=FIG_ACCENT, highlightthickness=2)

    def _bind_thumb_drag(self, widget: tk.Misc, index: int) -> None:
        widget.bind("<ButtonPress-1>", lambda e, i=index: self._thumb_drag_press(e, i), add="+")
        widget.bind("<B1-Motion>", self._thumb_drag_motion, add="+")
        widget.bind("<ButtonRelease-1>", self._thumb_drag_release, add="+")

    def _thumb_drag_press(self, event: tk.Event, index: int) -> None:
        if self._thumb_reorder_busy:
            return
        widget = event.widget
        while widget is not None:
            if getattr(widget, "_autoraw_frame_badge", False):
                return
            widget = widget.master  # type: ignore[assignment]
        self._thumb_drag = {
            "index": index,
            "start_x": event.x_root,
            "start_y": event.y_root,
            "dragging": False,
        }

    def _thumb_drag_motion(self, event: tk.Event) -> None:
        drag = self._thumb_drag
        if not drag:
            return
        if not drag["dragging"]:
            dx = abs(event.x_root - int(drag["start_x"]))
            dy = abs(event.y_root - int(drag["start_y"]))
            if dx + dy < self._THUMB_DRAG_THRESHOLD:
                return
            drag["dragging"] = True
            self.configure(cursor="hand2")
        from_index = int(drag["index"])
        drop_index = self._thumb_index_at_root(event.x_root, event.y_root)
        self._set_thumb_drop_highlight(drop_index, from_index=from_index)
        if drop_index is not None and drop_index != from_index:
            frames = self.current_frames()
            if frames and 0 <= from_index < len(frames) and 0 <= drop_index < len(frames):
                slot_a = frames[from_index].frame
                slot_b = frames[drop_index].frame
            else:
                slot_a = f"{from_index + 1:02d}"
                slot_b = f"{drop_index + 1:02d}"
            self.progress_label.set(f"↔ Поменять {slot_a} и {slot_b} местами")

    def _thumb_drag_release(self, event: tk.Event) -> None:
        drag = self._thumb_drag
        self._thumb_drag = None
        self.configure(cursor="")
        self._set_thumb_drop_highlight(None)
        if not drag:
            return
        from_index = int(drag["index"])
        if drag["dragging"]:
            to_index = self._thumb_index_at_root(event.x_root, event.y_root)
            if to_index is None:
                to_index = from_index
            self._reorder_frames(from_index, to_index)
            return
        self.select_frame(from_index)

    def _flash_thumb_cards(self, indices: list[int], color: str) -> None:
        for index in indices:
            if 0 <= index < len(self.thumb_cards):
                card = self.thumb_cards[index]
                if card.winfo_exists():
                    card.configure(highlightbackground=color, highlightthickness=3)

        def _reset() -> None:
            for index in indices:
                if 0 <= index < len(self.thumb_cards):
                    card = self.thumb_cards[index]
                    if card.winfo_exists():
                        card.configure(highlightbackground=FIG_BORDER, highlightthickness=1)
            self._highlight_selected_thumb()

        self.after(450, _reset)

    def _refresh_thumb_card(self, index: int, *, refresh_image: bool = True) -> None:
        """Update one thumbnail card in-place (badge, filename, optional image)."""
        frames = self.current_frames()
        if not frames or not (0 <= index < len(frames)):
            return
        if index >= len(self.thumb_cards):
            return
        state = frames[index]
        card = self.thumb_cards[index]
        if not card.winfo_exists():
            return

        children = card.winfo_children()
        if children:
            badge_row = children[0]
            badge_children = badge_row.winfo_children()
            if badge_children:
                frame_lbl = badge_children[0]
                if isinstance(frame_lbl, tk.Label):
                    frame_lbl.configure(
                        text=frame_badge_text(state),
                        bg=FIG_ACCENT if index == self.selected_index else FIG_BTN,
                    )

        if refresh_image:
            self._refresh_single_thumb(index)

        if len(children) >= 3:
            name_lbl = children[-1]
            if isinstance(name_lbl, tk.Label):
                short_name = state.path.name
                if len(short_name) > 16:
                    short_name = short_name[:13] + "…"
                name_lbl.configure(text=short_name)

    def _start_thumb_reorder_progress(self, slot_a: str, slot_b: str) -> None:
        folder_name = self.selected_folder.name if self.selected_folder else ""
        suffix = f" ({folder_name})" if folder_name else ""
        self._thumb_reorder_busy = True
        self.progress_bar.configure(mode="indeterminate")
        self.progress_bar.start(12)
        self.set_progress(0, f"Меняем местами {slot_a} ↔ {slot_b}{suffix}…")

    def _stop_thumb_reorder_progress(self) -> None:
        self._thumb_reorder_busy = False
        self.progress_bar.stop()
        self.progress_bar.configure(mode="determinate")

    def _swap_frames_worker(
        self,
        token: int,
        folder: Path | None,
        from_index: int,
        to_index: int,
    ) -> None:
        try:
            if folder is None or folder not in self.folder_states:
                self.worker_events.put(("swap_done", token, folder, from_index, to_index, False))
                return
            frames = self.folder_states[folder].frames
            if not frames:
                self.worker_events.put(("swap_done", token, folder, from_index, to_index, False))
                return
            self.worker_events.put(("swap_done", token, folder, from_index, to_index, True))
        except Exception as exc:
            self.worker_events.put(("swap_error", token, str(exc)))

    def _finish_swap_frames(
        self,
        token: int,
        folder: Path | None,
        from_index: int,
        to_index: int,
        *,
        ok: bool,
    ) -> None:
        if token != self._thumb_reorder_token:
            return
        self._stop_thumb_reorder_progress()
        frames = self.folder_states[folder].frames if folder and folder in self.folder_states else []
        if frames and 0 <= from_index < len(frames) and 0 <= to_index < len(frames):
            slot_a = frames[from_index].frame
            slot_b = frames[to_index].frame
        else:
            slot_a = f"{from_index + 1:02d}"
            slot_b = f"{to_index + 1:02d}"
        folder_name = folder.name if folder else ""
        suffix = f" ({folder_name})" if folder_name else ""

        if not ok:
            self.set_progress(self.progress_var.get(), f"Не удалось поменять {slot_a} ↔ {slot_b}{suffix}")
            return

        if folder == self.selected_folder:
            for i in range(len(frames)):
                self._refresh_thumb_card(i, refresh_image=True)
            self.select_frame(self.selected_index, save_previous=False)
            self._flash_thumb_cards([from_index, to_index], self._THUMB_SWAP_COLOR)

        self.set_progress(100, f"Порядок обновлён ({slot_a} ↔ {slot_b}){suffix}")

    def _reorder_frames(self, from_index: int, to_index: int) -> None:
        """Swap two frame slots (not insert/shift)."""
        frames = self.current_frames()
        if not frames or not (0 <= from_index < len(frames)):
            return
        to_index = max(0, min(to_index, len(frames) - 1))
        if from_index == to_index:
            self.select_frame(from_index)
            return
        if self._thumb_reorder_busy:
            return

        self._save_controls_to_current()
        slot_a = frames[from_index].frame
        slot_b = frames[to_index].frame

        frames[from_index], frames[to_index] = frames[to_index], frames[from_index]

        aspect = target_aspect(REFERENCE_DIR)
        apply_frame_numbers_by_order(frames, aspect)

        if self.selected_folder:
            self.folder_states[self.selected_folder].frames = frames

        if self.selected_index == from_index:
            self.selected_index = to_index
        elif self.selected_index == to_index:
            self.selected_index = from_index

        for i in range(len(frames)):
            self._refresh_thumb_card(i, refresh_image=True)
        self.select_frame(self.selected_index, save_previous=False)
        self._highlight_selected_thumb()
        self._flash_thumb_cards([from_index, to_index], self._THUMB_SWAP_COLOR)

        self._thumb_reorder_token += 1
        token = self._thumb_reorder_token
        folder = self.selected_folder
        self._start_thumb_reorder_progress(slot_a, slot_b)
        threading.Thread(
            target=self._swap_frames_worker,
            args=(token, folder, from_index, to_index),
            daemon=True,
        ).start()

    def _refresh_single_thumb(self, index: int) -> None:
        """Re-render one thumbnail in-place without rebuilding the whole panel."""
        frames = self.current_frames()
        if not frames or not (0 <= index < len(frames)):
            return
        if not hasattr(self, "thumb_btns") or index >= len(self.thumb_btns):
            return
        btn = self.thumb_btns[index]
        if not btn.winfo_exists():
            return

        state = frames[index]
        state.thumb_cache = None  # force re-render
        thumb = render_frame(state, THUMB_SIZE)
        if self.use_colorcor_var.get():
            thumb = apply_frame_colorcor(thumb, state)
        state.thumb_cache = thumb
        photo = ImageTk.PhotoImage(thumb)
        btn.configure(image=photo)
        # Keep strong reference so GC doesn't collect it
        btn.image = photo  # type: ignore[attr-defined]
        if hasattr(self, "thumb_photos") and index < len(self.thumb_photos):
            self.thumb_photos[index] = photo

    def render_thumbnails(self) -> None:
        for child in self.thumbs.winfo_children():
            child.destroy()

        self.thumb_photos = []
        self.thumb_btns = []
        self.thumb_cards = []
        self.thumb_badges = []

        self.thumbs.grid_columnconfigure(0, weight=1, uniform="thumb")
        self.thumbs.grid_columnconfigure(1, weight=1, uniform="thumb")

        card_w = THUMB_SIZE[0]

        for index, state in enumerate(self.current_frames()):
            is_selected = (index == self.selected_index)

            card = tk.Frame(self.thumbs, bg=FIG_SURFACE, width=card_w, cursor="hand2")
            card.grid(row=index // 2, column=index % 2, padx=4, pady=5, sticky="n")
            card.configure(highlightthickness=1, highlightbackground=FIG_BORDER)
            self.thumb_cards.append(card)

            badge_row = tk.Frame(card, bg=FIG_SURFACE)
            badge_row.pack(fill=tk.X, pady=(0, 2))
            frame_badge = self._make_frame_badge(badge_row, index, state)
            frame_badge.pack(side=tk.LEFT)
            self.thumb_badges.append(frame_badge)
            chk = self._make_check(
                badge_row,
                state.checked,
                lambda value, i=index: self.toggle_frame(i, value),
                bg=FIG_SURFACE,
                tooltip_text="Галочка включает/исключает кадр из экспорта",
            )
            chk.pack(side=tk.RIGHT, padx=(0, 2))
            chk.bind("<MouseWheel>", self._on_thumb_mousewheel)

            if state.thumb_cache is None:
                thumb = render_frame(state, THUMB_SIZE)
                if self.use_colorcor_var.get():
                    state.thumb_cache = apply_frame_colorcor(thumb, state)
                else:
                    state.thumb_cache = thumb
            photo = ImageTk.PhotoImage(state.thumb_cache)
            self.thumb_photos.append(photo)

            btn = tk.Label(
                card, image=photo, bg=FIG_SURFACE, cursor="hand2",
                highlightbackground=FIG_ACCENT if is_selected else FIG_BORDER,
                highlightthickness=2 if is_selected else 1,
            )
            btn.pack()
            self.thumb_btns.append(btn)
            self._bind_thumb_drag(card, index)
            self._bind_thumb_drag(btn, index)
            btn.bind("<Enter>", lambda _e, b=btn, i=index: (
                b.configure(highlightbackground=FIG_ACCENT, highlightthickness=2)
                if i != self.selected_index else None
            ))
            btn.bind("<Leave>", lambda _e, b=btn, i=index: (
                b.configure(highlightbackground=FIG_BORDER, highlightthickness=1)
                if i != self.selected_index else None
            ))

            # filename below thumb
            short_name = state.path.name
            if len(short_name) > 16:
                short_name = short_name[:13] + "…"
            name_lbl = tk.Label(card, text=short_name, bg=FIG_SURFACE, fg=FIG_TEXT2,
                                font=("Segoe UI", 8), width=18, anchor="w")
            name_lbl.pack(anchor="w", pady=(2, 0))
            self._bind_thumb_drag(name_lbl, index)
            for widget in (card, badge_row, btn, name_lbl):
                widget.bind("<MouseWheel>", self._on_thumb_mousewheel)

        if hasattr(self, "thumb_canvas"):
            self.thumb_canvas.update_idletasks()
            self.thumb_canvas.configure(scrollregion=self.thumb_canvas.bbox("all"))
            self.thumb_canvas.yview_moveto(0)

    def toggle_frame(self, index: int, checked: bool) -> None:
        frames = self.current_frames()
        if 0 <= index < len(frames):
            frames[index].checked = checked

    def _coerce_int(self, var: tk.IntVar, fallback: int, min_value: int, max_value: int) -> int:
        try:
            value = int(var.get())
        except Exception:
            value = fallback
        value = max(min_value, min(max_value, value))
        var.set(value)
        return value

    def _read_colorcor_vars(self, state: FrameState) -> None:
        state.profile = self.profile_var.get() or STANDARD_PROFILE
        state.exposure = self._coerce_int(self.exposure_var, STANDARD_EXPOSURE, -30, 30)
        state.contrast = self._coerce_int(self.contrast_var, STANDARD_CONTRAST, -100, 100)
        state.shadows = self._coerce_int(self.shadows_var, STANDARD_SHADOWS, -100, 100)
        state.highlights = self._coerce_int(self.highlights_var, STANDARD_HIGHLIGHTS, -100, 100)
        state.blacks = self._coerce_int(self.blacks_var, STANDARD_BLACKS, -100, 100)
        state.saturation = self._coerce_int(self.saturation_var, STANDARD_SATURATION, -100, 100)
        state.temperature = self._coerce_int(self.temperature_var, STANDARD_TEMPERATURE, 2000, 10000)
        state.tint = self._coerce_int(self.tint_var, STANDARD_TINT, -100, 100)

    def _write_colorcor_vars(self, state: FrameState) -> None:
        self.profile_var.set(state.profile)
        self.exposure_var.set(state.exposure)
        self.contrast_var.set(state.contrast)
        self.shadows_var.set(state.shadows)
        self.highlights_var.set(state.highlights)
        self.blacks_var.set(state.blacks)
        self.saturation_var.set(state.saturation)
        self.temperature_var.set(state.temperature)
        self.tint_var.set(state.tint)

    def _save_controls_to_current(self) -> None:
        if self._updating_controls:
            return
        state = self.current()
        if not state:
            return
        state.offset_x = self.offset_x.get()
        state.offset_y = self.offset_y.get()
        state.zoom = max(ZOOM_MIN, min(ZOOM_MAX, self.zoom.get() or 1.0))
        state.rotation = self.rotation.get()
        self._read_colorcor_vars(state)
        persist_frame_layout(state)

    def select_frame(self, index: int, *, save_previous: bool = True) -> None:
        prev_index = self.selected_index
        if save_previous:
            self._save_controls_to_current()
            # Update the thumbnail we're leaving so it reflects any edits
            if prev_index != index:
                self.after_idle(lambda i=prev_index: self._refresh_single_thumb(i))
        frames = self.current_frames()
        if not frames:
            self.info_var.set("В выбранной папке нет кадров")
            self.preview.delete("all")
            return

        self.selected_index = max(0, min(index, len(frames) - 1))
        state = frames[self.selected_index]
        ensure_frame_crop(state, target_aspect(REFERENCE_DIR))
        zoom_floor = min_zoom_for_crop(state.crop_box, state.image.size, CANVAS_SIZE)
        if state.zoom < zoom_floor:
            state.zoom = zoom_floor
            persist_frame_layout(state)
        self._updating_controls = True
        self.offset_x.set(state.offset_x)
        self.offset_y.set(state.offset_y)
        self.zoom.set(state.zoom)
        self.rotation.set(state.rotation)
        self._write_colorcor_vars(state)
        self._updating_controls = False
        folder_text = self.selected_folder.name if self.selected_folder else ""
        match_text = ""
        if state.match_score is not None:
            confidence = max(0, min(99, int(round((1.0 - state.match_score) * 100))))
            match_text = f" · авто {confidence}%"
        missing = missing_frame_numbers(item.frame for item in frames)
        missing_text = ""
        if missing:
            missing_text = f"\n⚠  Нет кадров: {_format_missing_frames(missing)}"
        self.info_var.set(
            f"📁  {folder_text}\n"
            f"🖼  {state.frame}{match_text} — {state.path.name}{missing_text}\n"
            f"⌨  Стрелки / колесо · Пробел+ЛКМ — сдвиг зоны · Ctrl+колесо — {int(self.preview_workspace_scale * 100)}%"
        )
        self.preview.focus_set()
        self._highlight_selected_thumb()
        self.render_preview()
        self._auto_load_etalon()

    def current(self) -> FrameState | None:
        frames = self.current_frames()
        if not frames:
            return None
        return frames[self.selected_index]

    def update_current(self) -> None:
        if self._updating_controls:
            return
        state = self.current()
        if not state:
            return
        self._save_controls_to_current()
        state.thumb_cache = None
        self.render_preview()

    def _preview_display_size(self) -> tuple[int, int]:
        scale = self.preview_workspace_scale
        return (
            max(1, int(PREVIEW_SIZE[0] * scale)),
            max(1, int(PREVIEW_SIZE[1] * scale)),
        )

    def render_preview(self) -> None:
        state = self.current()
        if not state:
            return

        display_size = self._preview_display_size()
        img = render_frame(state, display_size)
        if self.use_colorcor_var.get():
            img = apply_frame_colorcor(img, state)
        self.preview_photo = ImageTk.PhotoImage(img)
        self.preview.delete("all")
        self.preview.create_image(0, 0, image=self.preview_photo, anchor=tk.NW)
        self.preview.configure(scrollregion=(0, 0, display_size[0], display_size[1]))
        self.draw_guides(state.frame)

    def on_colorcor_toggle(self) -> None:
        self._sync_colorcor_switch()
        for folder_state in self.folder_states.values():
            if not folder_state.frames:
                continue
            for st in folder_state.frames:
                st.thumb_cache = None
        self.render_thumbnails()
        self.render_preview()

    def save_color_settings(self) -> None:
        self.update_current()
        current = self.current()
        if not current:
            self.set_progress(self.progress_var.get(), "Нет выбранного кадра для сохранения настроек")
            return
        self._read_colorcor_vars(current)
        current.thumb_cache = None
        self.render_thumbnails()
        self.render_preview()
        self.set_progress(self.progress_var.get(), "Настройки цветокора сохранены для текущего кадра")

    def reset_color_settings(self) -> None:
        self._updating_controls = True
        self.profile_var.set(STANDARD_PROFILE)
        self.exposure_var.set(STANDARD_EXPOSURE)
        self.contrast_var.set(STANDARD_CONTRAST)
        self.shadows_var.set(STANDARD_SHADOWS)
        self.highlights_var.set(STANDARD_HIGHLIGHTS)
        self.blacks_var.set(STANDARD_BLACKS)
        self.saturation_var.set(STANDARD_SATURATION)
        self.temperature_var.set(STANDARD_TEMPERATURE)
        self.tint_var.set(STANDARD_TINT)
        self._updating_controls = False
        self.update_current()
        self.render_thumbnails()
        self.render_preview()
        self.set_progress(self.progress_var.get(), "Настройки цветокора сброшены")

    def apply_look_to_folder(self) -> None:
        self.update_current()
        current = self.current()
        frames = self.current_frames()
        if not current or not frames:
            return
        for state in frames:
            state.profile = current.profile
            state.exposure = current.exposure
            state.contrast = current.contrast
            state.shadows = current.shadows
            state.highlights = current.highlights
            state.blacks = current.blacks
            state.saturation = current.saturation
            state.temperature = current.temperature
            state.tint = current.tint
            state.thumb_cache = None
        self.render_thumbnails()
        self.render_preview()

    def draw_guides(self, frame: str) -> None:
        rule = LAYOUT_RULES.get(frame)
        if not rule or rule.manual_only:
            return

        display_w, display_h = self._preview_display_size()
        sx = display_w / CANVAS_SIZE[0]
        sy = display_h / CANVAS_SIZE[1]
        blue = "#008cff"

        if rule.x_px is not None and rule.mode == "width":
            left = rule.x_px * sx
            right = (rule.x_px + rule.target_px) * sx
            self.preview.create_line(left, 0, left, display_h, fill=blue, width=2)
            self.preview.create_line(right, 0, right, display_h, fill=blue, width=2)

        if rule.y_top_px is not None:
            y = rule.y_top_px * sy
            self.preview.create_line(0, y, display_w, y, fill=blue, width=2)

        if rule.y_bottom_px is not None:
            y = (CANVAS_SIZE[1] - rule.y_bottom_px) * sy
            self.preview.create_line(0, y, display_w, y, fill=blue, width=2)

        if frame == "06":
            cx = display_w / 2.0
            cy = display_h / 2.0
            half = 12.0 * min(sx, sy)
            red = "#ff0000"
            self.preview.create_line(cx - half, cy, cx + half, cy, fill=red, width=2)
            self.preview.create_line(cx, cy - half, cx, cy + half, fill=red, width=2)

    # ── hotkeys dialog ───────────────────────────────────────────────
    # ── image extensions for reference scanning ───────────────────────
    _IMG_EXTS: frozenset[str] = frozenset(
        {".jpg", ".jpeg", ".png", ".tiff", ".tif", ".bmp", ".webp"}
    )

    def _etalon_path_for_frame(self, frame: str) -> Path | None:
        """Pick reference/Sneakers/original/etalon/N.jpg for frame number."""
        etalon_dir = ETALON_REFERENCE_DIR
        if not etalon_dir.is_dir() or not frame.isdigit():
            return None

        n = int(frame)
        stems = {str(n), f"{n:02d}"}
        matches: list[Path] = []
        for path in etalon_dir.iterdir():
            if not path.is_file() or path.suffix.lower() not in self._IMG_EXTS:
                continue
            stem = path.stem
            if stem in stems or (stem.isdigit() and int(stem) == n):
                matches.append(path)

        if not matches:
            return None
        return sorted(matches, key=lambda p: (len(p.stem), p.name.lower()))[0]

    def _auto_load_etalon(self) -> None:
        """Show the numbered sample for the current frame from reference/Sneakers/original/etalon/."""
        state = self.current()
        if state is None:
            self._display_etalon(None)
            return

        path = self._etalon_path_for_frame(state.frame)
        if path is not None:
            self._display_etalon(str(path))
            return

        etalon_dir = ETALON_REFERENCE_DIR
        if etalon_dir.is_dir():
            images = sorted(
                f for f in etalon_dir.iterdir()
                if f.is_file() and f.suffix.lower() in self._IMG_EXTS
            )
            if images:
                idx = min(self.selected_index, len(images) - 1)
                self._display_etalon(str(images[idx]))
                return

        self._display_etalon(None, hint=str(etalon_dir))

    # ══════════════════════════════════════════════════════════════
    #  System status bar
    # ══════════════════════════════════════════════════════════════

    @staticmethod
    def _sys_color(pct: float) -> str:
        if pct < 40: return "#22c55e"
        if pct < 65: return "#eab308"
        if pct < 80: return "#f97316"
        return "#ef4444"

    @staticmethod
    def _temp_color(deg: float, *, gpu: bool = False) -> str:
        warn  = 75 if gpu else 65
        crit  = 90 if gpu else 80
        if deg < warn:  return "#22c55e"
        if deg < crit:  return "#f97316"
        return "#ef4444"

    @staticmethod
    def _check_net_ms() -> float | None:
        """TCP connect to well-known hosts on port 80; return round-trip ms or None."""
        targets = [
            ("8.8.8.8",      80),   # Google DNS via HTTP port
            ("1.1.1.1",      80),   # Cloudflare
            ("www.google.com", 80),
        ]
        for host, port in targets:
            try:
                t0 = time.perf_counter()
                with socket.create_connection((host, port), timeout=2.0):
                    pass
                return (time.perf_counter() - t0) * 1000
            except OSError:
                continue
        return None

    @staticmethod
    def _net_bars_info(ms: float | None) -> tuple[int, str]:
        if ms is None:  return 0, "#6b7280"
        if ms < 50:     return 5, "#22c55e"
        if ms < 100:    return 4, "#84cc16"
        if ms < 200:    return 3, "#eab308"
        if ms < 500:    return 2, "#f97316"
        return 1, "#ef4444"

    def _build_sysbar(self, parent: tk.Frame) -> None:
        """Populate the system status bar widgets."""
        def _sep(side: str = tk.LEFT) -> None:
            tk.Label(parent, text="│", bg=FIG_PANEL, fg=FIG_BORDER,
                     font=("Segoe UI", 9)).pack(side=side, padx=4)

        # ── Version (right) ────────────────────────────────────────
        ver_box = tk.Frame(parent, bg=FIG_PANEL)
        ver_box.pack(side=tk.RIGHT, padx=(4, 10))

        self._sysbar_version_var = tk.StringVar(value=version_string())
        self._sysbar_version_lbl = tk.Label(
            ver_box,
            textvariable=self._sysbar_version_var,
            bg=FIG_PANEL,
            fg=FIG_TEXT2,
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        self._sysbar_version_lbl.pack(side=tk.RIGHT)
        self._sysbar_version_lbl.bind("<Button-1>", self._on_sysbar_version_click)

        self._sysbar_update_badge = tk.Label(
            ver_box,
            text="⬆",
            bg=FIG_PANEL,
            fg=FIG_ACCENT,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        self._sysbar_update_badge.bind("<Button-1>", self._on_sysbar_version_click)

        _sep(tk.RIGHT)

        # ── User name ──────────────────────────────────────────────
        user_name = _load_config().get("user_name", "Иван")
        self._sysbar_user_var = tk.StringVar(value=f"👤  {user_name}")
        user_lbl = tk.Label(
            parent, textvariable=self._sysbar_user_var,
            bg=FIG_PANEL, fg=FIG_TEXT, font=("Segoe UI", 8),
            cursor="hand2", padx=10,
        )
        user_lbl.pack(side=tk.LEFT)
        user_lbl.bind("<Button-1>", lambda _e: self._change_username())

        _sep()

        # ── Internet signal bars ────────────────────────────────────
        tk.Label(parent, text="🌐", bg=FIG_PANEL, fg=FIG_TEXT2,
                 font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(2, 3))
        self._sysbar_net_canvas = tk.Canvas(
            parent, width=29, height=14, bg=FIG_PANEL, highlightthickness=0,
        )
        self._sysbar_net_canvas.pack(side=tk.LEFT, padx=(0, 6))
        self._draw_signal_bars(0, "#6b7280")

        _sep()

        # ── CPU ────────────────────────────────────────────────────
        tk.Label(parent, text="CPU", bg=FIG_PANEL, fg=FIG_TEXT2,
                 font=("Segoe UI", 8)).pack(side=tk.LEFT, padx=(6, 2))
        self._sysbar_cpu_var = tk.StringVar(value="—")
        self._sysbar_cpu_lbl = tk.Label(
            parent, textvariable=self._sysbar_cpu_var,
            bg=FIG_PANEL, fg=FIG_TEXT2, font=("Segoe UI", 8, "bold"), width=4,
        )
        self._sysbar_cpu_lbl.pack(side=tk.LEFT)
        self._sysbar_cpu_temp_var = tk.StringVar(value="")
        self._sysbar_cpu_temp_lbl = tk.Label(
            parent, textvariable=self._sysbar_cpu_temp_var,
            bg=FIG_PANEL, fg=FIG_TEXT2, font=("Segoe UI", 8), width=5,
        )
        self._sysbar_cpu_temp_lbl.pack(side=tk.LEFT)

        _sep()

        # ── GPU ────────────────────────────────────────────────────
        tk.Label(parent, text="GPU", bg=FIG_PANEL, fg=FIG_TEXT2,
                 font=("Segoe UI", 8)).pack(side=tk.LEFT, padx=(6, 2))
        self._sysbar_gpu_var = tk.StringVar(value="—")
        self._sysbar_gpu_lbl = tk.Label(
            parent, textvariable=self._sysbar_gpu_var,
            bg=FIG_PANEL, fg=FIG_TEXT2, font=("Segoe UI", 8, "bold"), width=4,
        )
        self._sysbar_gpu_lbl.pack(side=tk.LEFT)
        self._sysbar_gpu_temp_var = tk.StringVar(value="")
        self._sysbar_gpu_temp_lbl = tk.Label(
            parent, textvariable=self._sysbar_gpu_temp_var,
            bg=FIG_PANEL, fg=FIG_TEXT2, font=("Segoe UI", 8), width=5,
        )
        self._sysbar_gpu_temp_lbl.pack(side=tk.LEFT)

        _sep()

        # ── RAM ────────────────────────────────────────────────────
        tk.Label(parent, text="RAM", bg=FIG_PANEL, fg=FIG_TEXT2,
                 font=("Segoe UI", 8)).pack(side=tk.LEFT, padx=(6, 2))
        self._sysbar_ram_var = tk.StringVar(value="—  ")
        self._sysbar_ram_lbl = tk.Label(
            parent, textvariable=self._sysbar_ram_var,
            bg=FIG_PANEL, fg=FIG_TEXT2, font=("Segoe UI", 8, "bold"), width=5,
        )
        self._sysbar_ram_lbl.pack(side=tk.LEFT)

        _sep()

        # ── Outmax catalog ───────────────────────────────────────────
        self._sysbar_outmax_var = tk.StringVar(value=outmax_sysbar_text(self._outmax_catalog))
        self._sysbar_outmax_lbl = tk.Label(
            parent,
            textvariable=self._sysbar_outmax_var,
            bg=FIG_PANEL,
            fg=FIG_TEXT2,
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        self._sysbar_outmax_lbl.pack(side=tk.LEFT, padx=(6, 2))
        self._sysbar_outmax_lbl.bind("<Button-1>", lambda _e: self.show_outmax_settings())

    def _update_outmax_sysbar(self) -> None:
        if hasattr(self, "_sysbar_outmax_var"):
            self._sysbar_outmax_var.set(outmax_sysbar_text(self._outmax_catalog))

    def _start_outmax_refresh(self) -> None:
        def _done(catalog: ProductCatalog | None, _error: Exception | None) -> None:
            if catalog is not None:
                self._outmax_catalog = catalog
            self.after(0, self._update_outmax_sysbar)

        refresh_catalog_async(_done, urls=_load_parser_urls())

    def _stop_update_badge_pulse(self) -> None:
        if self._update_badge_timer:
            try:
                self.after_cancel(self._update_badge_timer)
            except Exception:
                pass
            self._update_badge_timer = None

    def _pulse_update_badge(self) -> None:
        if self._pending_update is None or not hasattr(self, "_sysbar_update_badge"):
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self._update_badge_on = not self._update_badge_on
        color = "#fbbf24" if self._update_badge_on else FIG_ACCENT
        self._sysbar_update_badge.configure(fg=color)
        self._update_badge_timer = self.after(700, self._pulse_update_badge)

    def _start_update_badge_pulse(self) -> None:
        self._stop_update_badge_pulse()
        self._update_badge_on = True
        if hasattr(self, "_sysbar_update_badge"):
            self._sysbar_update_badge.configure(fg=FIG_ACCENT)
        self._pulse_update_badge()

    def _refresh_sysbar_version(self) -> None:
        if hasattr(self, "_sysbar_version_var"):
            self._sysbar_version_var.set(version_string())
        if not hasattr(self, "_sysbar_update_badge"):
            return
        if self._pending_update is not None:
            self._sysbar_update_badge.pack(side=tk.RIGHT, padx=(0, 6))
            self._sysbar_version_lbl.configure(fg=FIG_TEXT)
            self._start_update_badge_pulse()
        else:
            self._sysbar_update_badge.pack_forget()
            self._sysbar_version_lbl.configure(fg=FIG_TEXT2)
            self._stop_update_badge_pulse()

    def _mark_update_ignored(self, info: UpdateInfo) -> None:
        self._update_skipped_session.add(info.version)
        self._pending_update = info
        self._refresh_sysbar_version()

    def _clear_pending_update(self) -> None:
        self._pending_update = None
        self._refresh_sysbar_version()

    def _on_sysbar_version_click(self, _event: tk.Event | None = None) -> None:
        if self._pending_update is not None:
            info = self._pending_update

            def install() -> None:
                self._close_banner_toast()
                self._clear_pending_update()
                self._begin_update_install(info)

            def later() -> None:
                self._close_banner_toast()
                self._mark_update_ignored(info)

            self._show_update_available_toast(info, install, later)
        else:
            self.check_updates()

    def _draw_signal_bars(self, bars: int, color: str) -> None:
        """Draw 5-bar WiFi-style signal indicator on the net canvas."""
        if not hasattr(self, "_sysbar_net_canvas"):
            return
        c = self._sysbar_net_canvas
        c.delete("all")
        bar_w, gap, max_h = 3, 2, 12
        for i in range(5):
            h = max(2, int(max_h * (i + 1) / 5))
            x1 = i * (bar_w + gap)
            y1 = max_h - h
            x2 = x1 + bar_w
            y2 = max_h
            fill = color if i < bars else FIG_BORDER
            c.create_rectangle(x1, y1, x2, y2, fill=fill, outline="")

    def _update_sysbar(
        self,
        cpu: float,
        cpu_temp: float | None,
        gpu: float | None,
        gpu_temp: float | None,
        ram: float,
        net_ms: float | None,
    ) -> None:
        """Apply fresh monitoring values to the status bar (called on main thread)."""
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return

        col  = self._sys_color
        tcol = self._temp_color

        # CPU
        if hasattr(self, "_sysbar_cpu_var"):
            if cpu >= 0:
                self._sysbar_cpu_var.set(f"{cpu:.0f}%")
                self._sysbar_cpu_lbl.configure(fg=col(cpu))
            else:
                self._sysbar_cpu_var.set("N/I")
                self._sysbar_cpu_lbl.configure(fg=FIG_TEXT2)
        if hasattr(self, "_sysbar_cpu_temp_var"):
            if cpu_temp is not None:
                self._sysbar_cpu_temp_var.set(f"{cpu_temp:.0f}°C")
                self._sysbar_cpu_temp_lbl.configure(fg=tcol(cpu_temp, gpu=False))
            else:
                self._sysbar_cpu_temp_var.set("")

        # GPU
        if hasattr(self, "_sysbar_gpu_var"):
            if gpu is not None:
                self._sysbar_gpu_var.set(f"{gpu:.0f}%")
                self._sysbar_gpu_lbl.configure(fg=col(gpu))
            else:
                self._sysbar_gpu_var.set("N/A")
                self._sysbar_gpu_lbl.configure(fg=FIG_TEXT2)
        if hasattr(self, "_sysbar_gpu_temp_var"):
            if gpu_temp is not None:
                self._sysbar_gpu_temp_var.set(f"{gpu_temp:.0f}°C")
                self._sysbar_gpu_temp_lbl.configure(fg=tcol(gpu_temp, gpu=True))
            else:
                self._sysbar_gpu_temp_var.set("")

        # RAM
        if hasattr(self, "_sysbar_ram_var"):
            if ram >= 0:
                self._sysbar_ram_var.set(f"{ram:.0f}%")
                self._sysbar_ram_lbl.configure(fg=col(ram))
            else:
                self._sysbar_ram_var.set("N/I")
                self._sysbar_ram_lbl.configure(fg=FIG_TEXT2)

        bars, net_color = self._net_bars_info(net_ms)
        self._draw_signal_bars(bars, net_color)

    def _start_sysmon(self) -> None:
        """Launch background daemon thread for system monitoring."""
        t = threading.Thread(target=self._run_sysmon, daemon=True)
        t.start()

    def _run_sysmon(self) -> None:
        """Background loop: read CPU/GPU/RAM/net, schedule UI update every ~4 s."""

        # ── One-time GPU detection ─────────────────────────────────
        _use_pynvml    = _HAS_GPU and _pynvml is not None
        _use_nvidiasmi = False
        if not _use_pynvml:
            try:
                r = subprocess.run(
                    ["nvidia-smi",
                     "--query-gpu=utilization.gpu",
                     "--format=csv,noheader,nounits"],
                    timeout=4,
                    creationflags=0x08000000,   # CREATE_NO_WINDOW on Windows
                    **_SUBPROC_TEXT,
                )
                if r.returncode == 0:
                    _use_nvidiasmi = True
            except Exception:
                pass

        while True:
            try:
                alive = self.winfo_exists()
            except Exception:
                break
            if not alive:
                break

            # CPU — interval=1 blocks 1 sec but gives accurate reading every call
            if _psutil is not None:
                cpu = float(_psutil.cpu_percent(interval=1))
                ram = float(_psutil.virtual_memory().percent)
            else:
                cpu = -1.0
                ram = -1.0

            # CPU temperature
            cpu_temp: float | None = None
            if _psutil is not None:
                try:
                    temps = _psutil.sensors_temperatures()  # works on some Windows
                    if temps:
                        for key in ("coretemp", "cpu_thermal", "k10temp", "acpitz"):
                            if key in temps and temps[key]:
                                cpu_temp = float(temps[key][0].current)
                                break
                except Exception:
                    pass
            if cpu_temp is None:
                # Fallback: wmic (works on most Windows without extra packages)
                try:
                    r = subprocess.run(
                        ["wmic", "/namespace:\\\\root\\wmi", "PATH",
                         "MSAcpi_ThermalZoneTemperature", "get", "CurrentTemperature"],
                        timeout=3,
                        creationflags=0x08000000,
                        **_SUBPROC_TEXT,
                    )
                    nums = [l.strip() for l in r.stdout.splitlines()
                            if l.strip().isdigit()]
                    if nums:
                        cpu_temp = (int(nums[0]) - 2732) / 10.0
                except Exception:
                    pass

            # GPU load + temperature
            gpu: float | None = None
            gpu_temp: float | None = None
            if _use_pynvml:
                try:
                    util = _pynvml.nvmlDeviceGetUtilizationRates(_GPU_HANDLE)
                    gpu  = float(util.gpu)
                    gpu_temp = float(
                        _pynvml.nvmlDeviceGetTemperature(
                            _GPU_HANDLE, _pynvml.NVML_TEMPERATURE_GPU
                        )
                    )
                except Exception:
                    pass
            elif _use_nvidiasmi:
                try:
                    r = subprocess.run(
                        ["nvidia-smi",
                         "--query-gpu=utilization.gpu,temperature.gpu",
                         "--format=csv,noheader,nounits"],
                        timeout=4,
                        creationflags=0x08000000,
                        **_SUBPROC_TEXT,
                    )
                    if r.returncode == 0:
                        parts = r.stdout.strip().splitlines()[0].split(",")
                        gpu      = float(parts[0].strip())
                        gpu_temp = float(parts[1].strip())
                except Exception:
                    pass

            # Internet — try multiple hosts on port 80 (TCP, not blocked by firewall)
            net_ms = self._check_net_ms()

            try:
                self.after(
                    0,
                    lambda c=cpu, ct=cpu_temp, g=gpu, gt=gpu_temp, r=ram, n=net_ms:
                        self._update_sysbar(c, ct, g, gt, r, n),
                )
            except Exception:
                break

            time.sleep(2)

    def _change_username(self) -> None:
        """Prompt to rename the user shown in the status bar."""
        from tkinter import simpledialog
        current = _load_config().get("user_name", "Иван")
        name = simpledialog.askstring(
            "Имя пользователя", "Введите имя:", initialvalue=current, parent=self,
        )
        if name and name.strip():
            name = name.strip()
            cfg = _load_config()
            cfg["user_name"] = name
            _save_config(cfg)
            if hasattr(self, "_sysbar_user_var"):
                self._sysbar_user_var.set(f"👤  {name}")

    def _pick_etalon(self) -> None:
        """Open file dialog to manually choose a fallback etalon image."""
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Выберите эталонное изображение",
            filetypes=[
                ("Изображения", "*.jpg *.jpeg *.png *.tiff *.tif *.bmp *.webp"),
                ("Все файлы", "*.*"),
            ],
        )
        if not path:
            return
        self._etalon_path = path
        cfg = _load_config()
        cfg["etalon"] = path
        _save_config(cfg)
        self._display_etalon(path)

    def _display_etalon(self, path: str | None, *, hint: str | None = None) -> None:
        """Render the etalon image (or placeholder) in ref_canvas."""
        if not hasattr(self, "ref_canvas"):
            return
        self.ref_canvas.delete("all")
        if not path:
            self.ref_canvas.create_text(
                self._ref_w // 2, self._ref_h // 2 - 10,
                text="Эталон не загружен", fill=FIG_TEXT2,
                font=("Segoe UI", 10),
            )
            sub = hint or "Нажмите для выбора"
            self.ref_canvas.create_text(
                self._ref_w // 2, self._ref_h // 2 + 10,
                text=sub, fill=FIG_TEXT2,
                font=("Segoe UI", 8),
                width=self._ref_w - 16,
            )
            return
        try:
            img = ImageOps.exif_transpose(Image.open(path))
            img = ImageOps.fit(img, (self._ref_w, self._ref_h), _RESAMPLE)
            self._ref_photo = ImageTk.PhotoImage(img)
            self.ref_canvas.create_image(0, 0, image=self._ref_photo, anchor=tk.NW)
            # Small "×" button to clear etalon
            self.ref_canvas.create_rectangle(
                self._ref_w - 20, 0, self._ref_w, 20,
                fill="#404040", outline="",
            )
            self.ref_canvas.create_text(
                self._ref_w - 10, 10,
                text="×", fill="white", font=("Segoe UI", 11, "bold"),
                tags="clear_btn",
            )
            self.ref_canvas.tag_bind("clear_btn", "<Button-1>", lambda _e: self._clear_etalon())
        except Exception as exc:
            self._display_etalon(None, hint=f"Ошибка: {exc}")

    def _clear_etalon(self) -> None:
        self._etalon_path = None
        cfg = _load_config()
        cfg.pop("etalon", None)
        _save_config(cfg)
        self._auto_load_etalon()

    # ══════════════════════════════════════════════════════════════
    #  Zona (Telegram) notifications
    # ══════════════════════════════════════════════════════════════

    def _zona_ok(self) -> bool:
        """Return True if Zona notifications are enabled and configured."""
        cfg  = _load_config()
        zona = load_zona_data()
        return bool(
            cfg.get("zona_enabled")
            and zona.get("TOKEN", "").strip()
            and cfg.get("zona_chat_id", "").strip()
        )

    def _send_zona(self, text: str) -> None:
        """Send a Telegram message in a daemon thread (fire-and-forget)."""
        if not self._zona_ok():
            return
        zona    = load_zona_data()
        token   = zona["TOKEN"].strip()
        cfg     = _load_config()
        chat_id = cfg.get("zona_chat_id", "").strip()
        user    = cfg.get("user_name", "").strip()
        full_text = f"{text}\n\n<i>От: {user}</i>" if user else text

        def _post() -> None:
            import urllib.request, urllib.parse, json as _json
            try:
                url  = f"https://api.telegram.org/bot{token}/sendMessage"
                body = _json.dumps({
                    "chat_id": chat_id,
                    "text": full_text,
                    "parse_mode": "HTML",
                }).encode()
                req = urllib.request.Request(
                    url, data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req, timeout=8)
            except Exception:
                pass  # silent — don't disturb the user on network failure

        threading.Thread(target=_post, daemon=True).start()

    def show_zona_settings(self) -> None:
        """Open Zona notification settings dialog."""
        cfg  = _load_config()
        zona = load_zona_data()

        bot_url   = zona.get("URL",   "@ZonaDeck_bot")
        has_token = bool(zona.get("TOKEN", "").strip())
        default_chat = zona.get("ID", "")

        win = tk.Toplevel(self)
        win.title("Уведомления от Zona")
        win.geometry("480x370")
        win.resizable(False, False)
        win.configure(bg=FIG_BG)
        win.transient(self)
        win.grab_set()
        win.focus_set()
        self._prepare_dialog_window(win)

        pad = dict(padx=20)

        # ── Bot info block (read-only) ──────────────────────────────
        bot_frame = tk.Frame(win, bg=FIG_PANEL, padx=12, pady=10)
        bot_frame.grid(row=0, column=0, columnspan=2, sticky="ew", **pad, pady=(16, 0))
        tk.Label(bot_frame, text="Бот Zona", bg=FIG_PANEL, fg=FIG_TEXT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(bot_frame,
                 text=f"{bot_url}  —  {'токен загружен ✓' if has_token else '⚠ токен не настроен'}",
                 bg=FIG_PANEL, fg=FIG_ACCENT if has_token else "#ef4444",
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))
        tk.Label(bot_frame,
                 text=f"Добавьте {bot_url} в свою группу и скопируйте ID группы ниже.",
                 bg=FIG_PANEL, fg=FIG_TEXT2,
                 font=("Segoe UI", 8), wraplength=420).pack(anchor="w", pady=(4, 0))

        # ── Group ID (editable) ────────────────────────────────────
        tk.Label(win, text="ID вашей группы / чата:", bg=FIG_BG, fg=FIG_TEXT,
                 font=("Segoe UI", 9), anchor="w").grid(
            row=1, column=0, sticky="w", pady=(14, 2), **pad)
        current_chat = cfg.get("zona_chat_id", "") or default_chat
        e_chat = ttk.Entry(win, font=("Segoe UI", 10), width=42)
        e_chat.grid(row=2, column=0, columnspan=2, sticky="ew", **pad)
        e_chat.insert(0, current_chat)
        self._bind_entry_editing(e_chat)

        # ── Enable checkbox ────────────────────────────────────────
        enabled_var = tk.BooleanVar(value=bool(cfg.get("zona_enabled", False)))
        chk_frame = tk.Frame(win, bg=FIG_BG)
        chk_frame.grid(row=3, column=0, columnspan=2, sticky="w", pady=(14, 0), **pad)
        self._make_check(
            chk_frame, bool(cfg.get("zona_enabled", False)),
            lambda v: enabled_var.set(v),
            bg=FIG_BG,
        ).pack(side=tk.LEFT, padx=(0, 8))
        tk.Label(chk_frame, text="Получать уведомления", bg=FIG_BG, fg=FIG_TEXT,
                 font=("Segoe UI", 10)).pack(side=tk.LEFT)

        # ── Status ─────────────────────────────────────────────────
        status_var = tk.StringVar(value="")
        tk.Label(win, textvariable=status_var, bg=FIG_BG, fg=FIG_TEXT2,
                 font=("Segoe UI", 9)).grid(row=4, column=0, columnspan=2,
                                            sticky="w", pady=(8, 0), **pad)

        def _save() -> None:
            new_cfg = _load_config()
            new_cfg["zona_chat_id"] = e_chat.get().strip()
            new_cfg["zona_enabled"] = enabled_var.get()
            _save_config(new_cfg)
            win.destroy()

        def _test() -> None:
            chat_id = e_chat.get().strip()
            token   = zona.get("TOKEN", "").strip()
            if not token:
                status_var.set("⚠  Токен бота не настроен")
                return
            if not chat_id:
                status_var.set("⚠  Введите ID группы")
                return
            status_var.set("Отправляю тестовое сообщение…")
            win.update_idletasks()
            import urllib.request, json as _json

            def _worker() -> None:
                try:
                    url  = f"https://api.telegram.org/bot{token}/sendMessage"
                    body = _json.dumps({
                        "chat_id": chat_id,
                        "text": (
                            f"✅ <b>Zona подключена!</b>\n"
                            f"AutoRAW Compressor будет присылать уведомления в эту группу."
                        ),
                        "parse_mode": "HTML",
                    }).encode()
                    req = urllib.request.Request(
                        url, data=body,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=8) as r:
                        resp = _json.loads(r.read())
                    if resp.get("ok"):
                        self.after(0, lambda: status_var.set("✅  Сообщение отправлено успешно"))
                    else:
                        err = resp.get("description", "неизвестная ошибка")
                        self.after(0, lambda e=err: status_var.set(f"❌  Ошибка: {e}"))
                except Exception as ex:
                    self.after(0, lambda e=str(ex): status_var.set(f"❌  {e}"))

            threading.Thread(target=_worker, daemon=True).start()

        # ── Test button (full width, separate row) ─────────────────
        ttk.Button(win, text="📨  Отправить тестовое сообщение",
                   command=_test).grid(row=5, column=0, columnspan=2,
                                       sticky="ew", pady=(14, 0), **pad)

        # ── Save / Cancel ──────────────────────────────────────────
        btn_frame = tk.Frame(win, bg=FIG_BG)
        btn_frame.grid(row=6, column=0, columnspan=2, pady=(10, 16), sticky="e", **pad)
        ttk.Button(btn_frame, text="Сохранить", style="Accent.TButton",
                   command=_save).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btn_frame, text="Отмена",    command=win.destroy).pack(side=tk.LEFT)

        win.columnconfigure(0, weight=1)

    def _feedback_context(self) -> FeedbackContext:
        cfg = _load_config()
        folder_text: str | None = None
        frame_text: str | None = None
        if self.selected_folder is not None:
            folder_text = str(self.selected_folder)
        state = self.current()
        if state is not None:
            frame_text = state.frame
        return FeedbackContext(
            user_name=str(cfg.get("user_name", "")).strip(),
            selected_folder=folder_text,
            current_frame=frame_text,
            export_mode=self._export_mode_choice,
            load_mode=self._load_mode_choice,
            system_specs=collect_system_specs(),
        )

    def _flush_feedback_queue(self) -> None:
        def _worker() -> None:
            sent = flush_pending_queue()
            if sent > 0:
                self.after(
                    0,
                    lambda n=sent: self.set_progress(
                        self.progress_var.get(),
                        f"Отправлено отложенных сообщений: {n}",
                    ),
                )

        threading.Thread(target=_worker, daemon=True).start()

    def show_feedback(self, feedback_type: FeedbackType) -> None:
        """Диалог обратной связи — отправка разработчикам через Telegram."""
        title = FEEDBACK_TITLES.get(feedback_type, "Обратная связь")
        win = tk.Toplevel(self)
        win.title(title)
        win.geometry("540x640")
        win.resizable(False, False)
        win.configure(bg=FIG_BG)
        win.transient(self)
        win.grab_set()
        win.focus_set()
        self._prepare_dialog_window(win)

        pad = dict(padx=20)
        hint = (
            "Опишите проблему: что делали, что ожидали и что произошло."
            if feedback_type is FeedbackType.BUG
            else "Опишите идею или улучшение, которое хотели бы видеть в программе."
        )

        tk.Label(
            win, text=title, bg=FIG_BG, fg=FIG_TEXT,
            font=("Segoe UI", 11, "bold"), anchor="w",
        ).grid(row=0, column=0, sticky="w", pady=(16, 4), **pad)
        tk.Label(
            win, text=hint, bg=FIG_BG, fg=FIG_TEXT2,
            font=("Segoe UI", 9), wraplength=480, justify=tk.LEFT, anchor="w",
        ).grid(row=1, column=0, sticky="ew", pady=(0, 10), **pad)

        tk.Label(
            win, text="Сообщение:", bg=FIG_BG, fg=FIG_TEXT,
            font=("Segoe UI", 9), anchor="w",
        ).grid(row=2, column=0, sticky="w", **pad)

        text_frame = tk.Frame(win, bg=FIG_BORDER)
        text_frame.grid(row=3, column=0, sticky="ew", **pad)
        text_box = tk.Text(
            text_frame,
            height=7,
            wrap=tk.WORD,
            bg=FIG_INPUT,
            fg=FIG_TEXT,
            insertbackground=FIG_TEXT,
            relief="flat",
            borderwidth=0,
            padx=10,
            pady=8,
            font=("Segoe UI", 10),
        )
        text_box.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        text_box.focus_set()

        tk.Label(
            win, text="Контакт для ответа (Telegram, email):", bg=FIG_BG, fg=FIG_TEXT,
            font=("Segoe UI", 9), anchor="w",
        ).grid(row=4, column=0, sticky="w", pady=(12, 2), **pad)
        contact_var = tk.StringVar(value=load_feedback_contact())
        e_contact = ttk.Entry(win, textvariable=contact_var, font=("Segoe UI", 10))
        e_contact.grid(row=5, column=0, sticky="ew", **pad)
        self._bind_entry_editing(e_contact)

        status_var = tk.StringVar(value="")
        attach_count_var = tk.StringVar(value="Нет вложений")
        attach_paths: list[Path] = []
        thumb_photos: list[ImageTk.PhotoImage] = []

        thumb_wrap = tk.Frame(win, bg=FIG_BG)
        thumb_wrap.grid(row=7, column=0, sticky="ew", pady=(8, 0), **pad)
        tk.Label(
            thumb_wrap, text="Вложения:", bg=FIG_BG, fg=FIG_TEXT2,
            font=("Segoe UI", 8), anchor="w",
        ).pack(anchor="w")
        thumb_canvas = tk.Canvas(thumb_wrap, bg=FIG_PANEL, height=92, highlightthickness=1, highlightbackground=FIG_BORDER)
        thumb_canvas.pack(fill=tk.X, pady=(4, 0))
        thumb_inner = tk.Frame(thumb_canvas, bg=FIG_PANEL)
        thumb_window = thumb_canvas.create_window((0, 0), window=thumb_inner, anchor=tk.NW)

        def _sync_thumb_scroll(_event: tk.Event | None = None) -> None:
            thumb_canvas.configure(scrollregion=thumb_canvas.bbox("all"))
            thumb_canvas.itemconfigure(thumb_window, width=max(thumb_canvas.winfo_width(), 1))

        thumb_inner.bind("<Configure>", _sync_thumb_scroll)
        thumb_canvas.bind("<Configure>", _sync_thumb_scroll)

        attach_row = tk.Frame(win, bg=FIG_BG)
        attach_row.grid(row=6, column=0, sticky="ew", pady=(10, 0), **pad)
        ttk.Button(
            attach_row,
            text="📎  Выбрать файлы…",
            command=lambda: self._feedback_pick_files(attach_paths, thumb_photos, thumb_inner, attach_count_var, status_var),
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            attach_row,
            text="📋  Вставить скрин",
            command=lambda: self._feedback_paste_images(
                win, attach_paths, thumb_photos, thumb_inner, attach_count_var, status_var, text_box,
            ),
        ).pack(side=tk.LEFT)
        tk.Label(
            attach_row, textvariable=attach_count_var, bg=FIG_BG, fg=FIG_TEXT2,
            font=("Segoe UI", 8), anchor="w",
        ).pack(side=tk.LEFT, padx=(10, 0))

        tk.Label(
            win,
            text="Ctrl+V — вставить скрин(ы) из буфера · можно несколько",
            bg=FIG_BG, fg=FIG_TEXT2, font=("Segoe UI", 8), anchor="w",
        ).grid(row=8, column=0, sticky="w", pady=(4, 0), **pad)

        def _paste_event(event: tk.Event) -> str | None:
            # Не перехватываем Entry-виджеты (поле контакта)
            if isinstance(event.widget, (tk.Entry, ttk.Entry)):
                return None

            is_textbox = isinstance(event.widget, tk.Text)

            # Откладываем чтение буфера: Tkinter мог открыть clipboard внутри
            # обработчика события, и наш OpenClipboard иначе падает с ошибкой.
            def _deferred() -> None:
                added = self._feedback_paste_images(
                    win, attach_paths, thumb_photos, thumb_inner,
                    attach_count_var, status_var, text_box,
                    silent=True,
                )
                if not added and is_textbox:
                    # Буфер содержит текст — вставляем обычным способом
                    try:
                        text_box.insert(tk.INSERT, win.clipboard_get())
                    except tk.TclError:
                        pass
                elif not added:
                    status_var.set("В буфере нет изображения (Win+Shift+S → Ctrl+V)")

            win.after(80, _deferred)
            return "break"  # всегда перехватываем, чтобы не дублировать вставку

        for widget in (win, text_box, thumb_canvas, thumb_inner, thumb_wrap):
            widget.bind("<Control-v>", _paste_event)
            widget.bind("<Control-V>", _paste_event)

        diag_var = tk.BooleanVar(value=True)
        diag_frame = tk.Frame(win, bg=FIG_BG)
        diag_frame.grid(row=9, column=0, sticky="w", pady=(10, 0), **pad)
        self._make_check(
            diag_frame, True, lambda v: diag_var.set(v), bg=FIG_BG,
        ).pack(side=tk.LEFT, padx=(0, 8))
        tk.Label(
            diag_frame,
            text="Отправить диагностику (версия, характеристики ПК, папка, кадр)",
            bg=FIG_BG, fg=FIG_TEXT, font=("Segoe UI", 9),
        ).pack(side=tk.LEFT)

        tk.Label(
            win, textvariable=status_var, bg=FIG_BG, fg=FIG_TEXT2,
            font=("Segoe UI", 9), wraplength=480, justify=tk.LEFT, anchor="w",
        ).grid(row=10, column=0, sticky="w", pady=(10, 0), **pad)

        btn_frame = tk.Frame(win, bg=FIG_BG)
        btn_frame.grid(row=11, column=0, pady=(12, 16), sticky="e", **pad)

        def _send() -> None:
            text = text_box.get("1.0", tk.END).strip()
            if len(text) < 5:
                status_var.set("⚠  Напишите сообщение подробнее (минимум 5 символов)")
                return
            contact = contact_var.get().strip()
            save_feedback_contact(contact)
            payload = FeedbackPayload(
                feedback_type=feedback_type,
                text=text,
                contact=contact,
                include_diagnostics=bool(diag_var.get()),
                attachments=list(attach_paths),
                context=self._feedback_context(),
            )
            status_var.set("Отправляю…")
            send_btn.config(state=tk.DISABLED)

            def _done(result) -> None:
                def _ui() -> None:
                    if result.ok:
                        msg = f"✅  Заявка #{result.ticket_id} принята. Спасибо!"
                        if win.winfo_exists():
                            win.destroy()
                        messagebox.showinfo(APP_NAME, msg, parent=self)
                        self.set_progress(self.progress_var.get(), msg)
                        return
                    if result.queued:
                        status_var.set(
                            f"⚠  Нет связи — заявка #{result.ticket_id} сохранена и отправится позже."
                        )
                    else:
                        status_var.set(f"❌  {result.error or 'Не удалось отправить'}")
                    send_btn.config(state=tk.NORMAL)

                self.after(0, _ui)

            ticket_id = submit_feedback(payload, on_done=_done)
            status_var.set(f"Заявка #{ticket_id}…")

        send_btn = ttk.Button(btn_frame, text="Отправить", style="Accent.TButton", command=_send)
        send_btn.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btn_frame, text="Отмена", command=win.destroy).pack(side=tk.LEFT)
        win.columnconfigure(0, weight=1)

    def _feedback_update_attach_label(self, paths: list[Path], label_var: tk.StringVar) -> None:
        if not paths:
            label_var.set("Нет вложений")
            return
        label_var.set(f"{len(paths)} файл(ов)")

    def _feedback_render_thumbnails(
        self,
        paths: list[Path],
        photos: list[ImageTk.PhotoImage],
        container: tk.Frame,
        count_var: tk.StringVar,
    ) -> None:
        for child in container.winfo_children():
            child.destroy()
        photos.clear()
        for index, path in enumerate(paths):
            card = tk.Frame(container, bg=FIG_PANEL, highlightthickness=1, highlightbackground=FIG_BORDER)
            card.pack(side=tk.LEFT, padx=(0, 8), pady=4)

            try:
                img = Image.open(path)
                img.thumbnail((72, 72), _RESAMPLE)
                photo = ImageTk.PhotoImage(img)
                photos.append(photo)
                tk.Label(card, image=photo, bg=FIG_PANEL).pack(padx=2, pady=(2, 0))
            except Exception:
                tk.Label(card, text="?", bg=FIG_PANEL, fg=FIG_TEXT2, width=8, height=4).pack()

            name = path.name
            if len(name) > 12:
                name = name[:10] + "…"
            tk.Label(card, text=name, bg=FIG_PANEL, fg=FIG_TEXT2, font=("Segoe UI", 7)).pack(pady=(0, 2))

            rm = tk.Label(
                card, text="×", bg=FIG_PANEL, fg="#ef4444",
                font=("Segoe UI", 10, "bold"), cursor="hand2",
            )
            rm.pack(pady=(0, 2))

            def _remove(_e: tk.Event | None = None, idx: int = index) -> None:
                if 0 <= idx < len(paths):
                    paths.pop(idx)
                    self._feedback_render_thumbnails(paths, photos, container, count_var)

            rm.bind("<Button-1>", _remove)
        self._feedback_update_attach_label(paths, count_var)

    def _feedback_add_paths(
        self,
        new_paths: list[Path],
        paths: list[Path],
        photos: list[ImageTk.PhotoImage],
        container: tk.Frame,
        count_var: tk.StringVar,
    ) -> int:
        seen = {str(p.resolve()) for p in paths}
        added = 0
        for path in new_paths:
            if not path.is_file():
                continue
            key = str(path.resolve())
            if key in seen:
                continue
            seen.add(key)
            paths.append(path)
            added += 1
        if added:
            self._feedback_render_thumbnails(paths, photos, container, count_var)
        return added

    def _feedback_paste_images(
        self,
        parent: tk.Misc,
        paths: list[Path],
        photos: list[ImageTk.PhotoImage],
        container: tk.Frame,
        count_var: tk.StringVar,
        status_var: tk.StringVar,
        text_box: tk.Text | None = None,
        *,
        silent: bool = False,
    ) -> int:
        del text_box  # paste handler uses parent clipboard APIs
        new_paths = attachments_from_clipboard()
        added = self._feedback_add_paths(new_paths, paths, photos, container, count_var)
        if added:
            status_var.set(f"Добавлено из буфера: {added}")
        elif not silent:
            status_var.set("В буфере нет изображения (Win+Shift+S → Ctrl+V)")
        return added

    def _feedback_pick_files(
        self,
        paths: list[Path],
        photos: list[ImageTk.PhotoImage],
        container: tk.Frame,
        count_var: tk.StringVar,
        status_var: tk.StringVar,
    ) -> None:
        selected = filedialog.askopenfilenames(
            parent=self,
            title="Прикрепить файлы",
            filetypes=[
                ("Изображения", "*.jpg *.jpeg *.png *.webp *.bmp *.gif"),
                ("Текст и логи", "*.txt *.log"),
                ("Все файлы", "*.*"),
            ],
        )
        if not selected:
            return
        added = self._feedback_add_paths([Path(p) for p in selected], paths, photos, container, count_var)
        if added:
            status_var.set(f"Добавлено файлов: {added}")

    def show_outmax_settings(self) -> None:
        """Окно настроек парсера товаров."""
        cfg = _load_config()
        catalog = self._outmax_catalog
        user_name = str(cfg.get("user_name", "Иван")).strip() or "Иван"

        win = tk.Toplevel(self)
        win.title("Парсер MAX")
        win.geometry("560x620")
        win.minsize(520, 560)
        win.resizable(True, True)
        win.configure(bg=FIG_BG)
        win.transient(self)
        win.grab_set()
        win.focus_set()
        self._prepare_dialog_window(win)

        outer = tk.Frame(win, bg=FIG_BG)
        outer.pack(fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(outer, bg=FIG_BG, highlightthickness=0)
        sb = self._win11_sb(outer, orient=tk.VERTICAL, command=canvas.yview)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        body = tk.Frame(canvas, bg=FIG_BG)
        body_window = canvas.create_window((0, 0), window=body, anchor="nw")
        pad = dict(padx=20)

        def _on_body_configure(_event: tk.Event | None = None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))
            canvas.itemconfigure(body_window, width=canvas.winfo_width())

        body.bind("<Configure>", _on_body_configure)
        canvas.bind("<Configure>", _on_body_configure)

        # ── Online parsers ─────────────────────────────────────────
        online_frame = tk.Frame(body, bg=FIG_PANEL, padx=12, pady=10)
        online_frame.grid(row=0, column=0, sticky="ew", **pad, pady=(16, 0))
        tk.Label(
            online_frame, text="Онлайн-парсеры", bg=FIG_PANEL, fg=FIG_TEXT,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w")
        tk.Label(
            online_frame,
            text="Ссылки на YML/XML/CSV фиды. Парсеры имеют приоритет над локальной базой.",
            bg=FIG_PANEL, fg=FIG_TEXT2, font=("Segoe UI", 8), wraplength=460, justify=tk.LEFT,
        ).pack(anchor="w", pady=(4, 8))

        url_rows_frame = tk.Frame(online_frame, bg=FIG_PANEL)
        url_rows_frame.pack(fill=tk.X)
        url_entries: list[ttk.Entry] = []

        def _remove_url_row(row_frame: tk.Frame, entry: ttk.Entry) -> None:
            if len(url_entries) <= 1:
                entry.delete(0, tk.END)
                return
            url_entries.remove(entry)
            row_frame.destroy()

        def _add_url_row(value: str = "") -> None:
            row = tk.Frame(url_rows_frame, bg=FIG_PANEL)
            row.pack(fill=tk.X, pady=(0, 6))
            entry = ttk.Entry(row, font=("Segoe UI", 9))
            entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
            self._bind_entry_editing(entry)
            if value:
                entry.insert(0, value)
            url_entries.append(entry)
            ttk.Button(
                row, text="−", width=3,
                command=lambda rf=row, e=entry: _remove_url_row(rf, e),
            ).pack(side=tk.RIGHT)

        for url in _load_parser_urls():
            _add_url_row(url)
        if not url_entries:
            _add_url_row(DEFAULT_PARSER_URLS[0])

        ttk.Button(
            online_frame, text="+  Добавить ссылку",
            command=lambda: _add_url_row(""),
        ).pack(anchor="w", pady=(4, 0))

        parser_status_var = tk.StringVar(
            value=parser_sysbar_text(catalog) if catalog else "Парсеры ещё не загружены"
        )
        tk.Label(
            body, textvariable=parser_status_var, bg=FIG_BG, fg=FIG_TEXT2,
            font=("Segoe UI", 9), wraplength=480, justify=tk.LEFT,
        ).grid(row=1, column=0, sticky="w", pady=(10, 0), **pad)

        # ── Local database ───────────────────────────────────────────
        local_frame = tk.Frame(body, bg=FIG_PANEL, padx=12, pady=10)
        local_frame.grid(row=2, column=0, sticky="ew", **pad, pady=(14, 0))
        tk.Label(
            local_frame, text="Локальная база", bg=FIG_PANEL, fg=FIG_TEXT,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w")
        tk.Label(
            local_frame,
            text=(
                "Загрузите YML, XML, CSV или XLSX с товарами. "
                "Если артикул уже есть в парсере — запись из локальной базы удаляется."
            ),
            bg=FIG_PANEL, fg=FIG_TEXT2, font=("Segoe UI", 8), wraplength=460, justify=tk.LEFT,
        ).pack(anchor="w", pady=(4, 8))

        local_status_var = tk.StringVar(value=local_sysbar_text(catalog))
        tk.Label(
            local_frame, textvariable=local_status_var, bg=FIG_PANEL, fg=FIG_TEXT,
            font=("Segoe UI", 9), wraplength=460, justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 8))

        action_var = tk.StringVar(value="")

        def _collect_urls() -> list[str]:
            return normalize_parser_urls([e.get().strip() for e in url_entries])

        def _apply_catalog(cat: ProductCatalog | None, error: Exception | None) -> None:
            if cat is not None:
                self._outmax_catalog = cat
                parser_status_var.set(parser_sysbar_text(cat))
                local_status_var.set(local_sysbar_text(cat))
                action_var.set(f"✅  Парсеры: {cat.parser_count} поз.")
                self._update_outmax_sysbar()
            elif error is not None:
                action_var.set(f"❌  {error}")

        def _refresh() -> None:
            urls = _collect_urls()
            if not urls:
                action_var.set("⚠  Добавьте хотя бы одну ссылку")
                return
            action_var.set("Загружаю парсеры…")
            win.update_idletasks()

            def _done(cat: ProductCatalog | None, error: Exception | None) -> None:
                self.after(0, lambda: _apply_catalog(cat, error))

            refresh_catalog_async(_done, urls=urls)

        def _import_local() -> None:
            path = filedialog.askopenfilename(
                parent=win,
                title="Загрузить товарную базу",
                filetypes=[
                    ("Каталоги", "*.yml *.xml *.csv *.tsv *.xlsx"),
                    ("YML/XML", "*.yml *.xml"),
                    ("Таблицы", "*.csv *.tsv *.xlsx"),
                    ("Все файлы", "*.*"),
                ],
            )
            if not path:
                return
            try:
                updated = import_local_file(
                    Path(path),
                    catalog=self._outmax_catalog,
                    updated_by=user_name,
                )
                self._outmax_catalog = updated
                save_catalog(updated)
                local_status_var.set(local_sysbar_text(updated))
                parser_status_var.set(parser_sysbar_text(updated))
                self._update_outmax_sysbar()
                action_var.set(
                    f"✅  Файл загружен: {updated.local_count} поз. в локальной базе"
                )
            except Exception as exc:
                action_var.set(f"❌  {exc}")

        ttk.Button(local_frame, text="📂  Загрузить файл…", command=_import_local).pack(anchor="w")

        # ── Label option ─────────────────────────────────────────────
        label_var = tk.BooleanVar(value=bool(cfg.get("outmax_label_products", False)))
        chk_frame = tk.Frame(body, bg=FIG_BG)
        chk_frame.grid(row=3, column=0, sticky="w", pady=(14, 0), **pad)
        self._make_check(
            chk_frame,
            bool(cfg.get("outmax_label_products", False)),
            lambda v: label_var.set(v),
            bg=FIG_BG,
        ).pack(side=tk.LEFT, padx=(0, 8))
        tk.Label(
            chk_frame, text="Подписать товар", bg=FIG_BG, fg=FIG_TEXT,
            font=("Segoe UI", 10),
        ).pack(side=tk.LEFT)
        tk.Label(
            body,
            text="Пример: «41120» → «41120 - NIKE Air Jordan 1». Сначала ищет в парсерах, затем в локальной базе.",
            bg=FIG_BG, fg=FIG_TEXT2, font=("Segoe UI", 8), wraplength=480, justify=tk.LEFT,
        ).grid(row=4, column=0, sticky="w", pady=(6, 0), **pad)

        tk.Label(
            body, textvariable=action_var, bg=FIG_BG, fg=FIG_TEXT2,
            font=("Segoe UI", 9), wraplength=480, justify=tk.LEFT,
        ).grid(row=5, column=0, sticky="w", pady=(8, 0), **pad)

        ttk.Button(body, text="🔄  Обновить парсеры", command=_refresh).grid(
            row=6, column=0, sticky="ew", pady=(12, 0), **pad
        )

        def _save() -> None:
            _save_parser_urls(_collect_urls())
            _save_outmax_label_products(label_var.get())
            win.destroy()

        btn_frame = tk.Frame(body, bg=FIG_BG)
        btn_frame.grid(row=7, column=0, pady=(12, 16), sticky="e", **pad)
        ttk.Button(btn_frame, text="Сохранить", style="Accent.TButton",
                   command=_save).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btn_frame, text="Отмена", command=win.destroy).pack(side=tk.LEFT)

        body.columnconfigure(0, weight=1)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)
        _on_body_configure()

    # ══════════════════════════════════════════════════════════════
    #  About-menu dialogs
    # ══════════════════════════════════════════════════════════════

    @staticmethod
    def _info_window(master: tk.Tk, title: str, w: int = 680, h: int = 520) -> tk.Toplevel:
        """Create a styled modal-like Toplevel."""
        win = tk.Toplevel(master)
        win.title(title)
        win.geometry(f"{w}x{h}")
        win.resizable(True, True)
        win.configure(bg=FIG_BG)
        win.transient(master)
        win.grab_set()
        win.focus_set()
        if hasattr(master, "_prepare_dialog_window"):
            master._prepare_dialog_window(win)  # type: ignore[attr-defined]
        return win

    def _scrolled_text(self, parent: tk.Widget, **kw: object) -> tk.Text:
        """Text widget + vertical scrollbar packed inside parent."""
        frame = tk.Frame(parent, bg=FIG_BG)
        frame.pack(fill=tk.BOTH, expand=True, padx=16, pady=(8, 0))
        sb = self._win11_sb(frame, orient=tk.VERTICAL)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        t = tk.Text(
            frame,
            wrap=tk.WORD,
            yscrollcommand=sb.set,
            bg=FIG_PANEL, fg=FIG_TEXT,
            insertbackground=FIG_TEXT,
            relief="flat", borderwidth=0,
            padx=14, pady=10,
            font=("Segoe UI", 10),
            cursor="arrow",
            **kw,
        )
        t.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.config(command=t.yview)
        return t

    def _apply_md_tags(self, t: tk.Text) -> None:
        """Define Text tags used by the markdown renderer."""
        t.tag_configure("h1",   font=("Segoe UI", 16, "bold"), foreground=FIG_ACCENT,  spacing3=6)
        t.tag_configure("h2",   font=("Segoe UI", 13, "bold"), foreground=FIG_TEXT,    spacing3=4, spacing1=10)
        t.tag_configure("h3",   font=("Segoe UI", 10, "bold"), foreground=FIG_ACCENT,  spacing3=2, spacing1=6)
        t.tag_configure("body", font=("Segoe UI", 10),         foreground=FIG_TEXT)
        t.tag_configure("li",   font=("Segoe UI", 10),         foreground=FIG_TEXT,    lmargin1=20, lmargin2=28)
        t.tag_configure("code", font=("Consolas", 9),          foreground="#e5c07b",   background=FIG_BG)
        t.tag_configure("bold", font=("Segoe UI", 10, "bold"), foreground=FIG_TEXT)
        t.tag_configure("dim",  font=("Segoe UI", 9),          foreground=FIG_TEXT2)

    def _insert_md(self, t: tk.Text, md: str) -> None:
        """Minimal markdown → Text-widget renderer."""
        import re
        self._apply_md_tags(t)
        t.configure(state=tk.NORMAL)
        t.delete("1.0", tk.END)

        for raw_line in md.splitlines():
            line = raw_line.rstrip()

            if line.startswith("### "):
                t.insert(tk.END, line[4:] + "\n", "h3")
            elif line.startswith("## "):
                t.insert(tk.END, line[3:] + "\n", "h2")
            elif line.startswith("# "):
                t.insert(tk.END, line[2:] + "\n", "h1")
            elif line.startswith("- ") or line.startswith("* "):
                self._insert_inline(t, "• " + line[2:], "li")
                t.insert(tk.END, "\n")
            elif line == "" or line == "---":
                t.insert(tk.END, "\n")
            else:
                self._insert_inline(t, line, "body")
                t.insert(tk.END, "\n")

        t.configure(state=tk.DISABLED)

    @staticmethod
    def _insert_inline(t: tk.Text, text: str, base_tag: str) -> None:
        """Insert a line applying **bold** and `code` spans."""
        import re
        pattern = re.compile(r"`([^`]+)`|\*\*([^*]+)\*\*")
        pos = 0
        for m in pattern.finditer(text):
            if m.start() > pos:
                t.insert(tk.END, text[pos:m.start()], base_tag)
            if m.group(1) is not None:
                t.insert(tk.END, m.group(1), "code")
            else:
                t.insert(tk.END, m.group(2), "bold")
            pos = m.end()
        if pos < len(text):
            t.insert(tk.END, text[pos:], base_tag)

    # ── AutoAction ─────────────────────────────────────────────────

    def launch_autoaction(self, queue_dirs: list[Path] | None = None) -> bool:
        aa_dir = resource_path("AutoAction")
        exe = aa_dir / "AutoAction-GUI.exe"
        script = aa_dir / "autoaction_gui.py"
        bat = aa_dir / "run.bat"

        folder_args: list[str] = []
        if queue_dirs:
            folder_args = [str(path.resolve()) for path in queue_dirs if path.is_dir()]
        elif self.root_folder and self.root_folder.is_dir():
            folder_args = [str(self.root_folder.resolve())]

        try:
            if exe.is_file():
                self._launch_detached([str(exe), *folder_args], cwd=aa_dir)
                return True
            if script.is_file() and not getattr(sys, "frozen", False):
                self._launch_detached([sys.executable, str(script), *folder_args], cwd=aa_dir)
                return True
            if bat.is_file():
                self._launch_detached(["cmd.exe", "/c", str(bat), *folder_args], cwd=aa_dir)
                return True
            messagebox.showerror(
                APP_NAME,
                f"АвтоЭкшен не найден.\n\nОжидается папка:\n{aa_dir}",
                parent=self,
            )
            return False
        except OSError as exc:
            messagebox.showerror(
                APP_NAME,
                f"Не удалось запустить АвтоЭкшен:\n{exc}",
                parent=self,
            )
            return False

    def _launch_detached(self, args: list[str], *, cwd: Path) -> None:
        if sys.platform == "win32":
            flags = (
                getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            )
            subprocess.Popen(args, cwd=str(cwd), close_fds=True, creationflags=flags)
        else:
            subprocess.Popen(args, cwd=str(cwd), close_fds=True, start_new_session=True)

    # ── About ──────────────────────────────────────────────────────

    def show_about(self) -> None:
        from version import APP_NAME, VERSION
        win = self._info_window(self, "О программе", 560, 400)
        t = self._scrolled_text(win)
        self._insert_md(t, f"""\
# {APP_NAME}

**Версия:** {VERSION}

## Описание

AutoRAW Compressor — инструмент пакетной обработки фотографий товаров.
Позволяет загрузить папку с RAW/JPEG-съёмками, настроить кадрирование
каждого снимка вручную и экспортировать результат в заданное разрешение.

## Основные возможности

- Загрузка папки с изображениями (RAW, JPEG, PNG, TIFF)
- Предпросмотр кадра в реальном времени
- Настройка позиции (X/Y), масштаба и поворота
- Автодетекция товара на снимке
- Цветокоррекция: Инструменты → Цветокор… (экспозиция, контраст, тени, света, чёрные, насыщенность, температура, оттенок)
- Эталонный референс для сравнения с образцом
- Пакетный экспорт выбранных кадров
- Тёмная / светлая / системная тема
- Мониторинг CPU / GPU / RAM / сети

## Репозиторий

`github.com/divangames/AutpRAW-Compressor`
""")
        ttk.Button(win, text="Закрыть", command=win.destroy).pack(pady=10)

    # ── Manual ─────────────────────────────────────────────────────

    def show_manual(self) -> None:
        win = self._info_window(self, "Инструкция", 700, 580)
        t = self._scrolled_text(win)
        self._insert_md(t, """\
# Инструкция пользователя

## 1. Загрузка папки

Введите путь в поле вверху или нажмите `📂` для выбора.
Перетащите папку или файл прямо в окно программы.
В дереве слева появится список подпапок — выберите нужную.

## 2. Выбор кадра

Миниатюры отображаются в правой панели.
Нажмите на миниатюру для выбора кадра.
Галочка на миниатюре включает / исключает кадр из экспорта.
Стрелки клавиатуры переключают между кадрами.

### Номер кадра (01–08)

При загрузке папки программа сопоставляет каждое фото с эталонами
`reference/Sneakers/search/1.jpg … 8.jpg` и назначает номер **по ракурсу**.
На бейдже миниатюры показывается номер и уверенность, например `03 · 78%`.

- Если в папке меньше 8 снимков, пропуски сохраняются (в статусе: `нет кадров: 3, 7`).
- Экспорт сохраняет файлы как `1.jpg`, `4.jpg`, … — без схлопывания номеров.

**Ручной выбор номера:** нажмите на бейдж миниатюры → выберите `01`…`08`.
Правило кадрирования, превью и эталон обновятся под выбранный номер.
Если номер уже занят другим фото — номера поменяются местами.
В меню: `—` — слот свободен; имя файла — кто занимает этот номер.

Перетаскивание миниатюр меняет порядок в списке; номера **01…08** и правила кропа пересчитываются по позиции.

## 3. Настройка кадра

**Мышь на холсте превью:**

- `Пробел` + зажатая ЛКМ — сдвиг рабочей зоны (курсор «ладонь»), как в Photoshop
- Зажатая ЛКМ — свободное перемещение объекта по X и Y
- `Alt` + ЛКМ — движение строго по оси X
- `Shift` + ЛКМ — движение строго по оси Y
- `Ctrl` + ЛКМ — поворот фотографии
- Колесо мыши — масштаб фото ±4%
- `Alt` + колесо — масштаб фото ±1% (точная настройка)
- `Ctrl` + колесо — зум рабочей зоны превью (50–250%), полосы прокрутки при увеличении

**Слайдеры панели управления:**

- **X / Y** — смещение кадра в пикселях холста
- **Масштаб** — зум от 0.2× до 3.0×
- **Поворот** — угол от −20° до +20°

**Кнопки:**
- `Сбросить кадр` — обнуляет все параметры текущего кадра
- `Сбросить папку` — обнуляет параметры всех кадров папки

## 4. Эталон (референс)

В правой панели вверху — виджет эталона.
Он автоматически подгружает изображение из папки `reference/<имя_папки>/`
в зависимости от выбранного кадра.

Структура папок:
```
Корень/
  Sneakers/       <- рабочие кадры
  reference/
    Sneakers/     <- эталоны (1.jpg = кадр 1, и т.д.)
```

Нажмите на виджет чтобы выбрать эталон вручную.
Нажмите `×` в углу виджета для сброса.

## 5. Цветокоррекция

**Инструменты → Цветокор…** — отдельное окно с настройками (экспозиция, контраст, тени, света, чёрные, насыщенность, температура, оттенок).
По умолчанию цветокор выключен — включите переключатель в заголовке окна.

`Сохранить` — применить настройки к текущему кадру.
`Применить к папке` — скопировать настройки на все кадры папки.

## 6. Экспорт

Нажмите `Экспорт` в верхней панели.
Экспортируются только кадры с активной галочкой.

**Настройки → Режим экспорта:**

- **Стандартная обувь** — для каждого NEF запускается дроплет `droplets/RAW.exe`
  (Photoshop + Camera Raw), сохраняется PNG полного разрешения в папке съёмки,
  затем AutoRAW кадрирует по полному кадру. Пост-дроплеты из `droplets/`.
  Цветокор из GUI не применяется (коррекция в RAW-дроплете). Прогресс: фазы «RAW» и «Кадрирование».
- **Тёмная обувь** — RAW-дроплет и пост-дроплеты из папки `droplets/Black Sneakers/`.
- **Тени +20** — тот же пайплайн, но первый RAW-этап идёт через
  `droplets/Shadow20/RAW.exe`; пост-дроплеты берутся из `droplets/`, как у режима «Стандартная обувь».
- **Фото без света** — тот же пайплайн, дроплеты из `droplets/Bracing Light/`
  (`RAW.exe` и `01_drop` / `02-03-04-08_drop` / `05-06-07_drop`).

После экспорта при необходимости включите **Дроплет** или **АвтоЭкшен** в меню **Инструменты → Включить инструменты**.
""")
        ttk.Button(win, text="Закрыть", command=win.destroy).pack(pady=10)

    # ── Changelog ──────────────────────────────────────────────────

    def show_changelog(self) -> None:
        win = self._info_window(self, "Что изменилось", 700, 560)
        t = self._scrolled_text(win)
        try:
            text = resource_path("CHANGELOG.md").read_text(encoding="utf-8")
        except Exception:
            text = "_Файл CHANGELOG.md не найден._"
        self._insert_md(t, text)
        ttk.Button(win, text="Закрыть", command=win.destroy).pack(pady=10)

    # ── Check updates ──────────────────────────────────────────────

    def _startup_update_check(self) -> None:
        def _worker() -> None:
            try:
                info = fetch_latest_update()
            except Exception as exc:
                if self._is_github_auth_error(str(exc)):
                    self.after(0, self._show_github_auth_toast)
                return
            if info is None:
                return
            if info.version in self._update_skipped_session:
                self.after(0, lambda: self._mark_update_ignored(info))
                return
            self.after(0, lambda: self._prompt_startup_update(info))

        threading.Thread(target=_worker, daemon=True).start()

    def _prompt_startup_update(self, info: UpdateInfo) -> None:
        if info.version in self._update_skipped_session:
            return

        def install() -> None:
            self._close_banner_toast()
            self._clear_pending_update()
            self._begin_update_install(info)

        def later() -> None:
            self._close_banner_toast()
            self._mark_update_ignored(info)

        self._show_update_available_toast(info, install, later)

    def _begin_update_install(self, info: UpdateInfo) -> None:
        self._close_banner_toast()
        self._close_update_check_win()
        self._clear_pending_update()
        ok, reason = can_install_update(info)
        if not ok:
            messagebox.showinfo(
                "Обновление",
                f"Доступна версия {info.version}.\n\n{reason}\n\nСкачать: {RELEASES_PAGE}",
                parent=self,
            )
            return

        win = self._info_window(self, "Обновление", 480, 200)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.after(200, lambda: win.attributes("-topmost", False))

        stage_var = tk.StringVar(value="Подготовка…")
        tk.Label(win, textvariable=stage_var, bg=FIG_BG, fg=FIG_TEXT, font=("Segoe UI", 10)).pack(pady=(20, 8))
        progress_var = tk.DoubleVar(value=0)
        ttk.Progressbar(win, variable=progress_var, maximum=100, length=420).pack(pady=(0, 6))
        detail_var = tk.StringVar(value="")
        tk.Label(win, textvariable=detail_var, bg=FIG_BG, fg=FIG_TEXT2, font=("Segoe UI", 9)).pack()

        def on_progress(stage_key: str, pct: float, detail: str) -> None:
            labels = {
                "download": "Скачивание обновления",
                "extract": "Распаковка архива",
                "apply": "Установка файлов",
            }
            label = labels.get(stage_key, "Обновление")

            def _ui() -> None:
                stage_var.set(label)
                progress_var.set(max(0, min(100, pct)))
                detail_var.set(detail)

            self.after(0, _ui)

        def _finish_apply() -> None:
            try:
                win.destroy()
            except Exception:
                pass
            try:
                self.quit()
            except Exception:
                pass

        def _worker() -> None:
            try:
                run_update(info, on_progress=on_progress)
            except Exception as exc:
                err = str(exc)

                def _fail() -> None:
                    try:
                        win.destroy()
                    except Exception:
                        pass
                    messagebox.showerror("Обновление", err, parent=self)

                self.after(0, _fail)
                return
            # run_update завершает процесс через os._exit; на случай сбоя — закрыть окно.
            self.after(0, _finish_apply)

        threading.Thread(target=_worker, daemon=True).start()

    def check_updates(self) -> None:
        """Проверка, скачивание и автоустановка обновления с GitHub."""
        self._close_banner_toast()
        self._close_update_check_win()
        win = self._info_window(self, "Обновление", 480, 240)
        self._update_check_win = win
        win.resizable(False, False)

        tk.Label(
            win,
            text="Проверка обновлений",
            bg=FIG_BG,
            fg=FIG_TEXT,
            font=("Segoe UI", 11, "bold"),
        ).pack(pady=(16, 4))

        stage_var = tk.StringVar(value="Подключаемся к GitHub…")
        tk.Label(win, textvariable=stage_var, bg=FIG_BG, fg=FIG_TEXT2, font=("Segoe UI", 10)).pack(pady=(0, 8))

        progress_var = tk.DoubleVar(value=0)
        bar = ttk.Progressbar(win, variable=progress_var, maximum=100, length=420)
        bar.pack(pady=(0, 6))

        detail_var = tk.StringVar(value="")
        tk.Label(win, textvariable=detail_var, bg=FIG_BG, fg=FIG_TEXT2, font=("Segoe UI", 9)).pack()

        btn_row = tk.Frame(win, bg=FIG_BG)
        btn_row.pack(pady=(14, 10))
        close_btn = ttk.Button(btn_row, text="Закрыть", command=win.destroy, state=tk.DISABLED)
        close_btn.pack(side=tk.LEFT, padx=(0, 6))
        install_btn = ttk.Button(
            btn_row,
            text="Установить",
            style="Accent.TButton",
            state=tk.DISABLED,
        )
        later_btn = ttk.Button(btn_row, text="Позже", state=tk.DISABLED)

        state: dict[str, object] = {"busy": True, "cancelled": False}
        choice_event = threading.Event()
        choice: dict[str, bool | None] = {"install": None}

        def set_ui(stage: str, pct: float, detail: str) -> None:
            stage_var.set(stage)
            progress_var.set(max(0, min(100, pct)))
            detail_var.set(detail)

        def enable_close() -> None:
            state["busy"] = False
            close_btn.config(state=tk.NORMAL)

        def show_install_actions(info: UpdateInfo) -> None:
            state["busy"] = False
            close_btn.pack_forget()

            def on_install() -> None:
                choice["install"] = True
                self._clear_pending_update()
                choice_event.set()
                self._close_update_check_win()
                self._begin_update_install(info)

            def on_later() -> None:
                choice["install"] = False
                self._mark_update_ignored(info)
                choice_event.set()
                set_ui("Отменено", 0, "Обновление не установлено.")
                install_btn.pack_forget()
                later_btn.pack_forget()
                close_btn.pack(side=tk.LEFT)
                close_btn.config(state=tk.NORMAL)

            install_btn.configure(command=on_install, state=tk.NORMAL)
            later_btn.configure(command=on_later, state=tk.NORMAL)
            install_btn.pack(side=tk.LEFT, padx=(0, 6))
            later_btn.pack(side=tk.LEFT)

        def on_progress(stage_key: str, pct: float, detail: str) -> None:
            labels = {
                "download": "Скачивание обновления",
                "extract": "Распаковка архива",
                "apply": "Установка файлов",
            }
            label = labels.get(stage_key, "Обновление")
            self.after(0, lambda: set_ui(label, pct, detail))

        def _worker() -> None:
            try:
                self.after(0, lambda: set_ui("Проверка обновлений", 0, "Запрос к GitHub…"))
                info = fetch_latest_update()
                if info is None:
                    self.after(
                        0,
                        lambda: set_ui(
                            "Актуальная версия",
                            100,
                            f"Установлено: {version_string()}",
                        ),
                    )
                    self.after(0, enable_close)
                    return

                ok, reason = can_install_update(info)
                if not ok:
                    self.after(
                        0,
                        lambda: set_ui(
                            "Доступно обновление",
                            0,
                            f"{info.version} — {info.asset_name}\n{reason}",
                        ),
                    )
                    self.after(
                        0,
                        lambda: messagebox.showinfo(
                            "Обновление",
                            f"Доступна версия {info.version}.\n\n{reason}\n\nСкачать: {RELEASES_PAGE}",
                            parent=self,
                        ),
                    )
                    self.after(0, enable_close)
                    return

                size_hint = f" ({info.size // (1024 * 1024)} МБ)" if info.size else " (~40 МБ)"
                self.after(
                    0,
                    lambda: set_ui(
                        "Доступно обновление",
                        0,
                        f"Версия {info.version}{size_hint}\n\n"
                        f"Сейчас: {version_string()}",
                    ),
                )
                self.after(0, lambda: show_install_actions(info))
                choice_event.wait(timeout=600)
                return

            except Exception as exc:
                err = str(exc)

                def _fail() -> None:
                    if self._is_github_auth_error(err):
                        try:
                            win.destroy()
                        except Exception:
                            pass
                        self._show_github_auth_toast()
                        return
                    set_ui("Ошибка", 0, err)
                    messagebox.showerror("Обновление", err, parent=self)
                    enable_close()

                self.after(0, _fail)

        def _on_close() -> None:
            if state["busy"]:
                return
            self._update_check_win = None
            win.destroy()

        def _on_destroy() -> None:
            self._update_check_win = None
            if not choice_event.is_set():
                choice_event.set()

        win.protocol("WM_DELETE_WINDOW", _on_close)
        win.bind("<Destroy>", lambda _e: _on_destroy(), add="+")
        threading.Thread(target=_worker, daemon=True).start()

    def show_hotkeys(self) -> None:
        win = tk.Toplevel(self)
        win.title("Управление и горячие клавиши")
        win.geometry("560x460")
        win.resizable(False, False)
        win.configure(bg=FIG_BG)
        win.transient(self)
        win.grab_set()
        self._prepare_dialog_window(win)

        # ── Header ────────────────────────────────────────────────────
        hdr = tk.Frame(win, bg=FIG_PANEL)
        hdr.pack(fill=tk.X)
        tk.Frame(hdr, bg=FIG_ACCENT, width=4).pack(side=tk.LEFT, fill=tk.Y)
        tk.Label(hdr, text="Управление и горячие клавиши",
                 bg=FIG_PANEL, fg=FIG_TEXT,
                 font=("Segoe UI", 11, "bold"),
                 padx=16, pady=12).pack(side=tk.LEFT)
        tk.Frame(win, bg=FIG_BORDER, height=1).pack(fill=tk.X)

        # ── Content ───────────────────────────────────────────────────
        scroll_frame = tk.Frame(win, bg=FIG_BG)
        scroll_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=12)

        SECTIONS: list[tuple[str | None, list[tuple[str, str]]]] = [
            ("Холст — перемещение", [
                ("Пробел + ЛКМ",        "Сдвиг рабочей зоны (ладонь)"),
                ("ЛКМ (тянуть)",        "Свободное перемещение объекта"),
                ("Alt + ЛКМ",           "Движение строго по оси X"),
                ("Shift + ЛКМ",         "Движение строго по оси Y"),
                ("Ctrl + ЛКМ",          "Поворот фотографии"),
                ("← → ↑ ↓",            "Сдвиг на 1 px"),
            ]),
            ("Холст — масштаб", [
                ("Колесо мыши",         "Масштаб фото  ±4%"),
                ("Alt + колесо мыши",   "Точный масштаб фото  ±1%"),
                ("Ctrl + колесо мыши",  "Зум рабочей зоны превью  ±10%"),
            ]),
            ("Миниатюры", [
                ("Клик по миниатюре",   "Выбрать кадр"),
                ("Колесо мыши",         "Прокрутка списка кадров"),
            ]),
            ("Прочее", [
                ("F1",                  "Эта справка"),
            ]),
        ]

        for section_title, rows in SECTIONS:
            # section header
            sec_row = tk.Frame(scroll_frame, bg=FIG_BG)
            sec_row.pack(fill=tk.X, pady=(10, 4))
            tk.Frame(sec_row, bg=FIG_ACCENT, width=3, height=13).pack(side=tk.LEFT, padx=(0, 7))
            tk.Label(sec_row, text=(section_title or "").upper(),
                     bg=FIG_BG, fg=FIG_TEXT2,
                     font=("Segoe UI", 8, "bold")).pack(side=tk.LEFT, anchor="w")

            for key_text, desc_text in rows:
                row = tk.Frame(scroll_frame, bg=FIG_BG)
                row.pack(fill=tk.X, pady=2)

                # Key badge
                badge = tk.Frame(row, bg=FIG_PANEL,
                                 highlightthickness=1, highlightbackground=FIG_BORDER)
                badge.pack(side=tk.LEFT)
                tk.Label(badge, text=key_text, bg=FIG_PANEL, fg=FIG_TEXT,
                         font=("Segoe UI", 9, "bold"),
                         padx=10, pady=3, width=22, anchor="w").pack()

                # Description
                tk.Label(row, text=desc_text, bg=FIG_BG, fg=FIG_TEXT2,
                         font=("Segoe UI", 9), padx=14).pack(side=tk.LEFT, anchor="w")

        # ── Footer ────────────────────────────────────────────────────
        tk.Frame(win, bg=FIG_BORDER, height=1).pack(fill=tk.X)
        foot = tk.Frame(win, bg=FIG_PANEL)
        foot.pack(fill=tk.X, padx=20, pady=10)
        ttk.Button(foot, text="Закрыть", command=win.destroy).pack(side=tk.RIGHT)

    # ── modifier helpers ──────────────────────────────────────────────
    @staticmethod
    def _mod_alt(state: int)   -> bool: return bool(state & 0x20000)   # Windows Alt
    @staticmethod
    def _mod_shift(state: int) -> bool: return bool(state & 0x0001)
    @staticmethod
    def _mod_ctrl(state: int)  -> bool: return bool(state & 0x0004)

    def _typing_focus_active(self) -> bool:
        widget = self.focus_get()
        while widget is not None:
            if widget.winfo_class() in ("Entry", "TEntry", "Text", "Spinbox", "TSpinbox"):
                return True
            widget = widget.master
        return False

    def _bind_entry_editing(self, entry: tk.Widget) -> None:
        """Ctrl+C/V/A/X и контекстное меню; keycode — для русской раскладки Windows."""
        def _has_selection() -> bool:
            try:
                return bool(entry.selection_present())
            except tk.TclError:
                return False

        def _copy(_event: tk.Event | None = None) -> str:
            try:
                if _has_selection():
                    entry.clipboard_clear()
                    entry.clipboard_append(entry.selection_get())
            except tk.TclError:
                pass
            return "break"

        def _paste(_event: tk.Event | None = None) -> str:
            try:
                text = entry.clipboard_get()
                if _has_selection():
                    entry.delete("sel.first", "sel.last")
                entry.insert(tk.INSERT, text)
            except tk.TclError:
                pass
            return "break"

        def _cut(_event: tk.Event | None = None) -> str:
            _copy()
            try:
                if _has_selection():
                    entry.delete("sel.first", "sel.last")
            except tk.TclError:
                pass
            return "break"

        def _select_all(_event: tk.Event | None = None) -> str:
            entry.select_range(0, tk.END)
            entry.icursor(tk.END)
            return "break"

        def _on_control_key(event: tk.Event) -> str | None:
            if event.keycode == 65:
                return _select_all()
            if event.keycode == 67:
                return _copy()
            if event.keycode == 86:
                return _paste()
            if event.keycode == 88:
                return _cut()
            return None

        for seq, handler in (
            ("<Control-KeyPress>", _on_control_key),
            ("<Control-v>", _paste), ("<Control-V>", _paste),
            ("<Control-c>", _copy), ("<Control-C>", _copy),
            ("<Control-x>", _cut), ("<Control-X>", _cut),
            ("<Control-a>", _select_all), ("<Control-A>", _select_all),
            ("<Shift-Insert>", _paste), ("<Control-Insert>", _copy),
        ):
            entry.bind(seq, handler)

        menu = tk.Menu(entry, tearoff=0, bg=FIG_PANEL, fg=FIG_TEXT, activebackground=FIG_PANEL_L)
        menu.add_command(label="Вырезать", command=lambda: _cut())
        menu.add_command(label="Копировать", command=lambda: _copy())
        menu.add_command(label="Вставить", command=lambda: _paste())
        menu.add_separator()
        menu.add_command(label="Выделить всё", command=lambda: _select_all())

        def _popup(event: tk.Event) -> str:
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()
            return "break"

        entry.bind("<Button-3>", _popup)
        entry.bind("<Button-1>", lambda _e: entry.focus_set(), add="+")

    def _update_preview_cursor(self) -> None:
        if not hasattr(self, "preview"):
            return
        if self._preview_panning:
            self.preview.configure(cursor="fleur")
        elif self._space_held:
            self.preview.configure(cursor="hand2")
        else:
            self.preview.configure(cursor="")

    def _preview_space_press(self, event: tk.Event) -> str | None:
        if self._typing_focus_active():
            return None
        self._space_held = True
        self._update_preview_cursor()
        return "break"

    def _preview_space_release(self, event: tk.Event) -> str | None:
        if self._typing_focus_active():
            return None
        self._space_held = False
        if not self._preview_panning:
            self._update_preview_cursor()
        return "break"

    def start_drag(self, event: tk.Event) -> None:
        self.preview.focus_set()
        if self._space_held:
            self.preview.scan_mark(event.x, event.y)
            self._preview_panning = True
            self.drag_start = None
            self._update_preview_cursor()
            return
        state = self.current()
        if not state:
            return
        self.drag_start = (event.x, event.y, state.offset_x, state.offset_y, state.rotation)

    def stop_drag(self, _event: tk.Event) -> None:
        if self._preview_panning:
            self._preview_panning = False
            self.drag_start = None
            self._update_preview_cursor()
            return
        self.drag_start = None

    def drag_preview(self, event: tk.Event) -> None:
        if self._preview_panning:
            self.preview.scan_dragto(event.x, event.y, gain=1)
            return
        if not self.drag_start:
            return
        start_x, start_y, base_x, base_y, base_rot = self.drag_start
        display_w, display_h = self._preview_display_size()
        scale_x = CANVAS_SIZE[0] / display_w
        scale_y = CANVAS_SIZE[1] / display_h
        dx = (event.x - start_x) * scale_x
        dy = (event.y - start_y) * scale_y

        if self._mod_ctrl(event.state):
            # Ctrl + drag → rotate (horizontal distance = degrees)
            rot_delta = (event.x - start_x) * 40.0 / max(1, self.preview.winfo_width())
            self.rotation.set(max(-20.0, min(20.0, base_rot + rot_delta)))
        elif self._mod_alt(event.state):
            # Alt + drag → X-axis only
            self.offset_x.set(base_x + dx)
            self.offset_y.set(base_y)
        elif self._mod_shift(event.state):
            # Shift + drag → Y-axis only
            self.offset_x.set(base_x)
            self.offset_y.set(base_y + dy)
        else:
            # Plain drag → free XY
            self.offset_x.set(base_x + dx)
            self.offset_y.set(base_y + dy)
        self.update_current()

    def mousewheel_zoom(self, event: tk.Event) -> None:
        if self._mod_ctrl(event.state):
            step = WORKSPACE_ZOOM_STEP if event.delta > 0 else -WORKSPACE_ZOOM_STEP
            self.preview_workspace_scale = max(
                WORKSPACE_ZOOM_MIN,
                min(WORKSPACE_ZOOM_MAX, self.preview_workspace_scale + step),
            )
            self.render_preview()
            state = self.current()
            if state:
                folder_text = self.selected_folder.name if self.selected_folder else ""
                match_text = ""
                if state.match_score is not None:
                    confidence = max(0, min(99, int(round((1.0 - state.match_score) * 100))))
                    match_text = f" · авто {confidence}%"
                self.info_var.set(
                    f"📁  {folder_text}\n"
                    f"🖼  {state.frame}{match_text} — {state.path.name}\n"
                    f"⌨  Стрелки / колесо · Пробел+ЛКМ — сдвиг зоны · Ctrl+колесо — "
                    f"{int(self.preview_workspace_scale * 100)}%"
                )
            return

        # Alt + wheel → fine image zoom (1%); plain wheel → image zoom (4%)
        if self._mod_alt(event.state):
            delta = 0.01 if event.delta > 0 else -0.01
        else:
            delta = 0.04 if event.delta > 0 else -0.04
        self.zoom.set(max(ZOOM_MIN, min(ZOOM_MAX, self.zoom.get() + delta)))
        self.update_current()

    def nudge_current(self, dx: float, dy: float) -> str:
        state = self.current()
        if not state:
            return "break"
        state.offset_x += dx
        state.offset_y += dy
        state.thumb_cache = None
        self._updating_controls = True
        self.offset_x.set(state.offset_x)
        self.offset_y.set(state.offset_y)
        self._updating_controls = False
        persist_frame_layout(state)
        self.render_preview()
        return "break"

    def reset_current(self) -> None:
        state = self.current()
        if not state:
            return
        state.offset_x = 0.0
        state.offset_y = 0.0
        state.zoom = 1.0
        state.rotation = 0.0
        state.thumb_cache = None
        persist_frame_layout(state)
        self.select_frame(self.selected_index, save_previous=False)

    def reset_folder(self) -> None:
        for state in self.current_frames():
            state.offset_x = 0.0
            state.offset_y = 0.0
            state.zoom = 1.0
            state.rotation = 0.0
            state.thumb_cache = None
            persist_frame_layout(state)
        self.select_frame(self.selected_index, save_previous=False)

    def export_checked(self) -> None:
        self._save_controls_to_current()
        if self.loading_frames:
            messagebox.showwarning(APP_NAME, "Дождитесь окончания загрузки превью")
            return
        checked_folders = [state.path for state in self.folder_states.values() if state.checked]
        if not checked_folders:
            messagebox.showerror(APP_NAME, "Нет отмеченных папок для экспорта")
            return

        self.load_token += 1
        token = self.load_token
        self._export_token = token
        self._export_job.reset()
        self._set_export_controls(True)
        use_autoaction = bool(self.use_autoaction_var.get())
        use_droplets = bool(self.use_droplet_var.get()) and not use_autoaction
        export_mode = self._export_mode_choice
        # Цветокор GUI на экспорт не идёт — коррекция внутри RAW-дроплета режима.
        use_colorcor = False
        if self._thumb_reorder_busy:
            self._stop_thumb_reorder_progress()
        self.progress_bar.stop()
        self.progress_bar.configure(mode="determinate")
        self._begin_folder_export_ui(checked_folders)
        n_folders = len(checked_folders)
        root_hint = self.root_folder.name if self.root_folder else ""
        resumed_count = 0
        if is_raw_export_mode(export_mode):
            resumed_count = sum(
                1
                for folder in checked_folders
                if _has_export_checkpoint(folder, export_mode)
            )
        if resumed_count:
            resume_note = f" · resume: {resumed_count}"
        else:
            resume_note = ""
        self.set_progress(
            0,
            (
                f"{n_folders} папок · {root_hint}{resume_note}"
                if root_hint
                else f"Готовлю экспорт...{resume_note}"
            ),
        )
        mode_label = EXPORT_MODE_LABELS.get(export_mode, export_mode)
        self._send_zona(
            f"🚀 <b>Экспорт запущен</b>\n"
            f"Папок: {n_folders}\n"
            f"Режим: {mode_label}"
            + (f"\nResume-папок: {resumed_count}" if resumed_count else "")
        )
        threading.Thread(
            target=self.export_worker,
            args=(token, checked_folders, use_droplets, use_colorcor, use_autoaction, export_mode),
            daemon=True,
        ).start()

    def export_worker(
        self,
        token: int,
        checked_folders: list[Path],
        use_droplets: bool,
        use_colorcor: bool,
        use_autoaction: bool,
        export_mode: str = "new",
    ) -> None:
        try:
            self._export_folders(token, checked_folders, use_droplets, use_colorcor, use_autoaction, export_mode)
        except Exception as exc:
            self.worker_events.put(("export_error", token, str(exc)))

    def _export_folders(
        self,
        token: int,
        checked_folders: list[Path],
        use_droplets: bool,
        use_colorcor: bool,
        use_autoaction: bool,
        export_mode: str = "new",
    ) -> None:
        exported = 0
        droplet_processed = 0
        exported_dirs: list[Path] = []
        label_products = _load_outmax_label_products()
        outmax_catalog_data = load_catalog() if label_products else None
        job = self._export_job
        new_export = is_raw_export_mode(export_mode)
        droplets_dir = droplets_dir_for_export_mode(export_mode)
        raw_droplet = raw_droplet_for_export_mode(export_mode)
        raw_droplet_warned = False
        folder_errors: list[str] = []
        stage_timings: dict[str, float] = {"raw": 0.0, "crop": 0.0, "droplet": 0.0}
        total_units = 0
        folder_units: dict[Path, int] = {}

        def work_units_for_folder(folder: Path) -> int:
            folder_state = self.folder_states.get(folder)
            if not folder_state:
                return 1
            output_dir = folder / folder.name
            export_state = (
                _load_export_state_for_mode(output_dir, export_mode)
                if new_export and output_dir.exists()
                else {}
            )
            raw_outputs_state = _state_raw_outputs(export_state) if export_state else {}
            exported_outputs = (
                {name for name in _state_files(export_state, "exported_outputs") if (output_dir / name).is_file()}
                if export_state
                else set()
            )
            droplet_outputs = (
                {name for name in _state_files(export_state, "droplet_outputs") if (output_dir / name).is_file()}
                if export_state
                else set()
            )
            if folder_state.frames is None:
                source_paths = direct_image_files(folder)[:8]
                units = len(source_paths) * 2
                return max(1, units)
            checked_frames = [frame for frame in folder_state.frames if frame.checked]
            if not checked_frames:
                return 1
            nef_paths = {
                nef
                for frame in checked_frames
                if (nef := nef_source_path(frame)) is not None
            }
            pending_nef_count = 0
            for nef in nef_paths:
                cached_png = raw_outputs_state.get(_nef_state_key(nef))
                if not cached_png or not Path(cached_png).is_file():
                    pending_nef_count += 1
            pending_frame_count = sum(
                1
                for frame in checked_frames
                if export_name_for_frame(frame) not in exported_outputs
            )
            units = pending_nef_count + pending_frame_count
            if use_droplets:
                pending_droplets = 0
                for frame in checked_frames:
                    if frame.frame not in DROPLET_BY_FRAME:
                        continue
                    export_name = export_name_for_frame(frame)
                    if new_export and export_name in droplet_outputs and (output_dir / export_name).is_file():
                        continue
                    pending_droplets += 1
                units += pending_droplets
            return max(1, units)

        for folder in checked_folders:
            units = work_units_for_folder(folder)
            folder_units[folder.resolve()] = units
            total_units += units
        total_units = max(1, total_units)
        done_units = 0
        aspect = target_aspect(REFERENCE_DIR)

        def stop_now() -> bool:
            return job.should_stop(token, self.load_token)

        def report_progress(label: str) -> None:
            active = job.active_elapsed()
            eta = (active / max(1, done_units) * max(0, total_units - done_units)) if done_units else 0.0
            pause_note = " · пауза" if job.paused else ""
            self.worker_events.put(("progress", token, done_units, total_units, f"{label}{pause_note}", eta))

        folder_warnings: list[str] = []
        warn = folder_warnings.append

        def run_folder_droplets(
            folder_exports: list[tuple[Path, str]],
            folder_name: str,
            folder_stage_timings: dict[str, float],
            exported_outputs: set[str],
            droplet_outputs: set[str],
            persist: Callable[[], None],
            advance_folder: Callable[[str], None],
        ) -> None:
            nonlocal droplet_processed, done_units
            grouped: dict[str, list[Path]] = {}
            for path, frame in folder_exports:
                if path.name not in droplet_outputs:
                    grouped.setdefault(DROPLET_BY_FRAME[frame], []).append(path)

            def run_post(exe: Path, paths: list[Path]) -> None:
                nonlocal droplet_processed, done_units
                before = {path: path.stat() for path in paths}
                # Photoshop edits JPEGs in place. A retry must start from a clean crop
                # if the process stops after writing only part of its output.
                exported_outputs.difference_update(path.name for path in paths)
                persist()
                report_progress(f"Дроплет {exe.name}: {folder_name} ({len(paths)} файлов)")
                started = time.monotonic()
                try:
                    result = run_droplet_subprocess([str(exe), *map(str, paths)])
                except OSError as exc:
                    warn(f"Не удалось запустить {exe.name}: {exc}")
                    return
                finally:
                    elapsed = time.monotonic() - started
                    stage_timings["droplet"] += elapsed
                    folder_stage_timings["droplet"] += elapsed

                if result.returncode not in (0, 1) or (result.returncode == 1 and result.stderr):
                    warn(f"Ошибка дроплета {exe.name}: {result.stderr or result.stdout or result.returncode}")
                    if len(paths) > 1 and result.stderr == "timeout":
                        for path in paths:
                            if stop_now():
                                break
                            # Only retry untouched files in place after a batch timeout.
                            if not path.is_file():
                                continue
                            stat = path.stat()
                            if (stat.st_mtime_ns, stat.st_size) == (before[path].st_mtime_ns, before[path].st_size):
                                run_post(exe, [path])
                    return
                for path in paths:
                    if not wait_for_output_stable(path, before[path]) or not path.is_file():
                        continue
                    after = path.stat()
                    changed = (after.st_mtime_ns, after.st_size) != (before[path].st_mtime_ns, before[path].st_size)
                    if not after.st_size or (result.returncode == 1 and not changed):
                        continue
                    exported_outputs.add(path.name)
                    droplet_outputs.add(path.name)
                    persist()
                    droplet_processed += 1
                    done_units += 1
                    advance_folder(exe.name)

            for name in DROPLET_RUN_ORDER:
                if stop_now():
                    return
                paths = grouped.get(name)
                if paths:
                    run_post(droplets_dir / name, paths)

        def run_raw_droplet(nef_path: Path, folder_stage_timings: dict[str, float]) -> Path | None:
            nonlocal raw_droplet_warned
            if not raw_droplet.is_file():
                if not raw_droplet_warned:
                    warn(f"Дроплет RAW не найден:\n{raw_droplet}")
                    raw_droplet_warned = True
                return None
            folder = nef_path.parent
            before = _snapshot_pngs(folder)
            try:
                stage_started = time.monotonic()
                result = run_droplet_subprocess([str(raw_droplet), str(nef_path)])
                elapsed = time.monotonic() - stage_started
                stage_timings["raw"] += elapsed
                folder_stage_timings["raw"] += elapsed
            except Exception as exc:
                warn(f"Не удалось запустить {RAW_DROPLET_NAME} для {nef_path.name}:\n{exc}")
                return None
            stderr_text = (result.stderr or "").strip()
            if result.returncode not in (0, 1) or (result.returncode == 1 and stderr_text):
                warn(
                    f"Дроплет {RAW_DROPLET_NAME} для {nef_path.name}:\n"
                    f"{stderr_text or result.stdout or f'code {result.returncode}'}"
                )
                return None
            png_path = _find_droplet_png(before, folder, timeout_s=RAW_PNG_TIMEOUT_S)
            if png_path is None:
                warn(f"После {RAW_DROPLET_NAME} не найден PNG для {nef_path.name}")
                return None
            try:
                deadline = time.monotonic() + RAW_PNG_TIMEOUT_S
                stable_since: float | None = None
                last_key: tuple[int, int] | None = None
                while time.monotonic() < deadline:
                    if not png_path.is_file():
                        stable_since = None
                        last_key = None
                        time.sleep(0.2)
                        continue
                    st = png_path.stat()
                    key = (st.st_mtime_ns, st.st_size)
                    if st.st_size <= 0:
                        stable_since = None
                        last_key = key
                        time.sleep(0.2)
                        continue
                    if key == last_key:
                        if stable_since is None:
                            stable_since = time.monotonic()
                        elif time.monotonic() - stable_since >= RAW_PNG_STABLE_QUIET_S:
                            break
                    else:
                        stable_since = None
                    last_key = key
                    time.sleep(0.2)
                else:
                    warn(f"PNG после {RAW_DROPLET_NAME} не стабилизировался для {nef_path.name}")
                    return None
            except OSError as exc:
                warn(f"PNG после {RAW_DROPLET_NAME} не стабилизировался для {nef_path.name}:\n{exc}")
                return None
            return png_path

        def export_folder(folder: Path) -> None:
            nonlocal done_units, exported
            folder_state = self.folder_states[folder]
            load_failed = False
            intermediate_pngs: set[Path] = set()

            folder_key = folder.resolve()
            folder_total = folder_units.get(folder_key, 1)
            folder_done = 0
            folder_stage_timings: dict[str, float] = {"raw": 0.0, "crop": 0.0, "droplet": 0.0}

            def advance_folder(label: str) -> None:
                nonlocal folder_done
                folder_done += 1
                pct = (folder_done / folder_total * 100) if folder_total else 0
                self.worker_events.put(
                    ("folder_export", token, folder_key, "active", pct, label)
                )

            self.worker_events.put(
                ("folder_export", token, folder_key, "active", 0, folder.name)
            )

            frames = folder_state.frames
            if frames is None:
                paths = direct_image_files(folder)[:8]
                export_profile = LOAD_PROFILES["standard"]
                loaded: list[tuple[Path, Image.Image]] = []
                for path in paths:
                    if stop_now():
                        break
                    report_progress(f"Открываю {folder.name}\\{path.name}")
                    try:
                        loaded.append((path, _open_preview_for_profile(path, export_profile)))
                    except Exception as exc:
                        load_failed = True
                        warn(f"Не удалось открыть {path.name}:\n{exc}")
                    done_units += 1
                    advance_folder(path.name)
                if stop_now():
                    return
                frames = build_frame_states(loaded, aspect, export_profile)
                if not load_failed:
                    folder_state.frames = frames

            checked_frames = [frame for frame in frames if frame.checked]
            if not checked_frames:
                if load_failed or not frames:
                    raise ValueError("Нет доступных кадров для экспорта")
                self.worker_events.put(("folder_export", token, folder_key, "skipped", 0, "Пропущено"))
                return

            for frame in checked_frames:
                ensure_frame_crop(frame, aspect)

            output_dir = folder / folder.name
            output_dir.mkdir(parents=True, exist_ok=True)
            folder_exported = 0
            folder_droplet_exports: list[tuple[Path, str]] = []
            export_state = _load_export_state_for_mode(output_dir, export_mode)
            raw_outputs_state = _state_raw_outputs(export_state)
            exported_outputs = {
                name for name in _state_files(export_state, "exported_outputs") if (output_dir / name).is_file()
            }
            droplet_outputs = {
                name for name in _state_files(export_state, "droplet_outputs") if (output_dir / name).is_file()
            }

            def persist_export_state() -> None:
                export_state["export_mode"] = export_mode
                _state_set_files(export_state, "exported_outputs", exported_outputs)
                _state_set_files(export_state, "droplet_outputs", droplet_outputs)
                _save_export_state(output_dir, export_state)

            acr_outputs: dict[Path, Path] = {}
            if new_export:
                nef_frames: dict[Path, list[FrameState]] = {}
                for frame in checked_frames:
                    nef_path = nef_source_path(frame)
                    if nef_path is None:
                        warn(f"Нет NEF для кадра {frame.path.name}")
                        continue
                    nef_frames.setdefault(nef_path, []).append(frame)

                raw_total = len(nef_frames)
                raw_done = 0
                for nef_path in sorted(nef_frames, key=lambda p: p.name.lower()):
                    if stop_now():
                        break
                    raw_done += 1
                    report_progress(f"RAW: {raw_done}/{raw_total} — {folder.name}\\{nef_path.name}")
                    nef_key = _nef_state_key(nef_path)
                    png_path: Path | None = None
                    cached_png = raw_outputs_state.get(nef_key)
                    if cached_png:
                        cached_path = Path(cached_png)
                        if cached_path.is_file():
                            png_path = cached_path
                    if png_path is None:
                        png_path = run_raw_droplet(nef_path, folder_stage_timings)
                        if png_path is not None:
                            raw_outputs_state[nef_key] = str(png_path)
                            persist_export_state()
                    done_units += 1
                    advance_folder(nef_path.name)
                    if png_path is not None:
                        acr_outputs[nef_path] = png_path
                        if png_path.parent.resolve() == folder_key and png_path.suffix.lower() == ".png":
                            intermediate_pngs.add(png_path)

                crop_total = len(checked_frames)
                crop_done = 0
                png_size_cache: dict[Path, tuple[int, int]] = {}
                for frame in checked_frames:
                    if stop_now():
                        break
                    crop_done += 1
                    nef_path = nef_source_path(frame)
                    png_path = acr_outputs.get(nef_path) if nef_path else None
                    export_name = export_name_for_frame(frame)
                    report_progress(f"Кадрирование: {crop_done}/{crop_total} — {export_name}")
                    output_path = output_dir / export_name
                    if export_name in exported_outputs and output_path.is_file():
                        folder_droplet_exports.append((output_path, frame.frame))
                        folder_exported += 1
                        exported += 1
                        continue
                    if png_path is None or not png_path.is_file():
                        done_units += 1
                        advance_folder(export_name)
                        continue
                    try:
                        full_size = png_size_cache.get(png_path)
                        if full_size is None:
                            with Image.open(png_path) as full_image_info:
                                full_size = ImageOps.exif_transpose(full_image_info).size
                            png_size_cache[png_path] = full_size
                    except Exception as exc:
                        warn(f"Не удалось открыть {png_path.name}:\n{exc}")
                        if nef_path is not None:
                            raw_outputs_state.pop(_nef_state_key(nef_path), None)
                            persist_export_state()
                        done_units += 1
                        advance_folder(export_name)
                        continue
                    scaled_crop = scale_crop_box(
                        frame.crop_box,
                        frame.image.size,
                        full_size,
                    )
                    stage_started = time.monotonic()
                    with _render_frame_from_path(frame, png_path, scaled_crop, CANVAS_SIZE) as output:
                        _save_export_jpeg(output, output_path)
                    elapsed = time.monotonic() - stage_started
                    stage_timings["crop"] += elapsed
                    folder_stage_timings["crop"] += elapsed
                    exported_outputs.add(export_name)
                    persist_export_state()
                    folder_droplet_exports.append((output_path, frame.frame))
                    exported += 1
                    folder_exported += 1
                    done_units += 1
                    advance_folder(export_name)

            if not stop_now() and use_droplets and folder_droplet_exports:
                run_folder_droplets(
                    folder_droplet_exports,
                    folder.name,
                    folder_stage_timings,
                    exported_outputs,
                    droplet_outputs,
                    persist_export_state,
                    advance_folder,
                )
            if stop_now():
                return
            if load_failed:
                raise ValueError(f"Часть исходных снимков не открылась. Сохранено JPEG: {folder_exported}")
            if folder_exported != len(checked_frames):
                raise ValueError(f"Сохранено кадров: {folder_exported} из {len(checked_frames)}")
            if use_droplets:
                missing = [path.name for path, _ in folder_droplet_exports if path.name not in droplet_outputs]
                if missing:
                    raise ValueError("Постобработка не завершена: " + ", ".join(missing))
            self._clear_folder_checkpoint_file(folder)
            for png_path in intermediate_pngs:
                try:
                    png_path.unlink(missing_ok=True)
                except OSError:
                    pass
            exported_dirs.append(output_dir)
            summary = _format_stage_timings_short(folder_stage_timings)
            detail = "\n".join([summary or "Готово", *folder_warnings])
            self.worker_events.put(("folder_export", token, folder_key, "done", 100, detail))

        for folder in checked_folders:
            if stop_now():
                break
            folder_warnings.clear()
            try:
                export_folder(folder)
            except Exception as exc:
                detail = "\n".join([str(exc), *folder_warnings])
                reason = folder_warnings[0] if folder_warnings else str(exc)
                folder_errors.append(f"{folder.name}: {reason}")
                self.worker_events.put(("folder_export", token, folder, "failed", 0, detail))

        if label_products and outmax_catalog_data and exported_dirs:
            renamed_dirs: list[Path] = []
            for export_dir in exported_dirs:
                renamed_dirs.append(label_export_dir(export_dir, outmax_catalog_data))
            exported_dirs = renamed_dirs

        active_elapsed = job.active_elapsed()
        cancelled = job.cancelled
        self.worker_events.put(
            (
                "export_done",
                token,
                exported,
                droplet_processed,
                active_elapsed,
                cancelled,
                use_autoaction,
                exported_dirs,
                stage_timings,
                folder_errors,
            )
        )

    def set_progress(self, value: float, text: str) -> None:
        self.progress_var.set(max(0, min(100, value)))
        self.progress_label.set(text)

    def _begin_folder_export_ui(self, folders: list[Path]) -> None:
        export_keys = {folder.resolve() for folder in folders}
        for key, row in self._folder_row_widgets.items():
            if key not in export_keys:
                continue
            row.pop("export_detail", None)
            row["var"].set(0)
            row["status_var"].set("В очереди")
            row["bar"].configure(style="ExportQueue.Horizontal.TProgressbar")
            row["status_lbl"].configure(fg=FIG_TEXT2)
            if not row["bar"].winfo_ismapped():
                row["bar"].pack(fill=tk.X)

    def _update_folder_export_row(
        self,
        folder: Path,
        *,
        status: str,
        percent: float = 0,
        text: str = "",
    ) -> None:
        key = folder.resolve()
        row = self._folder_row_widgets.get(key)
        if not row:
            return
        if not row["bar"].winfo_ismapped():
            row["bar"].pack(fill=tk.X)
        row["var"].set(max(0, min(100, percent)))
        if status == "queue":
            row["status_var"].set("В очереди")
            row["bar"].configure(style="ExportQueue.Horizontal.TProgressbar")
            row["status_lbl"].configure(fg=FIG_TEXT2)
        elif status == "active":
            row["status_var"].set(f"{min(100, int(percent))}%")
            row["bar"].configure(style="Horizontal.TProgressbar")
            row["status_lbl"].configure(fg=FIG_TEXT)
        elif status == "skipped":
            row["status_var"].set(text)
            row["status_lbl"].configure(fg=FIG_TEXT2)
        elif status == "failed":
            row["export_detail"] = text
            row["status_var"].set("Ошибка")
            row["bar"].configure(style="ExportQueue.Horizontal.TProgressbar")
            row["status_lbl"].configure(fg=FIG_TEXT)
        elif status == "done":
            row["export_detail"] = text
            row["var"].set(100)
            row["status_var"].set("Готово")
            row["bar"].configure(style="ExportDone.Horizontal.TProgressbar")
            row["status_lbl"].configure(fg=FIG_SUCCESS)

    def process_worker_events(self) -> None:
        while True:
            try:
                event = self.worker_events.get_nowait()
            except queue.Empty:
                break

            kind = event[0]
            if kind == "discover_done":
                _, token, folder, found, elapsed = event
                self.finish_discovery(token, folder, found, elapsed)
            elif kind == "add_folders_done":
                _, token, found, elapsed = event
                self.finish_add_folders(token, found, elapsed)
            elif kind == "frames_done":
                _, token, folder, frames, elapsed, *rest = event
                lazy_crop = bool(rest[0]) if rest else False
                self.finish_frames(token, folder, frames, elapsed, lazy_crop)
            elif kind == "crops_done":
                _, token, folder = event
                if token == self.load_token and folder == self.selected_folder:
                    self.render_thumbnails()
                    self.render_preview()
            elif kind == "swap_done":
                _, token, folder, from_index, to_index, ok = event
                self._finish_swap_frames(token, folder, from_index, to_index, ok=ok)
            elif kind == "swap_error":
                _, token, message = event
                if token == self._thumb_reorder_token:
                    self._stop_thumb_reorder_progress()
                    self.set_progress(self.progress_var.get(), f"Ошибка обмена кадров: {message}")
            elif kind == "progress":
                _, token, done, total, label, eta = event
                if token == self.load_token:
                    percent = (done / total * 100) if total else 0
                    eta_text = f", осталось ~{eta:.0f} сек" if eta else ""
                    self.set_progress(percent, f"{label} ({done}/{total}{eta_text})")
            elif kind == "folder_export":
                _, token, folder, status, percent, text = event
                if token != getattr(self, "_export_token", token):
                    continue
                self._update_folder_export_row(
                    folder,
                    status=status,
                    percent=percent,
                    text=text,
                )
            elif kind == "export_error":
                _, token, text = event
                if token == self._export_token:
                    self._set_export_controls(False)
                    self.set_progress(0, "Ошибка экспорта")
                    messagebox.showerror(APP_NAME, text)
            elif kind == "export_done":
                _, token, exported, droplet_processed, active_elapsed, cancelled, use_autoaction, exported_dirs, stage_timings, folder_errors = event
                if token != getattr(self, "_export_token", token):
                    continue
                self._set_export_controls(False)
                stage_lines = _format_stage_timings(stage_timings)
                if cancelled:
                    info = f"Экспорт отменён: {exported} файлов, рабочее время {active_elapsed:.1f} сек"
                    msg = f"Экспорт отменён.\nФайлов успело сохраниться: {exported}\nРабочее время: {active_elapsed:.1f} сек (без пауз)"
                    zona_title = "⏹ <b>Экспорт отменён</b>"
                elif folder_errors:
                    info = f"Экспорт завершён с ошибками · папок с ошибкой: {len(folder_errors)}"
                    msg = f"{info}\n" + "\n".join(folder_errors[:5])
                    if len(folder_errors) > 5:
                        msg += "\nПодробности доступны в меню каждой папки."
                    zona_title = "Экспорт завершён с ошибками"
                elif not exported_dirs:
                    info = msg = "Экспорт пропущен. Нет отмеченных кадров."
                    zona_title = "Экспорт пропущен"
                else:
                    info = f"Экспорт готов: {exported} файлов, рабочее время {active_elapsed:.1f} сек"
                    msg = f"Экспорт готов.\nФайлов: {exported}\nРабочее время: {active_elapsed:.1f} сек (без пауз)"
                    zona_title = "✅ <b>Экспорт завершён</b>"
                if droplet_processed:
                    info += f" (дроплет: {droplet_processed})"
                    msg += f"\nЧерез дроплеты обработано: {droplet_processed}"
                if stage_lines:
                    msg += "\n\nПо этапам:\n" + "\n".join(stage_lines)
                    info += " · этапы замерены"
                self.set_progress(100 if not cancelled else self.progress_var.get(), info)
                self.render_thumbnails()
                if folder_errors and not cancelled:
                    messagebox.showwarning(APP_NAME, msg)
                elif cancelled or not exported_dirs:
                    messagebox.showinfo(APP_NAME, msg)
                else:
                    self._show_export_success_toast(exported, active_elapsed, droplet_processed, stage_timings)
                    if use_autoaction and exported_dirs:
                        if self.launch_autoaction(exported_dirs):
                            info += " · АвтоЭкшен"
                            msg += f"\n\nЗапущен АвтоЭкшен с {len(exported_dirs)} папками в очереди."
                            self.set_progress(100, info)
                zona_text = f"{zona_title}\nФайлов: {exported}  |  Рабочее время: {active_elapsed:.1f} сек"
                if droplet_processed:
                    zona_text += f"\nДроплет: {droplet_processed}"
                if stage_lines:
                    zona_text += "\n" + "\n".join(stage_lines)
                if use_autoaction and exported_dirs and not cancelled and not folder_errors:
                    zona_text += f"\nАвтоЭкшен: {len(exported_dirs)} папок"
                self._send_zona(zona_text)
                if cancelled:
                    for folder in self.folder_states:
                        self._refresh_folder_checkpoint_badge(folder)
            elif kind == "warning":
                _, token, text = event
                if token == self.load_token:
                    messagebox.showwarning(APP_NAME, text)
            elif kind == "error":
                _, token, text = event
                if token == self.load_token:
                    self.loading_frames = False
                    self.set_progress(0, "Ошибка")
                    messagebox.showerror(APP_NAME, text)
                    self._send_zona(f"❌ <b>Ошибка экспорта</b>\n{text}")

        self.after(100, self.process_worker_events)


def main() -> int:
    folder: Path | None = None
    if len(sys.argv) > 1:
        raw_items = [arg for arg in sys.argv[1:] if arg.strip()]
        parsed: list[Path] = []
        for item in raw_items:
            cleaned = item.strip().strip('"').strip("{}").strip()
            if cleaned:
                parsed.append(Path(cleaned))
        for path in parsed:
            if path.exists():
                folder = path if path.is_dir() else path.parent
                break
        if folder is None and parsed:
            first = parsed[0]
            folder = first if first.suffix == "" else first.parent
    app = AutoRawGui(folder)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
