# Open Krikut Design Space

StickerPix - print and cut from Linux.

A small Python CLI for preparing sticker sheets and sending them directly to a
Cricut StickerPix printer over Bluetooth. Create a design, generate its image
and cut outlines, and follow the print progress from the terminal. Everything
runs locally; no Cricut account or Design Space is required.

<p align="center">
  <img src="docs/screenshots/06_printing_yellow.png" alt="Open Krikut Design Space printing a sticker sheet, showing the yellow printing stage and estimated time remaining">
</p>
<p align="center">
  <a href="docs/screenshots/">View all screenshots</a>
</p>

## Quick start

Requires Linux or macOS, Python 3.11+, and `uv`, plus Inkscape for SVG rendering.
Linux uses BlueZ (`bluetoothctl` and `sdptool`). macOS uses a separate native
helper; see [macOS setup](docs/BLUETOOTH.md#macos).

```bash
uv sync --locked
```

On Linux, the project uses `/usr/bin/python3` for Bluetooth socket support. `uv` installs
Python libraries and development tools into the local `.venv/`; it does not
change system packages.

Turn on your printer and enable Bluetooth, then find and save the printer:

```bash
uv run open-krikut setup
uv run open-krikut status
```

Setup discovers printers, checks the selected connection, and saves
`config/printer.json` locally. If needed, pair the printer first; see
[Bluetooth setup](docs/BLUETOOTH.md#select-your-printer).

Create a project from the blank SVG template:

```bash
uv run open-krikut new my-sheet
```

Edit `projects/my-sheet/design.svg`, keeping the 96 × 170 mm canvas and a
transparent background. Export the sheet and inspect it:

```bash
uv run open-krikut export my-sheet --border 1.25
uv run open-krikut print my-sheet
```

For later changes, edit `border_mm`, `border_color`, or `background` in
`projects/my-sheet/export.json` and rerun `uv run open-krikut export my-sheet`.

Open `projects/my-sheet/preview.png` to check the artwork and cut outlines.
The pink guides appear only in the preview. Load sticker media, then send one
sheet to the printer:

```bash
uv run open-krikut print my-sheet --send
# Or print three identical sheets with one upload:
uv run open-krikut print my-sheet --copies 3 --send
```

`print` without `--send` shows a preview. If the status shows `Paper near blade`,
remove the finished sheet so printing can continue.

See [Preparing sticker sheets](docs/SHEET-WORKFLOW.md) for canvas dimensions,
borders, colors, and previews.

For connection setup and troubleshooting, see [Bluetooth setup](docs/BLUETOOTH.md).

## Visual editor

Run `uv run open-krikut editor` and open `http://127.0.0.1:8788/` to design, arrange,
save, export, and print sticker sheets in a local browser. The editor renders
imported SVG files in the browser and does not require Inkscape. See the
[editor guide](docs/EDITOR.md). On macOS, the same editor can also run as a
[standalone Mac app](docs/EDITOR.md#mac-app). See the [changelog](CHANGELOG.md)
for version history.

## Commands

Use `open-krikut`. The previous `crycut` command remains available as an alias
and runs the same commands.

```bash
uv run open-krikut status                              # Printer status, alerts, and prints left
uv run open-krikut status --json                       # Detailed printer status and usage
uv run open-krikut projects                            # List local projects
uv run open-krikut new my-icons --png                  # Start with a transparent PNG
uv run open-krikut new my-artwork --from artwork.svg   # Copy existing artwork
uv run open-krikut export my-sheet --border 0          # Cut along the artwork's edges
uv run open-krikut print my-sheet --simulate           # Preview live printing without a printer
uv run open-krikut --help
uv run open-krikut export --help
```

Use `--border` for an outward margin, `--border-color` for its color, and
`--background` for the sheet background.

After editing artwork, export again before printing. To create a separate
variation, use `uv run open-krikut export my-sheet --output projects/my-variation`.

Run printer commands one at a time. Ctrl+C stops monitoring but does not cancel
the print.

See [progress and logs](docs/BLUETOOTH.md#progress-and-logs).

## Local files

Open Krikut Design Space was formerly named crycut. Existing projects, drafts,
and printer settings remain in their original locations. Portable
`.crycut.json` project files continue to open and save in the same format.

- `projects/` contains one folder per sheet, including the supplied projects.
- `templates/` contains the blank SVG and PNG canvases.
- `config/` contains placement and timing settings; your local `printer.json`
  is ignored by Git.
- `logs/` contains print events and protocol transcripts; it is ignored by Git.
- `src/crycut/` contains the CLI, artwork generation, and printer protocol code.
- `tests/` contains offline tests and protocol/geometry reference fixtures.
- `docs/` contains user guides, technical references, and supporting measurements.

An exported project contains:

```text
projects/my-sheet/
  design.svg        # Editable artwork, or design.png
  preview.png       # Artwork with cut guides
  sheet-print.jpg   # Printer image
  sheet-cut.plt     # Cutter instructions
  export.json       # Export settings and file checksums
```

SVG projects also contain an intermediate `sheet-print.svg`. Source and
generated-file checksums are verified before printing.

## Development

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run ty check .
```

Tests run offline without a printer. Run `uv run pytest --cov` for the same
coverage report as CI. See [Contributing](docs/CONTRIBUTING.md#coverage) for more
coverage options.

## Prerequisites

- Reference printer: firmware `1.0.31_0033`, Bluetooth firmware `BR8051A01B_fW_260519_r7997`.
- Linux or macOS with a Bluetooth adapter supporting classic Bluetooth.
- Python 3.11+ and `uv`. On Linux, use system Python with Bluetooth socket support.
- On Linux, BlueZ, including `bluetoothctl` for setup and `sdptool` for connections.
- On macOS, Apple Command Line Tools to build the native Bluetooth helper.
- Inkscape for SVG rendering; PNG designs do not require it.

See the [documentation index](docs/README.md) for setup, design, calibration,
and protocol guides. See [Contributing](docs/CONTRIBUTING.md) for the code
structure, verification steps, and reference data.

## Disclaimer

Open Krikut Design Space was created so its author could print and cut stickers on hardware they
own from Linux, which the official
[Design Space client does not support](https://help.cricut.com/hc/en-us/articles/360009556033-System-Requirements-Design-Space).

It is shared to help other Linux owners use their printers and learn about
printer interoperability. The implementation and technical documentation focus
on preparing compatible print/cut data and communicating with the printer over
Bluetooth.

This is an independent project, not affiliated with or endorsed by Cricut.

See the [changelog](CHANGELOG.md) for versions and changes.
