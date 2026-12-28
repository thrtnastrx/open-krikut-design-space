"use strict";

/* ---------- Design tool dialogs ---------- */

function designField(label, input) { return el("label", {}, label, input); }
function designInput(type, value, attrs = {}) {
  return el("input", {type, value: String(value), ...attrs});
}
function designSelect(options, value, attrs = {}) {
  const select = el("select", attrs, ...options.map(([v, label]) => el("option", {value: v}, label)));
  select.value = value;
  return select;
}
function numericValue(input, label, min, max) {
  const value = Number(input.value);
  if (String(input.value).trim() === "" || !Number.isFinite(value) || value < min || value > max) {
    throw new Error(`${label} must be between ${min} and ${max}.`);
  }
  return value;
}
function dialogActions(applyLabel, action, error) {
  const apply = el("button", {class: "primary", id: "design-apply", type: "button"}, applyLabel);
  apply.addEventListener("click", async () => {
    apply.disabled = true;
    error.textContent = "";
    try { await action(); }
    catch (e) { error.textContent = e.message || String(e); }
    finally { apply.disabled = false; }
  });
  return el("div", {class: "dialog-actions"},
    el("button", {type: "button", onclick: () => closeDialog()}, "Cancel"), apply);
}
function requireObject(predicate = () => true, message = "Select an unlocked object first.") {
  const o = current();
  if (!o || o.locked || !predicate(o)) throw new Error(message);
  return o;
}
function checkTarget(o, reference) {
  if (doc !== reference || !doc.objects.includes(o) || o.locked) {
    throw new Error("The object changed or is locked. Open the tool again.");
  }
}
async function storeAsset(asset) {
  const id = uid();
  await loadImage(id, asset);
  assetPool.set(id, asset);
  return id;
}
async function readArtworkFile(file) {
  if (file.size > 15 * 1024 * 1024) throw new Error(`${file.name} is larger than 15 MB.`);
  const url = await readFile(file);
  const asset = await api("/api/import", {name: file.name, data: url.split(",")[1] || "", saveToLibrary: true});
  if (asset.pdf) throw new Error("Choose a PNG, JPEG, or SVG image.");
  showPhotoLibraryWarning(asset);
  return asset;
}
function previewCanvas(o, maxWidth = 480, maxHeight = 280) {
  const scale = Math.min(maxWidth / o.w, maxHeight / o.h, 12);
  const c = makeCanvas(o.w * scale, o.h * scale);
  const g = c.getContext("2d");
  g.scale(c.width / o.w, c.height / o.h);
  drawObject(g, {...o, x: o.w / 2, y: o.h / 2, rotation: 0, opacity: 1, hidden: false});
  c.className = "design-preview";
  return c;
}
function replacePreview(host, o) {
  host.replaceChildren(previewCanvas(o));
}
function localArtwork(o, scale = 16) {
  scale = Math.min(scale, 2400 / Math.max(o.w, o.h));
  const c = makeCanvas(o.w * scale, o.h * scale);
  const g = c.getContext("2d");
  g.scale(c.width / o.w, c.height / o.h);
  drawObject(g, {...o, x: o.w / 2, y: o.h / 2, rotation: 0, opacity: 1,
    hidden: false, flipX: false, flipY: false});
  return c;
}
function fitTextObject(o, change) {
  const before = textLayout(o);
  change();
  const after = textLayout(o);
  const unit = o.w / before.width;
  o.w = clamp(round(after.width * unit, 3), .5, 500);
  o.h = clamp(round(after.height * unit, 3), .5, 500);
  const e = extent(o), edge = doc.margin + doc.border;
  const scale = Math.min(1, (W - 2 * edge) / e.w, (H - 2 * edge) / e.h);
  if (scale < 1) {
    o.w = Math.max(.5, round(o.w * scale, 3));
    o.h = Math.max(.5, round(o.h * scale, 3));
  }
}

/* ---------- Merge and unmerge ---------- */

