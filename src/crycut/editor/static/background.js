"use strict";

/* ---------- Non-destructive image background removal ---------- */

function loadMask(src) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve({src, image, rendered: new Map(), bounds: new Map()});
    image.onerror = () => reject(new Error("The browser could not display an image mask."));
    image.src = src;
  });
}

function maskCanvas(width, height) {
  const c = document.createElement("canvas");
  c.width = width;
  c.height = height;
  return c;
}

async function openBackgroundEditor() {
  const target = current();
  if (!target || target.type !== "image" || target.locked) return;
  const objectId = target.id;
  const originalDocument = doc;
  const asset = assetPool.get(target.asset);
  const entry = images.get(target.asset);
  if (!asset || !entry) return;

  const longest = Math.max(asset.width, asset.height);
  const scale = asset.kind === "svg" ? 1500 / longest : Math.min(1, 2048 / longest);
  let width = Math.max(1, Math.round(asset.width * scale));
  let height = Math.max(1, Math.round(asset.height * scale));
  const existing = target.mask ? maskPool.get(target.mask) : null;
  if (existing) {
    width = existing.image.naturalWidth;
    height = existing.image.naturalHeight;
  }

  const originalCanvas = maskCanvas(width, height);
  const originalCtx = originalCanvas.getContext("2d", {willReadFrequently: true});
  const displayed = target.effect && images.has(target.effect.asset)
    ? images.get(target.effect.asset).image : entry.image;
  originalCtx.drawImage(displayed, 0, 0, width, height);
  const original = originalCtx.getImageData(0, 0, width, height);
  const count = width * height;
  let mask = new Uint8Array(count).fill(255);

  function readMask(image) {
    const c = maskCanvas(width, height);
    const g = c.getContext("2d", {willReadFrequently: true});
    g.drawImage(image, 0, 0, width, height);
    const data = g.getImageData(0, 0, width, height).data;
    const result = new Uint8Array(count);
    for (let i = 0; i < count; i++) result[i] = data[i * 4 + 3];
    return result;
  }
  if (existing) mask = readMask(existing.image);
  if (target.removeWhite) {
    let whiteSource = original.data;
    if (displayed !== entry.image) {
      const c = maskCanvas(width, height);
      const g = c.getContext("2d", {willReadFrequently: true});
      g.drawImage(entry.image, 0, 0, width, height);
      whiteSource = g.getImageData(0, 0, width, height).data;
    }
    for (let i = 0; i < count; i++) {
      const p = i * 4;
      const low = Math.min(whiteSource[p], whiteSource[p + 1], whiteSource[p + 2]);
      if (low >= 245) mask[i] = 0;
      else if (low > 225) mask[i] = Math.round(mask[i] * (245 - low) / 20);
    }
  }
  const initial = mask.slice();

  let active = true, busy = false, applying = false;
  let tool = "erase", zoom = 1, showOriginal = false;
  let stroke = null, hover = null, frame = 0;
  let subjects = [];
  const past = [], future = [];

  const resultCanvas = maskCanvas(width, height);
  const resultCtx = resultCanvas.getContext("2d");
  const resultImage = resultCtx.createImageData(width, height);
  resultImage.data.set(original.data);
  const view = el("canvas", {id: "bg-canvas", "aria-label": "Background removal image"});
  view.width = width;
  view.height = height;
  const viewCtx = view.getContext("2d");
  const stage = el("div", {class: "bg-stage"}, view);
  const status = el("p", {id: "bg-status", class: "muted", role: "status"}, "");

  const button = (id, text, onclick, cls = "") =>
    el("button", {id, type: "button", class: cls, onclick}, text);
  const label = (text, input, cls = "") => el("label", {class: cls}, text, input);

  const auto = button("bg-auto", "Automatic removal", () => runAutomatic(), "primary");
  const tools = {
    erase: button("bg-erase", "Erase", () => setTool("erase")),
    restore: button("bg-restore", "Restore", () => setTool("restore")),
    color: button("bg-color", "Remove color", () => setTool("color"))
  };
  const size = el("input", {id: "bg-size", type: "range", min: 1, max: 100, value: 12});
  const softness = el("input", {id: "bg-softness", type: "range", min: 0, max: 100, value: 0});
  const tolerance = el("input", {id: "bg-tolerance", type: "range", min: 0, max: 100, value: 15});
  const contiguous = el("input", {id: "bg-contiguous", type: "checkbox", checked: true});
  const sizeValue = el("span", {}, "12");
  const toleranceValue = el("span", {}, "15%");
  const brushOptions = el("div", {class: "bg-options"},
    el("label", {}, el("span", {}, "Brush size ", sizeValue), size),
    label("Soft edge (%)", softness)
  );
  const colorOptions = el("div", {class: "bg-options", hidden: true},
    el("label", {}, el("span", {}, "Tolerance ", toleranceValue), tolerance),
    label("Connected area only", contiguous, "check")
  );
  // Keep checkbox labels in the same order as the rest of the editor.
  colorOptions.lastChild.prepend(contiguous);

  const subjectSelect = el("select", {id: "bg-subject"});
  const subjectField = label("Subject", subjectSelect);
  subjectField.hidden = true;

  const undoButton = button("bg-undo", "Undo", () => historyStep(false));
  const redoButton = button("bg-redo", "Redo", () => historyStep(true));
  const reset = button("bg-reset", "Reset to original", () => {
    if (busy) return;
    const before = mask.slice();
    mask.fill(255);
    record(before);
    setStatus("Original image restored.");
    refresh();
  });
  const compare = el("input", {id: "bg-compare", type: "checkbox"});
  const zoomOut = button("bg-zoom-out", "−", () => setZoom(zoom / 1.5));
  const zoomIn = button("bg-zoom-in", "+", () => setZoom(zoom * 1.5));
  const zoomFit = button("bg-zoom-fit", "Fit", () => setZoom(1));
  zoomOut.setAttribute("aria-label", "Zoom out");
  zoomIn.setAttribute("aria-label", "Zoom in");
  const cancel = button("bg-cancel", "Cancel", () => closeDialog());
  const apply = button("bg-apply", "Apply", () => applyMask(), "primary");

  const toolbar = el("div", {class: "bg-toolbar"},
    auto, ...Object.values(tools),
    el("span", {class: "spacer"}),
    undoButton, redoButton, reset
  );
  const secondary = el("div", {class: "bg-secondary"},
    brushOptions, colorOptions, subjectField,
    el("span", {class: "spacer"}),
    label("Show original", compare, "check"),
    el("div", {class: "bg-zoom"}, zoomOut, zoomFit, zoomIn)
  );
  compare.parentElement.prepend(compare);
  const libraryChoice = editedPhotoChoice("bg-library-mode");
  const root = el("div", {id: "background-editor"},
    toolbar, secondary, stage, status, libraryChoice.element,
    el("div", {class: "dialog-actions"}, cancel, apply)
  );

  function setStatus(message, error = false) {
    status.textContent = message;
    status.className = error ? "dialog-error" : "muted";
  }
  function same(a, b) {
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
  }
  function record(before) {
    if (same(before, mask)) return false;
    past.push(before);
    future.length = 0;
    const limit = Math.max(2, Math.min(30, Math.floor(96 * 1024 * 1024 / count)));
    while (past.length > limit) past.shift();
    return true;
  }
  function historyStep(forward) {
    if (busy || applying || stroke) return;
    const from = forward ? future : past;
    const to = forward ? past : future;
    if (!from.length) return;
    to.push(mask);
    mask = from.pop();
    refresh();
  }
  function setTool(next) {
    tool = next;
    if (showOriginal) {
      showOriginal = false;
      compare.checked = false;
    }
    for (const [name, b] of Object.entries(tools)) {
      b.setAttribute("aria-pressed", String(name === tool));
      b.classList.toggle("selected", name === tool);
    }
    brushOptions.hidden = tool === "color";
    colorOptions.hidden = tool !== "color";
    if (!busy) {
      setStatus(tool === "color"
        ? "Click the color to remove."
        : tool === "restore" ? "Brush over the image to restore the original."
        : "Brush over the image to erase the background.");
    }
    refresh();
  }
  function fit() {
    if (!active) return;
    const s = Math.min(stage.clientWidth / width, stage.clientHeight / height);
    view.style.width = `${Math.max(1, width * s * zoom)}px`;
    view.style.height = `${Math.max(1, height * s * zoom)}px`;
  }
  function setZoom(value) {
    zoom = clamp(value, 1, 6);
    fit();
    schedule();
  }
  function schedule() {
    if (!frame && active) frame = requestAnimationFrame(() => { frame = 0; paint(); });
  }
  let dirtyImage = true;
  function refresh() {
    dirtyImage = true;
    controls();
    schedule();
  }
  function paint() {
    if (!active) return;
    if (showOriginal) {
      viewCtx.drawImage(originalCanvas, 0, 0);
    } else {
      if (dirtyImage) {
        for (let i = 0; i < count; i++) {
          resultImage.data[i * 4 + 3] = Math.round(original.data[i * 4 + 3] * mask[i] / 255);
        }
        resultCtx.putImageData(resultImage, 0, 0);
        dirtyImage = false;
      }
      viewCtx.clearRect(0, 0, width, height);
      viewCtx.drawImage(resultCanvas, 0, 0);
    }
    if (hover && !showOriginal && tool !== "color" && !busy) {
      const r = view.getBoundingClientRect();
      const px = width / Math.max(1, r.width);
      viewCtx.save();
      viewCtx.beginPath();
      viewCtx.arc(hover.x, hover.y, brushRadius(), 0, Math.PI * 2);
      viewCtx.lineWidth = 3 * px;
      viewCtx.strokeStyle = "#0009";
      viewCtx.stroke();
      viewCtx.lineWidth = 1.5 * px;
      viewCtx.strokeStyle = "#fff";
      viewCtx.stroke();
      viewCtx.restore();
    }
  }
  let automaticAvailable = false;
  function controls() {
    const disabled = busy || applying;
    auto.disabled = disabled || !automaticAvailable;
    for (const b of Object.values(tools)) b.disabled = disabled;
    undoButton.disabled = disabled || !past.length;
    redoButton.disabled = disabled || !future.length;
    reset.disabled = disabled;
    subjectSelect.disabled = disabled;
    apply.disabled = disabled;
    size.disabled = softness.disabled = tolerance.disabled = contiguous.disabled = disabled;
  }
  function brushRadius() {
    return Math.max(.5, Math.max(width, height) * Number(size.value) / 400);
  }
  function position(e) {
    const r = view.getBoundingClientRect();
    return {
      x: (e.clientX - r.left) * width / r.width,
      y: (e.clientY - r.top) * height / r.height
    };
  }
  function dab(p) {
    const radius = brushRadius();
    const soft = Number(softness.value) / 100;
    const x0 = Math.max(0, Math.floor(p.x - radius - 1));
    const x1 = Math.min(width - 1, Math.ceil(p.x + radius + 1));
    const y0 = Math.max(0, Math.floor(p.y - radius - 1));
    const y1 = Math.min(height - 1, Math.ceil(p.y + radius + 1));
    for (let y = y0; y <= y1; y++) {
      for (let x = x0; x <= x1; x++) {
        const d = Math.hypot(x + .5 - p.x, y + .5 - p.y);
        let amount = clamp(radius + .5 - d, 0, 1);
        if (soft > 0 && d > radius * (1 - soft)) {
          amount *= clamp((radius - d) / (radius * soft), 0, 1);
        }
        if (!amount) continue;
        const i = y * width + x;
        // Use the strongest coverage within a stroke to avoid building up
        // soft edges where successive dabs overlap.
        const coverage = Math.round(amount * 255);
        if (coverage <= stroke.coverage[i]) continue;
        stroke.coverage[i] = coverage;
        const before = stroke.before[i];
        mask[i] = tool === "erase"
          ? Math.round(before * (1 - coverage / 255))
          : Math.round(before + (255 - before) * coverage / 255);
      }
    }
  }
  function line(a, b) {
    const distance = Math.hypot(b.x - a.x, b.y - a.y);
    const steps = Math.max(1, Math.ceil(distance / Math.max(.5, brushRadius() / 3)));
    for (let i = 1; i <= steps; i++) {
      dab({x: a.x + (b.x - a.x) * i / steps, y: a.y + (b.y - a.y) * i / steps});
    }
  }
  function removeColor(p) {
    const x = clamp(Math.floor(p.x), 0, width - 1);
    const y = clamp(Math.floor(p.y), 0, height - 1);
    const start = y * width + x;
    const data = original.data;
    if (!original.data[start * 4 + 3] || !mask[start]) {
      setStatus("This area is already transparent. Click a visible color.");
      return;
    }
    const r = data[start * 4], g = data[start * 4 + 1], b = data[start * 4 + 2];
    const limit = Number(tolerance.value) / 100 * 255;
    const matches = (i) => mask[i] > 0 && data[i * 4 + 3] > 0 &&
      Math.max(
        Math.abs(data[i * 4] - r),
        Math.abs(data[i * 4 + 1] - g),
        Math.abs(data[i * 4 + 2] - b)
      ) <= limit;
    const before = mask.slice();
    if (contiguous.checked) {
      const queue = new Int32Array(count);
      let head = 0, tail = 0;
      queue[tail++] = start;
      mask[start] = 0;
      while (head < tail) {
        const i = queue[head++];
        const col = i % width;
        if (col > 0 && matches(i - 1)) { mask[i - 1] = 0; queue[tail++] = i - 1; }
        if (col < width - 1 && matches(i + 1)) { mask[i + 1] = 0; queue[tail++] = i + 1; }
        if (i >= width && matches(i - width)) { mask[i - width] = 0; queue[tail++] = i - width; }
        if (i + width < count && matches(i + width)) { mask[i + width] = 0; queue[tail++] = i + width; }
      }
    } else {
      for (let i = 0; i < count; i++) if (matches(i)) mask[i] = 0;
    }
    record(before);
    setStatus("Color removed. Use Restore to bring back any part of the image.");
    refresh();
  }

  view.addEventListener("pointerdown", (e) => {
    if (busy || applying || showOriginal || e.button !== 0 || stroke) return;
    e.preventDefault();
    const p = position(e);
    hover = p;
    if (tool === "color") { removeColor(p); return; }
    view.setPointerCapture(e.pointerId);
    stroke = {
      id: e.pointerId, before: mask.slice(),
      coverage: new Uint8Array(count), last: p
    };
    dab(p);
    refresh();
  });
  view.addEventListener("pointermove", (e) => {
    hover = position(e);
    if (stroke && stroke.id === e.pointerId) {
      line(stroke.last, hover);
      stroke.last = hover;
      dirtyImage = true;
    }
    schedule();
  });
  function endStroke(e) {
    if (!stroke || (e && e.pointerId !== stroke.id)) return;
    const before = stroke.before;
    stroke = null;
    record(before);
    refresh();
  }
  view.addEventListener("pointerup", endStroke);
  view.addEventListener("pointercancel", endStroke);
  view.addEventListener("lostpointercapture", endStroke);
  view.addEventListener("pointerleave", () => { hover = null; schedule(); });

  size.addEventListener("input", () => { sizeValue.textContent = size.value; schedule(); });
  tolerance.addEventListener("input", () => { toleranceValue.textContent = `${tolerance.value}%`; });
  compare.addEventListener("change", () => {
    endStroke();
    showOriginal = compare.checked;
    refresh();
  });

  function useSubject(index) {
    const before = mask.slice();
    mask = subjects[index].slice();
    record(before);
    refresh();
  }
  subjectSelect.addEventListener("change", () => {
    if (!busy && subjects[Number(subjectSelect.value)]) useSubject(Number(subjectSelect.value));
  });

  async function runAutomatic() {
    if (!active || busy || !automaticAvailable) return;
    endStroke();
    busy = true;
    controls();
    setStatus("Removing background…");
    try {
      const result = await api("/api/background", {image: originalCanvas.toDataURL("image/png")});
      if (!active) return;
      const loaded = [];
      for (const src of result.masks) {
        const loadedMask = await loadMask(src);
        loaded.push(readMask(loadedMask.image));
      }
      if (!active) return;
      if (!loaded.length) throw new Error("No subject was detected. Use the manual tools.");
      subjects = loaded;
      subjectSelect.replaceChildren(...subjects.map((_, i) =>
        el("option", {value: String(i)}, i === 0 ? "All subjects" : `Subject ${i}`)
      ));
      subjectSelect.value = "0";
      subjectField.hidden = subjects.length < 2;
      showOriginal = false;
      compare.checked = false;
      useSubject(0);
      setStatus("Background removed. Use Erase and Restore to adjust the result.");
    } catch (error) {
      if (active) setStatus(error.message, true);
    } finally {
      if (active) { busy = false; refresh(); }
    }
  }

  async function applyMask() {
    if (busy || applying) return;
    endStroke();
    let visible = false, full = true;
    for (let i = 0; i < count; i++) {
      if (mask[i] !== 255) full = false;
      if (original.data[i * 4 + 3] * mask[i] / 255 >= 128) visible = true;
    }
    if (!visible) {
      setStatus("The entire image is transparent. Restore part of it or cancel.", true);
      return;
    }
    applying = true;
    controls();
    try {
      await libraryChoice.ready;
      if (!active) return;
      if (same(initial, mask)) {
        const unchanged = doc.objects.find((item) => item.id === objectId);
        if (doc !== originalDocument || !unchanged || unchanged.locked || unchanged.asset !== target.asset) {
          throw new Error("The image changed. Close this window and try again.");
        }
        closeDialog();
        saveAppliedPhotoEdit(unchanged, libraryChoice, "background", false, hasPhotoEdits(unchanged));
        return;
      }
      let id = null, loaded = null;
      if (!full) {
        const c = maskCanvas(width, height);
        const g = c.getContext("2d");
        const data = g.createImageData(width, height);
        for (let i = 0; i < count; i++) {
          data.data[i * 4] = data.data[i * 4 + 1] = data.data[i * 4 + 2] = 255;
          data.data[i * 4 + 3] = mask[i];
        }
        g.putImageData(data, 0, 0);
        loaded = await loadMask(c.toDataURL("image/png"));
        id = uid();
      }
      if (!active) return;
      const o = doc.objects.find((item) => item.id === objectId);
      if (doc !== originalDocument || !o || o.locked || o.asset !== target.asset) {
        throw new Error("The image changed. Close this window and try again.");
      }
      if (id) {
        maskPool.set(id, loaded);
        o.mask = id;
      } else {
        delete o.mask;
      }
      const previouslyEdited = hasPhotoEdits(o);
      o.removeWhite = false;
      closeDialog();
      commit();
      saveAppliedPhotoEdit(o, libraryChoice, "background", true, previouslyEdited);
    } catch (error) {
      if (active) {
        applying = false;
        controls();
        setStatus(error.message, true);
      }
    }
  }

  function keydown(e) {
    if (!active) return;
    const mod = e.ctrlKey || e.metaKey;
    const key = e.key.toLowerCase();
    if (mod && (key === "z" || key === "y")) {
      e.preventDefault();
      historyStep(key === "y" || e.shiftKey);
    }
  }

  openDialog("Remove background", root);
  dialog.classList.add("background-dialog");
  const observer = new ResizeObserver(fit);
  observer.observe(stage);
  document.addEventListener("keydown", keydown);
  dialogCleanup = () => {
    active = false;
    observer.disconnect();
    document.removeEventListener("keydown", keydown);
    if (frame) cancelAnimationFrame(frame);
  };
  setTool("erase");
  fit();

  busy = true;
  controls();
  try {
    const capabilities = await api("/api/background");
    if (!active) return;
    automaticAvailable = capabilities.automatic;
    busy = false;
    controls();
    if (!automaticAvailable) {
      auto.hidden = true;
      setStatus(capabilities.message || "Use the manual tools to remove the background.");
      setTool("color");
      setStatus(capabilities.message || "Use the manual tools to remove the background.");
    } else if (!target.mask) {
      await runAutomatic();
    }
  } catch (error) {
    if (active) {
      busy = false;
      controls();
      setStatus(error.message, true);
    }
  }
}

$("remove-background").addEventListener("click", () => attempt(openBackgroundEditor));
