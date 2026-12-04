import tkinter as tk

import autoraw_gui as gui


def test_native_menu_switches_and_restores_export_mode(tmp_path, monkeypatch):
    config = tmp_path / "settings.json"
    config.write_text('{"export_mode":"standard"}', encoding="utf-8")
    monkeypatch.setattr(gui, "ensure_ui_config", lambda: config)
    monkeypatch.setattr(gui, "ui_config_path", lambda: config)

    class MenuWindow(gui.AutoRawGui):
        def _make_menubar_item(self, parent, text, items):
            widget = super()._make_menubar_item(parent, text, items)
            if text == "Настройки":
                self.anchor = widget
                self.modes = next(item["children"] for item in items if item.get("label") == "Режим экспорта")
            return widget

    app = MenuWindow()
    app.withdraw()
    try:
        assert [item["label"] for item in app.modes if item["checked"]] == ["Стандартная обувь"]
        next(item["command"] for item in app.modes if item["label"] == "Тёмная обувь")()
        assert gui._load_export_mode_choice() == "black_sneakers"
        popup = app._show_custom_menu(app.anchor, app.modes)
        body, = popup.winfo_children()
        rows = [row for row in body.winfo_children() if isinstance(row, tk.Frame)]
        labels = [[child.cget("text") for child in row.winfo_children()] for row in rows]
        assert labels == [
            ["", "Стандартная обувь"], ["✓", "Тёмная обувь"],
            ["", "Тени +20"], ["", "Фото без света"],
        ]
        app._close_custom_menus()
        folder = tmp_path / "folder"
        app._create_folder_row(folder, gui.FolderState(folder, image_count=1))
        app._update_folder_export_row(folder, status="failed", text="Ошибка записи JPEG")
        row = app._folder_row_widgets[folder.resolve()]
        assert row["status_var"].get() == "Ошибка"
        assert row["export_detail"] == "Ошибка записи JPEG"
    finally:
        app.destroy()