function mergeDialog() {
  const objects = selectionObjects();
  if (objects.length < 2) throw new Error("Select at least two objects to merge.");
  if (objects.some((o) => o.locked || o.hidden)) throw new Error("Show and unlock all selected objects before merging.");
  const reference = doc;
  const connect = el("input", {type: "checkbox", id: "merge-connect", checked: true});
  const bridge = designInput("number", 3, {min: 1, max: 20, step: .5, id: "merge-bridge"});
  const colorInput = designInput("color", doc.borderColor, {id: "merge-color"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  openDialog("Merge into one sticker",
    el("p", {class: "muted"}, "Combine the selected objects into one sticker with a shared cut border. You can unmerge it later to edit the original objects."),
    el("label", {class: "check"}, connect, "Connect separated objects"),
    designField("Connection width (mm)", bridge),
    designField("Connection color", colorInput),
    error,
    dialogActions("Merge", async () => {
      const width = numericValue(bridge, "Connection width", 1, 20);
      await mergeObjects(objects, reference, connect.checked, width, colorInput.value);
      closeDialog();
    }, error)
  );
}

async function mergeObjects(objects, reference, connect = true, bridge = 3, connectionColor = doc.borderColor) {
  for (const o of objects) checkTarget(o, reference);
  const snapshot = state();
  let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
  for (const o of objects) {
    const e = extent(o);
    left = Math.min(left, o.x - e.w / 2); right = Math.max(right, o.x + e.w / 2);
    top = Math.min(top, o.y - e.h / 2); bottom = Math.max(bottom, o.y + e.h / 2);
  }
  // Include room for rounded connection ends.
  const padding = connect ? bridge / 2 + .25 : .25;
  left -= padding; top -= padding; right += padding; bottom += padding;
  const w = right - left, h = bottom - top;
  const scale = Math.min(16, 3000 / Math.max(w, h));
  const c = makeCanvas(Math.ceil(w * scale), Math.ceil(h * scale));
  const g = c.getContext("2d");
  g.scale(c.width / w, c.height / h);
  g.translate(-left, -top);
  const ordered = doc.objects.filter((o) => objects.includes(o));
  ordered.forEach((o) => drawObject(g, o));
  const result = await api("/api/design/merge", {
    image: c.toDataURL("image/png"), scale, bridge, color: connectionColor, connect
  });
  if (doc !== reference || state() !== snapshot) throw new Error("The sheet changed while merging. Try again.");
  const id = await storeAsset(result.asset);
  if (doc !== reference || state() !== snapshot) throw new Error("The sheet changed while merging. Try again.");
  const frame = {x: left + w / 2, y: top + h / 2, w, h};
  const merged = makeObject("image", {
    name: "Merged sticker", asset: id, x: frame.x, y: frame.y, w, h,
    merged: {objects: structuredClone(ordered), frame}
  });
  // Preserve a group shared by every merged object.
  const shared = [];
  const first = ordered[0].groups || [];
  for (const group of first) {
    if (ordered.every((o) => (o.groups || [])[shared.length] === group)) shared.push(group);
    else break;
  }
  if (shared.length) merged.groups = shared;
  const index = Math.max(...ordered.map((o) => doc.objects.indexOf(o)));
  const next = [];
  doc.objects.forEach((o, i) => {
    if (!ordered.includes(o)) next.push(o);
    if (i === index) next.push(merged);
  });
  doc.objects = next;
  setSelection([merged.id]);
  commit();
}

function unmergeSelection() {
  const o = requireObject((item) => !!item.merged, "Select a merged sticker to unmerge.");
  const children = structuredClone(o.merged.objects);
  if (!canAdd(children.length - 1)) return;
  const f = o.merged.frame;
  const sx = o.w / f.w, sy = o.h / f.h;
  for (const child of children) {
    let x = (child.x - f.x) * sx, y = (child.y - f.y) * sy;
    if (o.flipX) x = -x;
    if (o.flipY) y = -y;
    const p = rotatePoint(x, y, o.rotation);
    child.x = clamp(round(o.x + p.x, 3), -500, 500);
    child.y = clamp(round(o.y + p.y, 3), -500, 500);
    const angle = child.rotation * Math.PI / 180;
    const cw = Math.hypot(Math.cos(angle) * sx, Math.sin(angle) * sy);
    const ch = Math.hypot(Math.sin(angle) * sx, Math.cos(angle) * sy);
    child.w = clamp(round(child.w * cw, 3), .5, 500);
    child.h = clamp(round(child.h * ch, 3), .5, 500);
    let rotation = child.rotation;
    if (o.flipX) { child.flipX = !child.flipX; rotation = -rotation; }
    if (o.flipY) { child.flipY = !child.flipY; rotation = -rotation; }
    child.rotation = normalizeAngle(rotation + o.rotation);
    child.opacity = clamp(child.opacity * o.opacity, .05, 1);
    child.locked = false;
  }
  const existing = new Set(doc.objects.filter((item) => item !== o).map((item) => item.id));
  for (const child of children) {
    if (existing.has(child.id)) child.id = uid();
    existing.add(child.id);
  }
  doc.objects.splice(doc.objects.indexOf(o), 1, ...children);
  setSelection(children.map((child) => child.id));
  commit();
  if (o.crop || o.warp) toast("Restored the original objects without the merged sticker's crop or warp.");
}

/* ---------- Warp ---------- */

function warpDialog() {
  const o = requireObject();
  const reference = doc;
  const type = designSelect([
    ["none", "None"], ["arc", "Arc"], ["wave", "Wave"], ["flag", "Flag"],
    ["bulge", "Bulge"], ["pinch", "Pinch"], ["twist", "Twist"], ["perspective", "Perspective"]
  ], o.warp ? o.warp.type : "arc", {id: "warp-type"});
  const amount = designInput("range", o.warp ? o.warp.amount : 40, {min: -100, max: 100, step: 1, id: "warp-amount"});
  const value = el("output", {}, amount.value);
  const host = el("div", {class: "design-preview-host"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  let timer;
  const draft = () => {
    const copy = {...o};
    if (type.value === "none") delete copy.warp;
    else copy.warp = {type: type.value, amount: Number(amount.value)};
    return copy;
  };
  const update = () => {
    value.textContent = amount.value;
    clearTimeout(timer);
    timer = setTimeout(() => replacePreview(host, draft()), 60);
  };
  type.addEventListener("change", update);
  amount.addEventListener("input", update);
  openDialog("Warp",
    host, designField("Style", type),
    el("label", {}, el("span", {}, "Amount ", value), amount),
    error,
    dialogActions("Apply warp", () => {
      checkTarget(o, reference);
      const copy = draft();
      if (copy.warp) o.warp = copy.warp; else delete o.warp;
      commit(); closeDialog();
    }, error)
  );
  dialogCleanup = () => clearTimeout(timer);
  replacePreview(host, draft());
}

/* ---------- Monograms and curved text ---------- */

function monogramDialog(existing = null) {
  const reference = doc;
  const letters = designInput("text", existing ? existing.text : "ABC", {maxlength: 3, id: "monogram-letters"});
  const style = designSelect([
    ["circle", "Circle"], ["classic", "Classic three-letter"], ["stacked", "Stacked"],
    ["diamond", "Diamond"], ["square", "Square"]
  ], existing ? existing.monogram.style : "circle", {id: "monogram-style"});
  const fontInput = designSelect([...$("p-font").options].map((option) => [option.value, option.textContent]),
    existing ? existing.font : "Georgia", {id: "monogram-font"});
  const fill = designInput("color", existing ? existing.fill : "#20343b", {id: "monogram-fill"});
  const accent = designInput("color", existing ? existing.monogram.accent : "#168c85", {id: "monogram-accent"});
  const host = el("div", {class: "design-preview-host"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  const draft = () => {
    const text = letters.value.trim();
    if (!text || graphemes(text).length > 3) throw new Error("Enter 1 to 3 letters.");
    const o = existing ? structuredClone(existing) : makeObject("text");
    Object.assign(o, {
      text, font: fontInput.value, align: "center", bold: true,
      fill: fill.value, monogram: {style: style.value, accent: accent.value}
    });
    delete o.curve; delete o.letterSpacing;
    if (!existing) { o.name = `Monogram ${text.toUpperCase()}`; o.w = 35; o.h = 35; }
    const t = textLayout(o);
    o.h = clamp(round(o.w * t.height / t.width, 3), .5, 500);
    return o;
  };
  const update = () => {
    try { replacePreview(host, draft()); error.textContent = ""; }
    catch (e) { error.textContent = e.message; }
  };
  for (const input of [letters, style, fontInput, fill, accent]) input.addEventListener("input", update);
  openDialog(existing ? "Edit monogram" : "Create monogram",
    host, designField("Initials (1–3 letters)", letters),
    el("div", {class: "fields"},
      designField("Style", style), designField("Font", fontInput),
      designField("Letter color", fill), designField("Frame color", accent)),
    error,
    dialogActions(existing ? "Apply monogram" : "Add monogram", () => {
      const result = draft();
      if (existing) {
        checkTarget(existing, reference);
        Object.assign(existing, result);
        delete existing.curve; delete existing.letterSpacing;
        commit();
      } else {
        if (doc !== reference) throw new Error("The sheet changed. Open the tool again.");
        addObject(result);
      }
      closeDialog();
    }, error)
  );
  enhanceFontSelect($("monogram-font"));
  update();
}

function curvedTextDialog() {
  const o = requireObject((item) => item.type === "text" && !item.monogram, "Select a text object first.");
  const reference = doc;
  const curve = designInput("range", o.curve || 0, {min: -360, max: 360, step: 5, id: "text-curve"});
  const spacing = designInput("number", o.letterSpacing || 0, {min: -20, max: 100, step: 1, id: "text-spacing"});
  const output = el("output", {}, `${curve.value}°`);
  const host = el("div", {class: "design-preview-host"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  const draft = () => {
    const copy = structuredClone(o);
    const c = numericValue(curve, "Curve", -360, 360);
    const s = numericValue(spacing, "Letter spacing", -20, 100);
    fitTextObject(copy, () => {
      if (c) copy.curve = c; else delete copy.curve;
      if (s) copy.letterSpacing = s; else delete copy.letterSpacing;
    });
    return copy;
  };
  const update = () => {
    output.textContent = `${curve.value}°`;
    try { replacePreview(host, draft()); error.textContent = ""; }
    catch (e) { error.textContent = e.message; }
  };
  curve.addEventListener("input", update);
  spacing.addEventListener("input", update);
  const reset = el("button", {type: "button", onclick: () => { curve.value = "0"; spacing.value = "0"; update(); }}, "Straighten text");
  openDialog("Curved text and spacing",
    host,
    el("label", {}, el("span", {}, "Curve ", output), curve),
    el("p", {class: "muted"}, "Positive values curve upward; negative values curve downward. Curved text joins multiple lines into one line."),
    designField("Letter spacing", spacing), reset, error,
    dialogActions("Apply text style", () => {
      checkTarget(o, reference);
      const copy = draft();
      for (const key of ["curve", "letterSpacing", "w", "h"]) {
        if (key in copy) o[key] = copy[key]; else delete o[key];
      }
      commit(); closeDialog();
    }, error)
  );
  update();
}

/* ---------- Crop ---------- */

const cropShapes = ["star", "ellipse", "heart", "triangle", "hexagon"];

function cropShapePath(c, shape, x, y, w, h) {
  c.save();
  c.translate(x + w / 2, y + h / 2);
  shapePath(c, {type: shape, w, h, strokeWidth: 0, radius: 0});
  c.restore();
}

function cropImageCanvas(source, crop, width, height) {
  const sw = source.naturalWidth || source.width, sh = source.naturalHeight || source.height;
  const c = makeCanvas(width, height);
  const g = c.getContext("2d");
  if (crop.shape) {
    cropShapePath(g, crop.shape, 0, 0, c.width, c.height);
    g.clip();
  }
  g.drawImage(source,
    sw * crop.left, sh * crop.top,
    sw * (1 - crop.left - crop.right), sh * (1 - crop.top - crop.bottom),
    0, 0, c.width, c.height);
  return c;
}

function cropDialog() {
  const o = requireObject((item) => item.type === "image", "Select an image to crop.");
  const reference = doc;
  const source = imageSource(o);
  if (!source) throw new Error("The image is not available.");
  const sw = source.naturalWidth || source.width, sh = source.naturalHeight || source.height;
  const scale = Math.min(500 / sw, 320 / sh);
  const c = makeCanvas(sw * scale, sh * scale);
  c.className = "design-preview crop-preview";
  c.id = "crop-preview";
  const initial = o.crop || {left: 0, top: 0, right: 0, bottom: 0};
  const inputs = {};
  const fields = el("div", {class: "fields"});
  for (const side of ["left", "top", "right", "bottom"]) {
    inputs[side] = designInput("number", round(initial[side] * 100, 1), {
      min: 0, max: 98, step: 1, id: "crop-" + side
    });
    fields.append(designField(`${side[0].toUpperCase() + side.slice(1)} (%)`, inputs[side]));
  }
  let shape = cropShapes.includes(initial.shape) ? initial.shape : "rectangle";
  let pendingShape = false;
  const shapeButtons = {};
  const shapePicker = el("div", {class: "crop-shapes", role: "group", "aria-label": "Crop shape"});
  for (const name of ["rectangle", ...cropShapes]) {
    const label = name[0].toUpperCase() + name.slice(1);
    const button = el("button", {
      type: "button", id: "crop-shape-" + name, "aria-pressed": String(shape === name),
      onclick: () => {
        if (start) return;
        shape = name;
        pendingShape = name !== "rectangle";
        c.style.cursor = "crosshair";
        updateShapes();
        redraw();
      }
    }, label);
    shapeButtons[name] = button;
    shapePicker.append(button);
  }
  function updateShapes() {
    for (const [name, button] of Object.entries(shapeButtons)) {
      button.setAttribute("aria-pressed", String(name === shape));
    }
  }
  const hint = el("p", {class: "muted"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  const read = () => {
    const crop = {};
    for (const side of Object.keys(inputs)) crop[side] = numericValue(inputs[side], "Crop", 0, 98) / 100;
    if (crop.left + crop.right > .98 || crop.top + crop.bottom > .98) {
      throw new Error("Leave at least 2% of the image width and height.");
    }
    if (shape !== "rectangle") crop.shape = shape;
    return crop;
  };
  const redraw = () => {
    const g = c.getContext("2d");
    g.clearRect(0, 0, c.width, c.height);
    g.drawImage(source, 0, 0, c.width, c.height);
    const apply = $("design-apply");
    if (apply && c.isConnected) apply.disabled = pendingShape;
    if (pendingShape) {
      hint.textContent = `Drag across the image to create the ${shape} crop.`;
      error.textContent = "";
      return;
    }
    hint.textContent = shape === "rectangle"
      ? "Drag across the image to choose the area to keep, or enter percentages."
      : "Drag inside the shape to move it, or drag outside it to create a new one. The area outside the shape becomes transparent.";
    try {
      const cr = read();
      const x = cr.left * c.width, y = cr.top * c.height;
      const w = (1 - cr.left - cr.right) * c.width, h = (1 - cr.top - cr.bottom) * c.height;
      if (cr.shape) {
        const overlay = makeCanvas(c.width, c.height);
        const og = overlay.getContext("2d");
        og.fillStyle = "#00000099";
        og.fillRect(0, 0, overlay.width, overlay.height);
        og.globalCompositeOperation = "destination-out";
        cropShapePath(og, cr.shape, x, y, w, h);
        og.fill();
        g.drawImage(overlay, 0, 0);
        cropShapePath(g, cr.shape, x, y, w, h);
        g.strokeStyle = "#00000099"; g.lineWidth = 4; g.stroke();
        g.strokeStyle = "#ffffff"; g.lineWidth = 2; g.stroke();
      } else {
        g.fillStyle = "#00000099";
        g.beginPath(); g.rect(0, 0, c.width, c.height); g.rect(x, y, w, h);
        g.fill("evenodd");
        g.strokeStyle = "#ffffff"; g.lineWidth = 2; g.strokeRect(x, y, w, h);
      }
      error.textContent = "";
    } catch (e) { error.textContent = e.message; }
  };
  let start = null;
  let moving = null;
  let activePointer = null;
  const point = (e) => {
    const r = c.getBoundingClientRect();
    return {x: clamp((e.clientX - r.left) / r.width, 0, 1), y: clamp((e.clientY - r.top) / r.height, 0, 1)};
  };
  const insideShape = (p) => {
    if (pendingShape || shape === "rectangle") return false;
    try {
      const cr = read();
      const g = c.getContext("2d");
      cropShapePath(g, shape, cr.left * c.width, cr.top * c.height,
        (1 - cr.left - cr.right) * c.width, (1 - cr.top - cr.bottom) * c.height);
      return g.isPointInPath(p.x * c.width, p.y * c.height);
    } catch { return false; }
  };
  const moveCrop = (original, dx, dy) => {
    const w = 1 - original.left - original.right;
    const h = 1 - original.top - original.bottom;
    const left = clamp(original.left + dx, 0, Math.max(0, 1 - w));
    const top = clamp(original.top + dy, 0, Math.max(0, 1 - h));
    inputs.left.value = String(round(left * 100, 4));
    inputs.right.value = String(round(Math.max(0, 1 - left - w) * 100, 4));
    inputs.top.value = String(round(top * 100, 4));
    inputs.bottom.value = String(round(Math.max(0, 1 - top - h) * 100, 4));
    redraw();
  };
  c.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || start) return;
    start = point(e);
    activePointer = e.pointerId;
    moving = insideShape(start) ? read() : null;
    if (moving) c.style.cursor = "grabbing";
    c.setPointerCapture(e.pointerId);
  });
  c.addEventListener("pointermove", (e) => {
    const p = point(e);
    if (!start) {
      c.style.cursor = insideShape(p) ? "grab" : "crosshair";
      return;
    }
    if (e.pointerId !== activePointer) return;
    if (moving) {
      moveCrop(moving, p.x - start.x, p.y - start.y);
      return;
    }
    if (Math.abs(p.x - start.x) < .02 || Math.abs(p.y - start.y) < .02) return;
    pendingShape = false;
    inputs.left.value = String(round(Math.min(start.x, p.x) * 100, 2));
    inputs.right.value = String(round((1 - Math.max(start.x, p.x)) * 100, 2));
    inputs.top.value = String(round(Math.min(start.y, p.y) * 100, 2));
    inputs.bottom.value = String(round((1 - Math.max(start.y, p.y)) * 100, 2));
    redraw();
  });
  const finishPointer = (e) => {
    if (!start || e.pointerId !== activePointer) return;
    if (e.type !== "pointerup" && moving) {
      for (const side of ["left", "top", "right", "bottom"]) {
        inputs[side].value = String(round(moving[side] * 100, 4));
      }
      redraw();
    }
    start = null;
    moving = null;
    activePointer = null;
    c.style.cursor = insideShape(point(e)) ? "grab" : "crosshair";
  };
  c.addEventListener("pointerup", finishPointer);
  c.addEventListener("pointercancel", finishPointer);
  c.addEventListener("lostpointercapture", (e) => {
    if (e.pointerId !== activePointer) return;
    start = null; moving = null; activePointer = null;
    c.style.cursor = "crosshair";
  });
  c.tabIndex = 0;
  c.setAttribute("aria-label", "Crop preview. Use arrow keys to move a crop shape.");
  c.addEventListener("pointerdown", () => c.focus({preventScroll: true}));
  c.addEventListener("keydown", (e) => {
    const directions = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
    if (!directions[e.key] || pendingShape || shape === "rectangle" || start) return;
    e.preventDefault();
    e.stopPropagation();
    try {
      const step = e.shiftKey ? .05 : .01;
      moveCrop(read(), directions[e.key][0] * step, directions[e.key][1] * step);
    } catch (err) { error.textContent = err.message; }
  });
  Object.values(inputs).forEach((input) => input.addEventListener("input", () => {
    if (pendingShape) {
      try {
        read();
        pendingShape = false;
      } catch { /* Keep waiting until the entered crop is valid. */ }
    }
    redraw();
  }));
  const reset = el("button", {type: "button", id: "crop-reset", onclick: () => {
    shape = "rectangle";
    pendingShape = false;
    updateShapes();
    Object.values(inputs).forEach((input) => input.value = "0"); redraw();
  }}, "Reset crop");
  const libraryChoice = editedPhotoChoice("crop-library-mode");
  openDialog("Crop image",
    el("div", {class: "crop-shape-label"}, "Crop shape"),
    shapePicker,
    el("div", {class: "design-preview-host"}, c),
    hint,
    fields, el("div", {class: "crop-save-row"}, reset, libraryChoice.element), error,
    dialogActions("Apply crop", async () => {
      await libraryChoice.ready;
      if (!c.isConnected) return;
      checkTarget(o, reference);
      if (pendingShape) throw new Error(`Drag across the image to create the ${shape} crop.`);
      const previous = JSON.stringify(o.crop || null);
      const previouslyEdited = hasPhotoEdits(o);
      const crop = read();
      applyCrop(o, crop);
      const changed = previous !== JSON.stringify(o.crop || null);
      commit(); closeDialog();
      saveAppliedPhotoEdit(o, libraryChoice, "crop", changed, previouslyEdited);
    }, error)
  );
  redraw();
}

function applyCrop(o, crop) {
  const old = o.crop || {left: 0, top: 0, right: 0, bottom: 0};
  const oldW = 1 - old.left - old.right, oldH = 1 - old.top - old.bottom;
  const newW = 1 - crop.left - crop.right, newH = 1 - crop.top - crop.bottom;
  const w = o.w * newW / oldW, h = o.h * newH / oldH;
  if (w < .5 || h < .5 || w > 500 || h > 500) {
    throw new Error("The resulting image size must be between 0.5 and 500 mm.");
  }
  let x = ((crop.left + newW / 2 - old.left) / oldW - .5) * o.w;
  let y = ((crop.top + newH / 2 - old.top) / oldH - .5) * o.h;
  if (o.flipX) x = -x;
  if (o.flipY) y = -y;
  const p = rotatePoint(x, y, o.rotation);
  o.x = clamp(round(o.x + p.x, 3), -500, 500);
  o.y = clamp(round(o.y + p.y, 3), -500, 500);
  o.w = round(w, 3); o.h = round(h, 3);
  if (crop.shape || ["left", "top", "right", "bottom"].some((side) => crop[side] > 0)) o.crop = {...crop};
  else delete o.crop;
}

/* ---------- Photo and pattern fills ---------- */

function fillDialog() {
  const o = requireObject((item) => item.type !== "image", "Select a shape or text object to fill.");
  const reference = doc;
  const initial = o.fillStyle || {};
  const type = designSelect([["solid", "Solid color"], ["photo", "Photo"], ["pattern", "Pattern"]],
    initial.type || "pattern", {id: "fill-type"});
  const base = designInput("color", o.fill, {id: "fill-base"});
  const pattern = designSelect([
    ["stripes", "Stripes"], ["diagonal", "Diagonal stripes"], ["dots", "Dots"],
    ["checker", "Checkerboard"], ["grid", "Grid"], ["hearts", "Hearts"]
  ], initial.pattern || "dots", {id: "fill-pattern"});
  const patternColor = designInput("color", initial.color || "#ffffff", {id: "fill-pattern-color"});
  const patternSize = designInput("number", initial.type === "pattern" ? initial.scale : 4,
    {min: .5, max: 50, step: .5, id: "fill-pattern-size"});
  const photo = el("select", {id: "fill-photo"});
  const available = new Map();
  walkObjects(doc.objects, (item) => {
    if (item.type === "image" && !available.has(item.asset)) available.set(item.asset, item.name);
    if (item.fillStyle && item.fillStyle.type === "photo" && !available.has(item.fillStyle.asset)) {
      available.set(item.fillStyle.asset, item.name + " fill");
    }
  });
  for (const [id, name] of available) photo.append(el("option", {value: id}, name));
  if (initial.type === "photo") photo.value = initial.asset;
  const upload = el("input", {type: "file", accept: ".png,.jpg,.jpeg,.svg", id: "fill-upload"});
  const zoomInput = designInput("number", initial.type === "photo" ? initial.scale || 1 : 1,
    {min: .1, max: 10, step: .1, id: "fill-zoom"});
  const x = designInput("range", initial.type === "photo" ? initial.x || 0 : 0, {min: -100, max: 100, id: "fill-x"});
  const y = designInput("range", initial.type === "photo" ? initial.y || 0 : 0, {min: -100, max: 100, id: "fill-y"});
  const chooseLibraryPhoto = photoLibraryPickerButton(async (asset, name) => {
    const id = await storeAsset(asset);
    photo.append(el("option", {value: id}, name));
    photo.value = id;
    update();
  }, {id: "fill-my-photos"});
  const photoFields = el("div", {},
    designField("Image", photo), designField("Upload image", upload), chooseLibraryPhoto,
    designField("Zoom", zoomInput),
    el("div", {class: "fields"}, designField("Horizontal position", x), designField("Vertical position", y)));
  const patternFields = el("div", {class: "fields"},
    designField("Pattern", pattern), designField("Pattern color", patternColor),
    designField("Pattern size (mm)", patternSize));
  const host = el("div", {class: "design-preview-host"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  const draft = () => {
    const copy = {...o, fill: base.value};
    delete copy.fillStyle;
    if (type.value === "photo") {
      if (!photo.value) throw new Error("Upload or choose an image for the fill.");
      copy.fillStyle = {type: "photo", asset: photo.value,
        scale: numericValue(zoomInput, "Zoom", .1, 10), x: Number(x.value), y: Number(y.value)};
    } else if (type.value === "pattern") {
      copy.fillStyle = {type: "pattern", pattern: pattern.value, color: patternColor.value,
        scale: numericValue(patternSize, "Pattern size", .5, 50)};
    }
    return copy;
  };
  const update = () => {
    photoFields.hidden = type.value !== "photo";
    patternFields.hidden = type.value !== "pattern";
    try { replacePreview(host, draft()); error.textContent = ""; }
    catch (e) { error.textContent = e.message; }
  };
  upload.addEventListener("change", async () => {
    try {
      if (!upload.files[0]) return;
      const file = upload.files[0];
      const id = await storeAsset(await readArtworkFile(file));
      photo.append(el("option", {value: id}, file.name));
      photo.value = id;
      update();
    } catch (e) { error.textContent = e.message; }
  });
  for (const input of [type, base, pattern, patternColor, patternSize, photo, zoomInput, x, y]) {
    input.addEventListener("input", update);
    input.addEventListener("change", update);
  }
  openDialog("Fill", host, designField("Fill type", type),
    designField("Base color", base), patternFields, photoFields, error,
    dialogActions("Apply fill", () => {
      checkTarget(o, reference);
      const copy = draft();
      o.fill = copy.fill;
      if (copy.fillStyle) o.fillStyle = copy.fillStyle; else delete o.fillStyle;
      commit(); closeDialog();
    }, error));
  update();
}

/* ---------- Color separation ---------- */

function recolorLayer(layer, colorValue) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => {
      const c = makeCanvas(image.naturalWidth, image.naturalHeight), g = c.getContext("2d");
      g.drawImage(image, 0, 0);
      g.globalCompositeOperation = "source-in";
      g.fillStyle = colorValue; g.fillRect(0, 0, c.width, c.height);
      resolve({...layer.asset, src: c.toDataURL("image/png")});
    };
    image.onerror = () => reject(new Error("Could not recolor the layer."));
    image.src = layer.asset.src;
  });
}

function splitColorsDialog() {
  const o = requireObject((item) => item.type === "image", "Select an image to split into color layers.");
  const reference = doc;
  const count = designInput("number", 4, {min: 2, max: 9, step: 1, id: "split-count"});
  const list = el("div", {class: "color-layers", id: "split-layers"});
  const keep = el("input", {type: "checkbox", id: "split-keep"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  let layers = [], sequence = 0;
  const generate = async () => {
    const seq = ++sequence;
    layers = [];
    list.replaceChildren(el("p", {class: "muted"}, "Separating colors…"));
    try {
      const n = numericValue(count, "Number of colors", 2, 9);
      if (!Number.isInteger(n)) throw new Error("Choose a whole number of colors.");
      const result = await api("/api/design/colors", {image: localArtwork(o).toDataURL("image/png"), colors: n});
      if (seq !== sequence) return;
      layers = result.layers.map((layer) => ({...layer, include: true, newColor: layer.color}));
      list.replaceChildren(...layers.map((layer, i) => {
        const include = el("input", {type: "checkbox", checked: true, "aria-label": `Include color ${i + 1}`});
        const input = designInput("color", layer.color, {"aria-label": `Color ${i + 1}`});
        const img = el("img", {src: layer.asset.src, alt: `Color layer ${i + 1}`});
        include.addEventListener("change", () => { layer.include = include.checked; });
        input.addEventListener("change", async () => {
          try {
            layer.newColor = input.value;
            img.src = (await recolorLayer(layer, input.value)).src;
          } catch (e) { error.textContent = e.message; }
        });
        return el("div", {class: "color-layer"}, include, img, input, el("span", {}, `Layer ${i + 1}`));
      }));
      error.textContent = "";
    } catch (e) {
      if (seq === sequence) { list.replaceChildren(); error.textContent = e.message; }
    }
  };
  count.addEventListener("change", generate);
  openDialog("Split into color layers",
    designField("Number of colors (2–9)", count), list,
    el("label", {class: "check"}, keep, "Keep the original image as a hidden layer"),
    error,
    dialogActions("Create layers", async () => {
      checkTarget(o, reference);
      if (!layers.length) throw new Error("Wait for the color layers to be generated.");
      const chosen = layers.filter((layer) => layer.include);
      if (!chosen.length) throw new Error("Include at least one color layer.");
      if (!canAdd(chosen.length - (keep.checked ? 0 : 1))) return;
      const snapshot = state();
      const group = uid();
      const created = [];
      for (let i = 0; i < chosen.length; i++) {
        const layer = chosen[i];
        const asset = layer.newColor === layer.color ? layer.asset : await recolorLayer(layer, layer.newColor);
        const original = assetPool.get(o.asset);
        if (original && original.attribution) asset.attribution = {...original.attribution};
        const id = await storeAsset(asset);
        created.push(makeObject("image", {
          name: `${o.name} — ${layer.newColor}`.slice(0, 120),
          asset: id, x: o.x, y: o.y, w: o.w, h: o.h,
          rotation: o.rotation, opacity: o.opacity,
          ...(o.flipX ? {flipX: true} : {}), ...(o.flipY ? {flipY: true} : {}),
          groups: [...(o.groups || []), group]
        }));
      }
      if (doc !== reference || state() !== snapshot) throw new Error("The sheet changed. Open the tool again.");
      if (created.some((item) => item.groups.length > 20)) throw new Error("Too many nested groups.");
      const index = doc.objects.indexOf(o);
      if (keep.checked) {
        o.hidden = true;
        doc.objects.splice(index + 1, 0, ...created);
      } else doc.objects.splice(index, 1, ...created);
      setSelection(created.map((item) => item.id));
      commit(); closeDialog();
    }, error)
  );
  dialogCleanup = () => { sequence++; };
  generate();
}
