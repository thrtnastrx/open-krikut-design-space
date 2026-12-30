# Open Krikut Design Space

Open Krikut Design Space is a local sticker editor and printer tool for the
Cricut StickerPix. Design a 96 × 170 mm sheet, add text, shapes, photos, and
templates, then print and cut over Bluetooth. Everything runs on your computer.
No Cricut account or Design Space is required.

Current version: **0.22.6**

## Screenshots

The sheet editor, with a Christmas sticker sheet and cut outlines:

![Sticker sheet editor showing a Christmas sheet with cut outlines](docs/screenshots/sheet.png)

Templates:

![Templates dialog showing sticker templates](docs/screenshots/templates.png)

Free images:

![Free images dialog showing included images](docs/screenshots/free-images.png)

Printer setup, status, and print progress screenshots are in
[docs/screenshots](docs/screenshots/).

## StickerPix

The supported machine is the Cricut StickerPix print-and-cut printer. Sheets are
96 × 170 mm. The editor draws cut outlines from the artwork and the sheet's cut
border. Physical printing and cutting need the printer, Bluetooth, and loaded
StickerPix media.

This is an independent project. It is not affiliated with or endorsed by Cricut.

## Install and launch

Requires Python 3.11 or later and [uv](https://docs.astral.sh/uv/). Linux also
needs BlueZ (`bluetoothctl` and `sdptool`). macOS builds a native Bluetooth
helper with Apple Command Line Tools. Inkscape is needed only when rendering
SVG projects from the command line.

```bash
git clone https://github.com/thrtnastrx/open-krikut-design-space.git
cd open-krikut-design-space
uv sync --locked
```

Find the printer and save it locally:

```bash
uv run open-krikut setup
uv run open-krikut status
```

`setup` writes `config/printer.json`. That file stays on your computer and is
not part of the repository. See [Bluetooth setup](docs/BLUETOOTH.md).

Open the visual editor:

```bash
uv run open-krikut editor
```

Then open `http://127.0.0.1:8788/`.

On macOS, build and open the standalone app:

```bash
.venv/bin/python scripts/build_macos_app.py
open "dist/Open Krikut Design Space.app"
```

The Mac app is described in the [editor guide](docs/EDITOR.md#mac-app).
Each version also has a Mac app zip on the
[GitHub Releases](https://github.com/thrtnastrx/open-krikut-design-space/releases)
page. After a version bump, publish the matching app with:

```bash
.venv/bin/python scripts/publish_macos_release.py
```

The release zip contains the app only. It does not include editor projects,
drafts, photos, or printer settings.

Command-line projects still work:

```bash
uv run open-krikut new my-sheet
uv run open-krikut export my-sheet --border 1.25
uv run open-krikut print my-sheet
```

`print` without `--send` shows a preview and does not send the sheet. See
[Preparing sticker sheets](docs/SHEET-WORKFLOW.md).

## Features

- Visual editor for the 96 × 170 mm StickerPix sheet
- Text, shapes, photos, templates, monograms, and cut outlines
- Project tabs, automatic drafts, and Settings → Stored drafts
- My photos library for uploaded images
- Print and cut over Bluetooth, with a preview before sending
- Command-line export, status, and print tools
- Local storage: projects, drafts, photos, and printer settings stay on disk

The editor guide is [docs/EDITOR.md](docs/EDITOR.md). The changelog is
[CHANGELOG.md](CHANGELOG.md).

## Local files that stay private

These are created while you use the app and are ignored by Git:

- `editor-data/` — saved editor projects, drafts, settings, and My photos
- `config/printer.json` — the selected printer
- `logs/` — print logs
- personal folders under `projects/`
- `.venv/` and `dist/`

## License

This project is released under the [Unlicense](LICENSE).

## Credit

Open Krikut Design Space continues the crycut project by vavkamil:
[https://github.com/vavkamil/crycut](https://github.com/vavkamil/crycut).
The original project is also released under the Unlicense. This repository
keeps that license and the crycut command as an alias for `open-krikut`.
