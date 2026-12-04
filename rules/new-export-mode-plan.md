# Режимы экспорта — план и статус (обновлено 30.09.2026)

## Реализовано

В меню **Настройки → Режим экспорта** (сверху вниз):

- **Стандартная обувь** (`export_mode: "new"`) — пайплайн через RAW-дроплет в корне `droplets/`
- **Тёмная обувь** (`export_mode: "black_sneakers"`) — RAW и пост-дроплеты из `droplets/Black Sneakers/`
- **Тени +20** (`export_mode: "shadows_20"`) — RAW-дроплет из `droplets/Shadow20/`, затем пайплайн «Стандартная обувь»
- **Фото без света** (`export_mode: "other_color"`) — тот же пайплайн, дроплеты в `droplets/Bracing Light/`

Настройка сохраняется в `ui_config.json`, передаётся в `export_worker(..., export_mode)`.
Каталог пост-дроплетов: `droplets_dir_for_export_mode(export_mode)`, RAW-дроплет: `raw_droplet_for_export_mode(export_mode)`.

Файлы: `src/autoraw_gui.py`, `src/ps_window.py`, `droplets/RAW.exe`, `droplets/Shadow20/`, `droplets/Bracing Light/`, `src/app_paths.py`.

---

## Пайплайн RAW-режимов

После настройки кадрирования в GUI пользователь нажимает экспорт.

### Этап 1 — RAW.exe (Photoshop + Camera Raw)

1. В отмеченных папках для каждого **NEF** (по одному за вызов)
2. Запуск `RAW.exe` из каталога режима с путём к NEF (`run_droplet_subprocess`, окно PS сворачивается)
3. Дроплет применяет фотокоррекцию и сохраняет **PNG полного разрешения** (6016×4016) **в ту же папку**, что и NEF
4. Имя PNG может отличаться от имени NEF — программа находит файл по снимку папки до/после (`_snapshot_pngs` / `_find_droplet_png`)

### Этап 2 — AutoRAW (кадрирование)

1. Загрузить PNG (не embedded preview из NEF)
2. Пересчитать `crop_box` с превью на полное разрешение (`scale_crop_box`)
3. `render_frame` → сохранить в `папка/папка/01.jpg` и т.д.
4. Цветокор из GUI **не применяется** (коррекция уже в RAW-дроплете)

После успешного экспорта промежуточные PNG удаляются. При отмене — остаются.

Прогресс: **RAW: N/M** и **Кадрирование: N/M**.

Пост-экспортные дроплеты (`01_drop.exe` …) берутся из каталога режима. У **Тени +20** только `RAW.exe` берётся из `Shadow20/`, а пост-дроплеты — из корня `droplets/`. АвтоЭкшен — отдельно, если включён.

---

## Каталоги дроплетов

| Режим | Путь |
|---|---|
| Стандартная обувь | `droplets/` |
| Тёмная обувь | `droplets/Black Sneakers/` |
| Тени +20 | RAW: `droplets/Shadow20/`; пост-дроплеты: `droplets/` |
| Фото без света | `droplets/Bracing Light/` |

В корне `droplets/` и `Bracing Light/` лежат `RAW.exe` и все пост-дроплеты. В `Shadow20/` нужен только `RAW.exe`.

---

## Масштабирование crop_box

`crop_box` — пиксели превью, не 0..1:

```python
scaled_box = scale_crop_box(frame.crop_box, frame.image.size, full_png.size)
output = render_frame(frame, CANVAS_SIZE, source_image=full_png, crop_box=scaled_box)
```

`offset_x`, `offset_y`, `zoom`, `rotation` менять не нужно.

---

## Отменённые идеи (не нужны при RAW.exe)

- ~~Sidecar XMP из `color/adobe.xmp`~~ — коррекция в дроплете
- ~~JSX batch NEF → JPG~~ — заменено на `RAW.exe` → PNG

---

## Ограничения

- Нужен Adobe Photoshop + Camera Raw; в каталоге режима должен лежать `RAW.exe`
  (`droplets/`, `droplets/Shadow20/` или `droplets/Bracing Light/`)
- Пакетная обработка долгая — окно PS сворачивается автоматически
- Если в папке нет NEF для кадра — предупреждение, кадр пропускается

---

## Возможные доработки (не срочно)

- Явное поведение для папок только с JPG (fallback на стандартный экспорт?)
- Скрыть/затемнить панель цветокора в режиме «Стандартная обувь»
- Пост-экспортные дроплеты тоже через `run_droplet_subprocess`
- Уточнить подсчёт `total_units` прогресс-бара в пограничных сценариях
