from __future__ import annotations

import pytest

from build import set_version
from build.set_version import check_version, parse_version

from conftest import ROOT


def test_parse_version_normalizes_patch() -> None:
    version = parse_version("1.2.3.4.Beta")

    assert version.text == "1.2.3.04.Beta"
    assert version.numeric_tuple == "(1, 2, 3, 4)"


@pytest.mark.parametrize(
    "value",
    ("1.2.3", "1.2.3.4", "1.2.3.x.Alpha", "1.2.3.4.Alpha RC"),
)
def test_parse_version_rejects_invalid_values(value: str) -> None:
    with pytest.raises(ValueError):
        parse_version(value)


def test_update_version_rewrites_all_technical_files(tmp_path, monkeypatch) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "build").mkdir()
    (tmp_path / "src" / "version.py").write_text(
        "VERSION_MAJOR = 0\n"
        "VERSION_SEMI = 0\n"
        "VERSION_FEATURE = 1\n"
        "VERSION_PATCH = 2\n"
        'VERSION_CODENAME = "Alpha"\n',
        encoding="utf-8",
    )
    (tmp_path / "build" / "version_info.txt").write_text(
        "    filevers=(0, 0, 1, 2),\n"
        "    prodvers=(0, 0, 1, 2),\n"
        "StringStruct(u'FileVersion', u'0.0.1.02.Alpha')\n"
        "StringStruct(u'ProductVersion', u'0.0.1.02.Alpha')\n",
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text(
        "**Версия: 0.0.1.02.Alpha**\n"
        "Строка версии: `X.Y.Z.W.Codename` (сейчас **0.0.1.02.Alpha**).\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "README.md").write_text(
        "**Версия: 0.0.1.02.Alpha** (источник: version.py)\n",
        encoding="utf-8",
    )
    (tmp_path / "VERSION").write_text("0.0.1.02.Alpha\n", encoding="utf-8")
    monkeypatch.setattr(set_version, "ROOT", tmp_path)

    version = parse_version("1.2.3.4.Beta")
    changed = set_version.update_version(version)

    assert len(changed) == 5
    assert (tmp_path / "VERSION").read_text(encoding="utf-8") == "1.2.3.04.Beta\n"
    assert "VERSION_PATCH = 4" in (tmp_path / "src" / "version.py").read_text(encoding="utf-8")
    assert "filevers=(1, 2, 3, 4)" in (tmp_path / "build" / "version_info.txt").read_text(
        encoding="utf-8"
    )
    assert "**Версия: 1.2.3.04.Beta**" in (tmp_path / "README.md").read_text(
        encoding="utf-8"
    )
    assert set_version.check_version(version) == []


def test_project_version_files_are_synchronized() -> None:
    version = parse_version((ROOT / "VERSION").read_text(encoding="utf-8"))

    assert check_version(version) == []
