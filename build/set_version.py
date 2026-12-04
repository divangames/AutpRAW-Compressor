"""Синхронизация версии AutoRAW Compressor во всех технических файлах."""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class ProjectVersion:
    major: int
    semi: int
    feature: int
    patch: int
    codename: str

    @property
    def text(self) -> str:
        return f"{self.major}.{self.semi}.{self.feature}.{self.patch:02d}.{self.codename}"

    @property
    def numeric_tuple(self) -> str:
        return f"({self.major}, {self.semi}, {self.feature}, {self.patch})"


VERSION_RE = re.compile(
    r"^(?P<major>\d+)\.(?P<semi>\d+)\.(?P<feature>\d+)\."
    r"(?P<patch>\d+)\.(?P<codename>[A-Za-z][A-Za-z0-9_-]*)$"
)


def parse_version(value: str) -> ProjectVersion:
    value = value.strip()
    match = VERSION_RE.fullmatch(value)
    if not match:
        raise ValueError(
            "Invalid format. Expected X.Y.Z.W.Codename, for example 0.0.2.17.Alpha"
        )
    numbers = [int(match.group(name)) for name in ("major", "semi", "feature", "patch")]
    if any(number > 65535 for number in numbers):
        raise ValueError("Each numeric version component must be at most 65535")
    return ProjectVersion(*numbers, match.group("codename"))


def replace_required(text: str, pattern: str, replacement: str, source: Path) -> str:
    updated, count = re.subn(pattern, replacement, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise ValueError(f"Version field not found: {source}")
    return updated


def rendered_files(version: ProjectVersion) -> dict[Path, str]:
    version_py = ROOT / "src" / "version.py"
    version_info = ROOT / "build" / "version_info.txt"
    readme = ROOT / "README.md"
    src_readme = ROOT / "src" / "README.md"

    rendered: dict[Path, str] = {}

    text = version_py.read_text(encoding="utf-8")
    fields = {
        "VERSION_MAJOR": version.major,
        "VERSION_SEMI": version.semi,
        "VERSION_FEATURE": version.feature,
        "VERSION_PATCH": version.patch,
    }
    for name, value in fields.items():
        text = replace_required(
            text,
            rf"^{name}[ \t]*=[ \t]*\d+[ \t]*$",
            f"{name} = {value}",
            version_py,
        )
    text = replace_required(
        text,
        r'^VERSION_CODENAME[ \t]*=[ \t]*"[^"]*"[ \t]*$',
        f'VERSION_CODENAME = "{version.codename}"',
        version_py,
    )
    rendered[version_py] = text

    text = version_info.read_text(encoding="utf-8")
    text = replace_required(text, r"^\s*filevers=\([^)]*\),", f"    filevers={version.numeric_tuple},", version_info)
    text = replace_required(text, r"^\s*prodvers=\([^)]*\),", f"    prodvers={version.numeric_tuple},", version_info)
    text = replace_required(
        text,
        r"StringStruct\(u'FileVersion', u'[^']*'\)",
        f"StringStruct(u'FileVersion', u'{version.text}')",
        version_info,
    )
    text = replace_required(
        text,
        r"StringStruct\(u'ProductVersion', u'[^']*'\)",
        f"StringStruct(u'ProductVersion', u'{version.text}')",
        version_info,
    )
    rendered[version_info] = text

    text = readme.read_text(encoding="utf-8")
    text = replace_required(text, r"^\*\*Версия: [^*]+\*\*$", f"**Версия: {version.text}**", readme)
    text = replace_required(
        text,
        r"^(Строка версии: `X\.Y\.Z\.W\.Codename` \(сейчас \*\*)[^*]+(\*\*\)\.)$",
        rf"\g<1>{version.text}\g<2>",
        readme,
    )
    rendered[readme] = text

    text = src_readme.read_text(encoding="utf-8")
    text = replace_required(
        text,
        r"^\*\*Версия: [^*]+\*\*",
        f"**Версия: {version.text}**",
        src_readme,
    )
    rendered[src_readme] = text

    rendered[ROOT / "VERSION"] = version.text + "\n"
    return rendered


def update_version(version: ProjectVersion) -> list[Path]:
    rendered = rendered_files(version)
    changed: list[Path] = []
    for path, text in rendered.items():
        current = path.read_text(encoding="utf-8") if path.is_file() else ""
        if current == text:
            continue
        path.write_text(text, encoding="utf-8")
        changed.append(path)
    return changed


def check_version(version: ProjectVersion) -> list[Path]:
    rendered = rendered_files(version)
    return [
        path
        for path, expected in rendered.items()
        if not path.is_file() or path.read_text(encoding="utf-8") != expected
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Set AutoRAW Compressor version everywhere.")
    parser.add_argument("version", nargs="?", help="Version in X.Y.Z.W.Codename format")
    parser.add_argument("--check", action="store_true", help="Check that files match VERSION")
    args = parser.parse_args()

    try:
        raw_version = args.version
        if raw_version is None:
            raw_version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        version = parse_version(raw_version)
        if args.check:
            mismatches = check_version(version)
            if mismatches:
                print("Version is not synchronized:")
                for path in mismatches:
                    print(f"  {path.relative_to(ROOT)}")
                return 1
            print(f"Version is synchronized: {version.text}")
            return 0

        changed = update_version(version)
        print(f"Current version: {version.text}")
        if changed:
            print("Updated files:")
            for path in changed:
                print(f"  {path.relative_to(ROOT)}")
        else:
            print("All version files are already up to date.")
        return 0
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
