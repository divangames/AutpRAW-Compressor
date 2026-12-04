from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

import autoraw_gui as gui


class ExportHarness:
    export_worker = gui.AutoRawGui.export_worker
    _export_folders = gui.AutoRawGui._export_folders
    _clear_folder_checkpoint_file = gui.AutoRawGui._clear_folder_checkpoint_file

    def __init__(self):
        self.load_token = 1
        self.worker_events = Queue()
        self._export_job = gui.JobControl()
        self._export_job.reset()
        self.folder_states = {}

    def add_folder(self, folder, *, raw=True):
        folder.mkdir()
        img = Image.new("RGB", (160, 120), "white")
        source = folder / ("01.nef" if raw else "01.jpg")
        if raw:
            source.touch()
            png = folder / "raw.png"
            img.save(png)
            output = folder / folder.name
            output.mkdir()
            gui._save_export_state(output, {
                "export_mode": "black_sneakers",
                "raw_outputs": {gui._nef_state_key(source): str(png)},
            })
        else:
            img.save(source)
        frame = gui.FrameState(source, "01", img, gui.Box(0, 0, *img.size))
        self.folder_states[folder] = gui.FolderState(folder, frames=[frame])

    def run(self, post=False):
        self.export_worker(1, list(self.folder_states), post, False, False, "black_sneakers")
        events = []
        while not self.worker_events.empty():
            events.append(self.worker_events.get_nowait())
        assert [event[0] for event in events].count("export_done") == 1
        return events


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setattr(gui, "_load_outmax_label_products", lambda: False)
    return ExportHarness()


def test_jpeg_without_raw_is_reported_as_failed(worker, tmp_path):
    worker.add_folder(tmp_path / "jpg", raw=False)
    events = worker.run()
    assert [event[3] for event in events if event[0] == "folder_export"][-1] == "failed"
    assert events[-1][2] == 0
    assert events[-1][-1]


@pytest.mark.parametrize("returncode", [1, 2, -1])
def test_failed_post_droplet_is_retried(worker, tmp_path, monkeypatch, returncode):
    folder = tmp_path / "shoes"
    worker.add_folder(folder)
    output = folder / folder.name
    calls = []

    def post(args):
        calls.append(Path(args[0]))
        return SimpleNamespace(returncode=returncode, stderr="timeout" if returncode == -1 else "", stdout="")

    monkeypatch.setattr(gui, "run_droplet_subprocess", post)
    monkeypatch.setattr(gui, "wait_for_output_stable", lambda *_: True)
    events = worker.run(post=True)
    assert events[-1][-1]
    assert events[-1][3] == 0
    assert gui._load_export_state(output)["droplet_outputs"] == []
    assert (folder / "raw.png").exists()
    returncode = 0
    events = worker.run(post=True)
    assert not events[-1][-1]
    assert events[-1][3] == 1
    assert calls == [gui.DROPLETS_DIR / "Black Sneakers" / "01_drop.exe"] * 2
    assert not (output / gui.EXPORT_STATE_FILE).exists()
    assert not (folder / "raw.png").exists()


def test_write_failure_finishes_ui_and_continues_next_folder(worker, tmp_path, monkeypatch):
    bad, good = tmp_path / "bad", tmp_path / "good"
    worker.add_folder(bad)
    worker.add_folder(good)
    save = gui._save_export_jpeg

    def save_one(image, path):
        if path.parent.name == bad.name:
            raise PermissionError("write denied")
        save(image, path)

    monkeypatch.setattr(gui, "_save_export_jpeg", save_one)
    events = worker.run()
    assert [(e[2], e[3]) for e in events if e[0] == "folder_export" and e[3] in ("done", "failed")] == [
        (bad, "failed"), (good, "done")
    ]
    assert gui._has_export_checkpoint(bad, "black_sneakers")
    assert (good / good.name / "1.jpg").is_file()

    ui = Mock()
    ui.worker_events = Queue()
    ui.worker_events.put(events[-1])
    ui._export_token = 1
    monkeypatch.setattr(gui.messagebox, "showwarning", Mock())
    gui.AutoRawGui.process_worker_events(ui)
    ui._set_export_controls.assert_called_once_with(False)
    ui._show_export_success_toast.assert_not_called()
    assert "write denied" in gui.messagebox.showwarning.call_args.args[1]


def test_dark_mode_runs_raw_and_grouped_post_droplet(worker, tmp_path, monkeypatch):
    folder = tmp_path / "pair"
    folder.mkdir()
    frames = []
    for number in ("02", "03"):
        source = folder / f"{number}.nef"
        source.touch()
        image = Image.new("RGB", (160, 120), "white")
        frames.append(gui.FrameState(source, number, image, gui.Box(0, 0, *image.size)))
    worker.folder_states[folder] = gui.FolderState(folder, frames=frames)
    calls = []

    def run(args):
        executable, *inputs = map(Path, args)
        calls.append((executable, inputs))
        if executable.name == "RAW.exe":
            frames[0].image.save(inputs[0].with_suffix(".png"))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(gui, "run_droplet_subprocess", run)
    monkeypatch.setattr(gui, "RAW_PNG_STABLE_QUIET_S", 0)
    monkeypatch.setattr(gui, "wait_for_output_stable", lambda *_: True)
    done = worker.run(post=True)[-1]
    dark_dir = gui.DROPLETS_DIR / "Black Sneakers"
    assert [exe for exe, _ in calls] == [dark_dir / "RAW.exe"] * 2 + [dark_dir / "02-03-04-08_drop.exe"]
    assert [path.name for path in calls[-1][1]] == ["2.jpg", "3.jpg"]
    assert done[2:4] == (2, 2)
    assert not done[-1]


def test_failed_jpeg_write_preserves_previous_image(tmp_path):
    target = tmp_path / "1.jpg"
    target.write_bytes(b"previous image")
    image = Mock()

    def partial_write(file, **kwargs):
        file.write(b"partial image")
        raise OSError("disk full")

    image.save.side_effect = partial_write
    with pytest.raises(OSError, match="disk full"):
        gui._save_export_jpeg(image, target)
    assert target.read_bytes() == b"previous image"
    assert list(tmp_path.iterdir()) == [target]


def test_post_timeout_does_not_confirm_existing_jpeg(tmp_path):
    from ps_window import wait_for_output_stable

    path = tmp_path / "1.jpg"
    path.write_bytes(b"unfinished")
    assert not wait_for_output_stable(path, path.stat(), timeout_s=0)
