"use strict";

/* ---------- Design controls ---------- */

function designButton(id, label, action, title = "") {
  return el("button", {id, type: "button", title: title || label, onclick: () => attempt(action)}, label);
}

function initializeDesignUI() {
  const library = el("div", {class: "design-library"},
    designButton("my-photos", "My photos", () => photoLibraryDialog(), "Browse and reuse photos uploaded to this app"),
    designButton("free-images", "Free images", () => freeImagesDialog()),
    designButton("templates", "Templates", templatesDialog),
    designButton("monogram", "Monogram", () => monogramDialog())
  );
  document.querySelector(".left .tool-grid").after(library);

  const toolbar = el("div", {class: "design-toolbar", role: "toolbar", "aria-label": "Arrange objects"});
  toolbar.append(
    designButton("select-all", "Select all", () => {
      setSelection(doc.objects.filter((o) => !o.hidden && !o.locked).map((o) => o.id));
      sync();
    }, "Select all (Ctrl/Cmd+A)"),
    designButton("group", "Group", groupSelection, "Group (Ctrl/Cmd+G)"),
    designButton("ungroup", "Ungroup", ungroupSelection, "Ungroup (Ctrl/Cmd+Shift+G)"),
    designButton("align", "Align & flip", arrangeDialog),
    designButton("merge", "Merge into sticker", mergeDialog),
    designButton("unmerge", "Unmerge", unmergeSelection)
  );
  document.querySelector(".toolbar").after(toolbar);

  const panel = el("div", {id: "design-properties"},
    el("h2", {}, "Design tools"),
    el("div", {class: "design-grid"},
      designButton("warp", "Warp", warpDialog),
      designButton("crop", "Crop", cropDialog),
      designButton("fill-style", "Photo & pattern fill", fillDialog),
      designButton("curved-text", "Curved text", curvedTextDialog),
      designButton("edit-monogram", "Edit monogram", () => monogramDialog(requireObject((o) => !!o.monogram))),
      designButton("split-colors", "Split into colors", splitColorsDialog)
    ),
    el("div", {id: "image-attribution", class: "muted"})
  );
  $("property-fields").after(panel);

  const interior = $("s-interiorCuts");
  interior.addEventListener("change", () => {
    if (interior.checked) doc.interiorCuts = true;
    else delete doc.interiorCuts;
    commit();
  });

  syncDesign();
}

function syncDesign() {
  if (!$("design-properties")) return;
  if (typeof refreshFontPickers === "function") refreshFontPickers();
  const objects = selectionObjects();
  const o = current();
  const editable = !!o && !o.locked;
  const anyEditable = objects.some((item) => !item.locked);
  $("select-all").disabled = !doc.objects.some((item) => !item.hidden && !item.locked);
  $("group").disabled = objects.length < 2 || objects.some((item) => item.locked);
  $("ungroup").disabled = !objects.some((item) => item.groups && item.groups.length) || objects.some((item) => item.locked);
  $("align").disabled = !anyEditable;
  $("merge").disabled = objects.length < 2 || objects.some((item) => item.locked || item.hidden);
  $("unmerge").hidden = !(objects.length === 1 && o && o.merged);
  $("unmerge").disabled = !editable;
  $("design-properties").hidden = !o;
  $("warp").disabled = !editable || objects.length > 1;
  $("crop").hidden = !(objects.length === 1 && o.type === "image");
  if ($("save-edited-photo")) {
    $("save-edited-photo").hidden = !(objects.length === 1 && hasPhotoEdits(o));
    $("save-edited-photo").disabled = !editable;
  }
  $("crop").disabled = !editable;
  $("split-colors").hidden = !(objects.length === 1 && o.type === "image");
  $("split-colors").disabled = !editable;
  $("fill-style").hidden = !(objects.length === 1 && o.type !== "image");
  $("fill-style").disabled = !editable;
  $("curved-text").hidden = !(objects.length === 1 && o.type === "text" && !o.monogram);
  $("curved-text").disabled = !editable;
  $("edit-monogram").hidden = !(objects.length === 1 && o.monogram);
  $("edit-monogram").disabled = !editable;
  if (objects.length > 1) {
    $("delete").disabled = objects.some((item) => item.locked);
    $("property-fields").hidden = true;
    $("properties-empty").hidden = false;
    $("properties-empty").textContent = `${objects.length} objects selected`;
  } else {
    $("properties-empty").textContent = "Select an object to edit it.";
  }
  $("s-interiorCuts").checked = !!doc.interiorCuts;

  const attribution = $("image-attribution");
  attribution.replaceChildren();
  let asset = null;
  if (o && o.type === "image") asset = assetPool.get(o.asset);
  else if (o && o.fillStyle && o.fillStyle.type === "photo") asset = assetPool.get(o.fillStyle.asset);
  if (asset && asset.attribution) {
    const a = asset.attribution;
    attribution.append(el("p", {}, `${a.title || o.name} · ${a.source || ""} · ${a.license || ""}`));
    if (a.creator) attribution.append(el("p", {}, `Creator: ${a.creator}`));
  }
}

initializeDesignUI();
