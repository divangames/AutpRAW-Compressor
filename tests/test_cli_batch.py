import json
import sys

from PIL import Image

import autoraw_crop


def test_cli_finishes_plan_after_bad_image_and_preserves_duplicate_names(tmp_path, monkeypatch):
    source = tmp_path / "input"
    output = source / "output"
    source.mkdir()
    (source / "00.jpg").write_bytes(b"broken")
    for name, color in (("a", "red"), ("b", "blue")):
        folder = source / name
        folder.mkdir()
        Image.new("RGB", (160, 120), color).save(folder / "01.jpg")

    monkeypatch.setattr(sys, "argv", ["crop", "--input", str(source), "--output", str(output)])
    for _ in range(2):
        assert autoraw_crop.main() == 1
        plan = json.loads((output / "crop_plan.json").read_text(encoding="utf-8"))
        assert len(plan) == 3
        assert plan[0]["status"].startswith("error:")
        assert plan[0]["frame"] == "00"
        assert all(not row["status"].startswith("error:") for row in plan[1:])
        assert (output / "crop_plan.jsx").is_file()
        for folder in ("a", "b"):
            assert len(list((output / folder).glob("01.jpg.*.jpg"))) == 3
        with Image.open(output / "a/01.jpg.preview.jpg") as a, Image.open(output / "b/01.jpg.preview.jpg") as b:
            assert a.getpixel((0, 0)) != b.getpixel((0, 0))
