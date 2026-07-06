from __future__ import annotations

from autoraw_crop import Box, CANVAS_SIZE
from autoraw_gui import ZOOM_MIN, min_zoom_for_crop


def test_min_zoom_for_crop_allows_lower_zoom_on_small_crop() -> None:
    box = Box(100, 100, 250, 250)
    assert min_zoom_for_crop(box, (1200, 900), CANVAS_SIZE) == ZOOM_MIN


def test_min_zoom_for_crop_limits_zoom_on_large_crop() -> None:
    box = Box(0, 0, 900, 700)
    assert min_zoom_for_crop(box, (1000, 800), CANVAS_SIZE) > ZOOM_MIN
