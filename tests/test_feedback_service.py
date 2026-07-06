from __future__ import annotations

import json
from pathlib import Path

import pytest

from feedback_service import (
    FeedbackContext,
    FeedbackPayload,
    FeedbackType,
    attachments_from_clipboard,
    build_diagnostics,
    collect_system_specs,
    flush_pending_queue,
    format_feedback_message,
    submit_feedback,
)


def test_format_feedback_message_contains_ticket_and_text() -> None:
    payload = FeedbackPayload(
        feedback_type=FeedbackType.BUG,
        text="Падает при экспорте",
        contact="@user",
        context=FeedbackContext(user_name="Иван"),
    )
    message = format_feedback_message(payload, "FB-20260704-0001")
    assert "FB-20260704-0001" in message
    assert "Падает при экспорте" in message
    assert "Иван" in message
    assert "@user" in message


def test_build_diagnostics_includes_context_and_pc() -> None:
    payload = FeedbackPayload(
        feedback_type=FeedbackType.FEATURE,
        text="Хочу кнопку",
        include_diagnostics=True,
        context=FeedbackContext(
            user_name="Мария",
            selected_folder="D:/Photos/Sneakers",
            current_frame="03",
            export_mode="new",
            load_mode="fast",
            system_specs="CPU: 8 ядер\nRAM: 32 GB",
        ),
    )
    diag = build_diagnostics(payload)
    assert "Мария" in diag
    assert "Sneakers" in diag
    assert "03" in diag
    assert "new" in diag
    assert "fast" in diag
    assert "--- ПК ---" in diag
    assert "CPU: 8 ядер" in diag


def test_collect_system_specs_has_basic_fields() -> None:
    specs = collect_system_specs()
    assert "Имя ПК:" in specs
    assert "ОС:" in specs


def test_submit_feedback_queues_on_network_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    queue_file = tmp_path / "feedback_queue.json"
    state_file = tmp_path / "feedback_state.json"
    monkeypatch.setattr("feedback_service._queue_path", lambda: queue_file)
    monkeypatch.setattr("feedback_service._state_path", lambda: state_file)
    monkeypatch.setattr("feedback_service._next_ticket_id", lambda: "FB-TEST-0001")

    def _fail(_payload: FeedbackPayload, _ticket_id: str) -> None:
        raise RuntimeError("network down")

    monkeypatch.setattr("feedback_service._send_payload_sync", _fail)

    done: list[bool] = []

    def _on_done(result) -> None:
        done.append(result.queued)

    ticket = submit_feedback(
        FeedbackPayload(feedback_type=FeedbackType.BUG, text="test message long enough"),
        ticket_id="FB-TEST-0001",
        on_done=_on_done,
    )
    assert ticket == "FB-TEST-0001"

    import time

    for _ in range(50):
        if done:
            break
        time.sleep(0.05)

    assert done == [True]
    assert queue_file.is_file()
    items = json.loads(queue_file.read_text(encoding="utf-8"))
    assert len(items) == 1
    assert items[0]["ticket_id"] == "FB-TEST-0001"


def test_flush_pending_queue_sends_and_clears(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    queue_file = tmp_path / "feedback_queue.json"
    queue_file.write_text(
        json.dumps(
            [
                {
                    "ticket_id": "FB-TEST-0002",
                    "feedback_type": "bug",
                    "text": "queued bug report",
                    "contact": "",
                    "include_diagnostics": False,
                    "attachments": [],
                    "context": {},
                    "created_at": "2026-07-04T00:00:00+00:00",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("feedback_service._queue_path", lambda: queue_file)

    sent_ids: list[str] = []

    def _ok(_payload: FeedbackPayload, ticket_id: str) -> None:
        sent_ids.append(ticket_id)

    monkeypatch.setattr("feedback_service._send_payload_sync", _ok)
    count = flush_pending_queue()
    assert count == 1
    assert sent_ids == ["FB-TEST-0002"]
    assert not queue_file.exists()


def test_attachments_from_clipboard_saves_png(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """На не-Windows используется PIL-fallback; на Windows — Win32 API."""
    from PIL import Image
    import sys

    monkeypatch.setattr("feedback_service._attachments_dir", lambda: tmp_path)

    # Подменяем sys.platform чтобы не зависеть от ОС в тесте
    monkeypatch.setattr(sys, "platform", "linux")

    import PIL.ImageGrab as imagegrab

    class _FakeImage:
        mode = "RGB"

        def convert(self, _mode: str) -> "_FakeImage":
            return self

        def save(self, path: Path, **kwargs) -> None:  # type: ignore[override]
            Image.new("RGB", (4, 4), "red").save(path, format="PNG")

    monkeypatch.setattr(imagegrab, "grabclipboard", lambda: _FakeImage())

    # Импортируем _pil_clipboard_fallback напрямую, т.к. platform уже подменён
    import feedback_service
    paths = feedback_service._pil_clipboard_fallback()
    assert len(paths) == 1
    assert paths[0].is_file()
    assert paths[0].suffix == ".png"
    assert paths[0].name.startswith("clipboard_")


def test_load_zona_data_uses_builtin_token(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    import feedback_service

    fake = types.ModuleType("builtin_zona_token")
    fake.BUILTIN_ZONA_TOKEN = "test-token"  # type: ignore[attr-defined]
    fake.BUILTIN_ZONA_CHAT_ID = "-100"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "builtin_zona_token", fake)

    data = feedback_service.load_zona_data()
    assert data["TOKEN"] == "test-token"
