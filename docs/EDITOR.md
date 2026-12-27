# Sticker editor

Start the local editor from the crycut directory:

```bash
uv run crycut editor
```

Open `http://127.0.0.1:8788/` in a web browser. The editor uses only the existing
Python dependencies and serves all of its files locally. Use `--port` to choose
another port, `--data-dir` to choose where projects are stored, or
`--disable-printing` to disable physical printing.

## Editing

- Import PNG, JPEG, and SVG files with the import button or by dragging files
  onto the workspace.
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
