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
  handle to rotate, or enter exact values in the Object panel. After background
  removal, width and height are the visible image, not the removed margin.
- Use Layers to reorder, hide, or lock objects. Drag a layer name above or below
  another layer; the line shows where it will be placed. The top of the list is
  the front of the sheet. Dragging a grouped layer moves its whole group.
  Option/Alt-drag a grouped layer, or select it individually first, to move only
  that layer. Dragging one of several selected layers moves the selection.
  Locked layers cannot be dragged, but other layers can be placed above or below
  them. Undo and redo apply to layer reordering.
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
discard the changes. The Object panel size and the cut outline then follow the
visible image. The original image remains in the saved project, and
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
for this Mac. The build does not copy it to Applications. Published builds are
on [GitHub Releases](https://github.com/thrtnastrx/open-krikut-design-space/releases).
After a version bump, run `.venv/bin/python scripts/publish_macos_release.py`
to build that version and upload the Mac app zip.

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

## Project tabs

Each tab above the workspace is a separate project. Choose **New** or **+** to
create a tab. **Open** opens saved projects and project files in separate tabs,
or switches to the tab if that saved project is already open. Double-click a tab to rename its project, then press Enter or click elsewhere to apply the name, or press Escape to cancel. Each tab has its
own undo and redo history during the current session.

Select objects and choose **Copy** or press Ctrl/Cmd+C, switch tabs, and choose
**Paste** or press Ctrl/Cmd+V. Ctrl/Cmd+X cuts selected objects. Copying includes
groups, images, and background masks.

Closing a tab with unsaved changes asks whether to save or discard those changes.
Closing a tab does not delete its saved project. All open tabs and their drafts
are restored automatically the next time the editor starts. A draft that cannot
be restored stays stored and is listed in **Settings → Stored drafts**, where it
can be deleted. The editor does not repeat a restore error on every launch.

Enable **Settings → General → Automatically keep drafts when closing** to close
the window or quit without a confirmation popup. You can also enable it with the
checkbox in the Mac app's closing confirmation. Turn it off in Settings to show
the confirmation again. The Mac app skips confirmation only after it
successfully saves all drafts. If saving fails, it warns you. This option is off
by default. The browser also skips its confirmation when this option is enabled
and all current changes have already been stored as drafts.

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

- The editor supports the 96 × 170 mm StickerPix sheet.
- Cut outlines follow the outside of each shape by default. Optional interior
  cuts have not been verified on StickerPix hardware.
- Text uses fonts available on the computer, so its appearance can vary between
  computers.
- Printing requires macOS or Linux. The editor itself can run in other
  environments, but printing on Windows is not supported.

## Design tools

- **Multiple selection:** Shift-click or Command/Ctrl-click objects, or drag across an empty part of the sheet. Command/Ctrl+A selects all unlocked, visible objects.
- **Groups:** Use **Group** and **Ungroup** in the arrangement toolbar. Option/Alt-click selects an individual object within a group.
- **Align & flip:** Align and distribute objects, or flip them horizontally or vertically.
- **Merge into sticker:** Combine selected objects into one sticker with a shared border. Separated objects can be joined with connecting bridges. **Unmerge** restores the original objects.
- **Warp:** Apply arc, wave, flag, bulge, pinch, twist, or perspective effects.
- **Monogram:** Create monograms with one to three letters in five styles. The letters expand and follow the chosen shape, filling the space inside its frame. Changing the initials, font, or style updates the layout.
- **Curved text:** Curve text upward or downward and adjust letter spacing. The selection controls sit outside the curved text. The font menu displays each font name in that font.
- **Crop:** Choose Rectangle to keep the original rectangular crop, or choose Star, Ellipse, Heart, Triangle, or Hexagon. Choose a shape, then drag across the image to create it, or enter percentages. Drag inside a created shape, or use the arrow keys, to move it. Drag outside the shape to create a new one. Shaped crops make the area outside the shape transparent, so the cut line follows the shape. The original image is retained, and **Reset crop** restores the full image.
- **Photo & pattern fill:** Fill shapes and text with a photo or a repeating pattern.
- **Split into colors:** Separate an image into up to nine recolorable, grouped layers.
- **Cut interior holes:** Enable this option in the sheet settings to cut enclosed holes. It is off by default and has not been verified on StickerPix hardware. Holes smaller than 1 mm are ignored.

## Templates

**Templates** contains 572 editable templates that work offline and fit the 96 × 170 mm sheet with its default margins. Search by name or content, choose a category, or filter by collection. Change text and replace images before adding a template to the sheet. Select objects and choose **Save selection as template** to reuse them later; saved templates appear under **My templates**.

| Collection | Templates | License |
| --- | ---: | --- |
| Open Krikut originals | 36 | Unlicense |
| [niimai](https://github.com/theanam/niimai) | 275 | MIT |
| [Free Pantry Label Kit](https://github.com/OpenCode-Projects-AtlasRearden8/free-pantry-label-kit) | 97 | MIT |
| [Thank Finch](https://github.com/matpitts13/thankfinch) | 10 | MIT |
| [Kenney UI Pack](https://kenney.nl/assets/ui-pack) | 25 | CC0 1.0 |
| [Kenney UI Pack Adventure](https://kenney.nl/assets/ui-pack-adventure) | 26 | CC0 1.0 |
| [Openclipart](https://openclipart.org) | 75 | CC0 1.0 |
| [SVGhub](https://github.com/allthebets/SVGhub) | 4 | CC0 1.0 |
| [Floppy Disk Labels](https://github.com/matal3a0/floppy-label) | 1 | CC0 1.0 |
| [Circuit Stickers](https://github.com/morganrstewart/circuitStickers) | 11 | MIT |
| [Workshop SVG Labels](https://github.com/bretttolbert/svg-labels) | 2 | CC0 1.0 |
| [blabel](https://github.com/Edinburgh-Genome-Foundry/blabel) | 3 | MIT |
| Classic templates | 7 | Unlicense |

The **First aid supplies** template is 114 × 34 mm, sized for the flat 120.1 × 40 mm panel on the front of the bandage organizer. That width is larger than the 96 mm sheet, so the template is placed rotated. After cutting, rotate the sticker 90° clockwise so the cross is on the left and the text reads left to right. The default 1.25 mm cut border makes the cut about 116.5 × 36.5 mm, inset from the panel edges.

Choose **Licenses** in the Templates dialog to read the source and license notices. The same notices are included in `src/crycut/editor/template_data/LICENSES.txt`.

### Box corner sticker

Open **Templates → Box corner sticker** and upload an image or choose one already on the sheet. The editor divides the image into three triangles or squares that meet at the center. Set the length along each box edge and adjust the image's position and zoom. The folded preview shows how the pieces line up when attached to the top, left, and right faces of a box corner. Choose **Connected net for folding** to join two of the edges before folding. To cut exactly along the artwork, set the sheet's cut border to 0.

## My photos

Images you upload are automatically saved in **My photos**, in the `photo-library` folder of the editor's data directory. This includes files imported with the import button, drag and drop, Photos, iPhone or iPad, and images uploaded within templates and design tools. Identical images are stored once. The Mac app and web editor share this library when they use the same data directory.

Open **My photos** in the left panel to browse, search, rename, or remove images, or to upload more without adding them to the current sheet. Select an image to add it to the current project. **Choose from My photos** is also available in the box corner template, template artwork replacement, and photo fill.

In **Crop image** or **Remove background**, use **Save edited image** to save the result as a new image in **My photos** or replace the imported photo there. For an image you edited earlier, select it and choose **Save edited image to My photos**. Edited images are saved as PNG files with transparent areas preserved.

**Settings → My photos** sets the default: only apply edits to the project, automatically save as a new image, or automatically replace the imported photo. This also applies to **Remove white background**. Changing the choice within an editing dialog affects only that edit. Replacement affects only the app's library copy; the original file on disk and images embedded in projects remain unchanged. Undoing an edit on the sheet does not undo a change to My photos.

Existing images are copied from saved projects, saved templates, and drafts. Web drafts are copied when that browser opens the editor. Removing an image from **My photos** does not change projects or drafts that already contain it, because each project embeds its own copy. Removed images stay removed unless you upload them again.

## Free images

**Free images** includes offline collections from Microsoft Fluent Emoji, Google Noto Emoji, Tabler Icons, and Openclipart. Search all included images or choose a collection, and use **Previous** and **Next** to browse 24 images at a time. Their licenses are available through **Licenses** in that dialog. Wikimedia Commons and The Metropolitan Museum of Art provide optional online searches for public-domain and CC0 images. Online searches run only when requested.

Added images are embedded in the project with their source, creator, and license, so saved projects reopen offline.

## Settings

**Settings** saves application preferences in `settings.json` in the editor's data directory. The web editor and Mac app share these preferences when they use the same data directory.

In **Image repositories**, remove repositories, restore built-in ones, or add:

- **Local folder:** The full path to a folder containing PNG, JPEG, or SVG images. Subfolders are included.
- **GitHub repository:** A public repository address, such as `https://github.com/owner/repository`, or a subfolder address, such as `https://github.com/owner/repository/tree/main/icons`.
- **Online image catalog:** An HTTPS address returning a JSON catalog:

```json
{
  "license": "CC0-1.0",
  "images": [
    {
      "name": "Cat",
      "url": "cat.svg",
      "thumbnail": "cat-thumbnail.png",
      "creator": "Example artist",
      "tags": ["animals"]
    }
  ]
}
```

Relative image addresses are resolved against the catalog address. `thumbnail`, `creator`, `tags`, `license`, `licenseUrl`, and `sourceUrl` are optional. Removing a repository leaves its original files and any images already added to projects unchanged.

The **Appearance** section offers Default, Dark, Ocean blue, Lavender, Rose, Warm sand, and Midnight blue themes. The selected theme is saved and shared between the Mac app and the web editor. Themes change only the interface, preserving the colors of the sticker sheet.

Hold **Ctrl** and scroll the mouse wheel over the workspace to zoom the canvas in or out. On a Mac, **Command** and the mouse wheel also work. Scrolling without either key scrolls the workspace normally.

The **General** section stores the automatic draft preference for closing the editor. **Stored drafts** lists each kept project draft, including a draft that could not be restored. **Delete draft** asks for confirmation and removes only that draft. Saved projects and photos stay. The **Editor** section stores the snapping and cut-outline preferences. To add another setting, register it in `src/crycut/editor/settings.py` with `register_setting()` and add a section in `src/crycut/editor/static/settings.js` with `registerSettingsSection()`.

## Version

Select the application icon to view the changelog. The application name and version appear in the Mac app window header and in the web editor's browser tab title. See [CHANGELOG.md](../CHANGELOG.md). For each distinct change, run:

```bash
.venv/bin/python scripts/bump_version.py minor "Description of the new feature"
```

Use `patch` for a fix or `major` for an incompatible change.
