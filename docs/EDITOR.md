# Open Krikut Design Space

Start the local editor from the project directory:

```bash
uv run open-krikut editor
```

Open `http://127.0.0.1:8788/` in a web browser. The editor uses only the existing
Python dependencies and serves all of its files locally. Use `--port` to choose
another port, `--data-dir` to choose where projects are stored, or
`--disable-printing` to disable physical printing.

## Editing

- Import PNG, JPEG, and SVG files with the import button or by dragging files
  onto the workspace. On macOS, you can also import HEIC, HEIF, WebP, TIFF, and
  selected pages of a PDF.
- Add text, rectangles, ellipses, triangles, stars, hearts, and hexagons.
- Drag objects to move them. Use the corner handles to resize and the round
  handle to rotate, or enter exact values in the Object panel.
- Use Layers to reorder, hide, or lock objects.
- Duplicate with Ctrl/Cmd+D and delete with Delete or Backspace.
- Undo with Ctrl/Cmd+Z and redo with Ctrl/Cmd+Shift+Z.
- **Auto arrange** lays out visible objects with the selected spacing, margin,
  and cut border. Locked objects stay in place. **Repeat selected** creates and
  arranges multiple copies of the selected object.
- Pink lines show the cut outlines. Set the cut border width and color in
  **Sheet & cutting**. Overlapping objects and borders merge into one cut.

JPEG images and other opaque images are cut around their rectangular boundary.
Enable **Remove white background** to make white pixels transparent.

## Removing backgrounds

Select an image and choose **Remove background**. On macOS 14 or later, Apple
Vision automatically detects the subject offline. If several subjects are
detected, choose which one to keep. On Linux and older versions of macOS, use
the manual tools.

- **Erase** removes parts of the image with a brush.
- **Restore** brings back parts of the original image.
- **Remove color** removes the clicked color. Adjust **Tolerance** to include
  similar colors. Disable **Connected area only** to remove that color
  throughout the image.

Choose **Apply** to update the image and its cut outline, or **Cancel** to
discard the changes. The original image remains in the saved project, and
undo, redo, and **Reset to original** can restore it. Set **Cut border (mm)** to
0 to cut along the visible subject, or use a larger border for a sticker edge.
Interior holes are still not cut.

## macOS tools

On macOS 14 or later, the editor includes these tools in both the browser and
the Mac app:

- **Fonts:** the Font menu lists installed font families. On Linux, it lists
  fonts reported by `fc-list` when that command is available.
- **Image effects:** select an image to apply filters and adjust brightness,
  contrast, and saturation. The original image and any background mask are
  preserved. **Reset** restores the original appearance.
- **QR code:** create a QR code from text or a link.
- **Recognize text:** read text from the selected image with Apple Vision, then
  copy it or add it as editable text.
- **Image Playground:** generate an image from a description or a selected image.
  This requires macOS 15.1 or later and Apple Intelligence.
- **Photos:** choose images with the system photo picker. The editor receives
  only the selected images.
- **iPhone or iPad:** use Continuity Camera to take a photo, scan a document, or
  add a sketch from a nearby device.

The browser editor builds the required native helpers on first use with Apple
Command Line Tools. Saved projects include converted images and rendered effects,
so they can also be opened on Linux.

## Mac app

Build the standalone app from the project directory:

```bash
.venv/bin/python scripts/build_macos_app.py
open "dist/Open Krikut Design Space.app"
```

The app is created at `dist/Open Krikut Design Space.app` and includes Python, the editor's
dependencies, and prebuilt native helpers. It is signed locally and is intended
for this Mac. The build does not copy it to Applications.

When the original project directory still exists, the app uses that directory's
`editor-data/` and `config/printer.json`, sharing saved projects and printer
settings with the browser editor. If the app is moved to another Mac without
that directory, it stores its data in `~/Library/Application Support/crycut`.
The app keeps its own draft. To transfer an unsaved browser design, choose
**Open → Download current project** in the browser and open that file in the app.

To run the app with separate data and physical printing disabled:

```bash
open -n "dist/Open Krikut Design Space.app" --args --data-dir /path/to/test-data --disable-printing
```

## Saving and exporting

**Save** stores the project in `editor-data/projects/`. **Open** lists saved
projects and can also open or download portable `.crycut.json` project files.
The browser keeps a draft so an interrupted editing session can be restored.

**Export** downloads a complete ZIP bundle, a print JPEG, a preview PNG, cutter
PLT commands, or a PDF.

## Printing

Choose **Find printer** to discover and select a printer, and **Check status**
to read its state and remaining prints. **Print & cut** shows a preview and asks
for confirmation before sending the job. Progress appears in the Printer panel.
Choose **Simulate without printer** to try the workflow offline.

If a job fails or the connection is lost, the editor does not resend it. Check
the printer before starting another job.

## Limitations

- The editor supports the 96 × 170 mm StickerPix sheet and selects one object at
  a time.
- Cut outlines follow the outside of each shape; interior holes are not cut.
- Text uses fonts available on the computer, so its appearance can vary between
  computers.
- Printing requires macOS or Linux. The editor itself can run in other
  environments, but printing on Windows is not supported.
