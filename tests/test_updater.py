from __future__ import annotations

import pytest

from updater import _pick_update_asset, is_newer_version, parse_version, update_cache_dir


def test_parse_version_splits_numbers_and_codename() -> None:
    nums, codename = parse_version("0.0.2.12.Alpha")
    assert nums == (0, 0, 2, 12)
    assert codename == "Alpha"


@pytest.mark.parametrize(
    ("latest", "current", "expected"),
    [
        ("0.0.2.13.Alpha", "0.0.2.12.Alpha", True),
        ("0.0.2.12.Alpha", "0.0.2.12.Alpha", False),
        ("0.0.1.99.Alpha", "0.0.2.00.Alpha", False),
        ("1.0.0.0.Alpha", "0.9.9.99.Alpha", True),
    ],
)
def test_is_newer_version(latest: str, current: str, expected: bool) -> None:
    assert is_newer_version(latest, current) is expected


def _release_with_assets(*names: str) -> dict:
    return {
        "assets": [
            {"name": name, "size": 1000 + i, "browser_download_url": f"https://example/{name}"}
            for i, name in enumerate(names)
        ]
    }


def test_pick_update_asset_prefers_zip_by_default() -> None:
    asset = _pick_update_asset(
        _release_with_assets("AutoRAWCompressor-1.msi", "AutoRAWCompressor-1.zip"),
    )
    assert asset is not None
    assert str(asset["name"]).endswith(".zip")


def test_pick_update_asset_prefers_msi_when_requested() -> None:
    asset = _pick_update_asset(
        _release_with_assets("AutoRAWCompressor-1.zip", "AutoRAWCompressor-1.msi"),
        prefer_msi=True,
    )
    assert asset is not None
    assert str(asset["name"]).endswith(".msi")


def test_update_cache_dir_is_under_user_config(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr("updater.user_config_dir", lambda: tmp_path / "cfg")
    cache = update_cache_dir()
    assert cache == tmp_path / "cfg" / "_update_cache"
    assert cache.is_dir()
