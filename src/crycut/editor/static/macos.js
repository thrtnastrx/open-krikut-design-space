"use strict";

/* ---------- Built-in macOS tools ---------- */

const nativeBridge = window.webkit && window.webkit.messageHandlers
  ? window.webkit.messageHandlers.crycut : null;
let nativeSequence = 0;
const nativePending = new Map();
const defaultFonts = ["Arial", "Georgia", "Courier New", "Verdana", "Trebuchet MS"];
let installedFonts = null;

function ensureFontOption(name) {
  if (!name) return;
  const select = $("p-font");
  if (![...select.options].some((option) => option.value === name)) {
    const missing = installedFonts && !installedFonts.includes(name) && !defaultFonts.includes(name);
    const option = el("option", {value: name}, missing ? `${name} (not installed)` : name);
    option.style.fontFamily = JSON.stringify(name);
    select.append(option);
  }
}

async function loadFonts() {
  try {
    const result = await api("/api/fonts");
    installedFonts = result.fonts.filter((name) =>
      typeof name === "string" && name.trim() && name.length <= 200 &&
      !/[\x00-\x1f"\\;{}<>]/.test(name)
    );
    const names = [...new Set([...defaultFonts, ...installedFonts])]
      .sort((a, b) => a.localeCompare(b));
    const select = $("p-font");
    select.replaceChildren(...names.map((name) => {
      const option = el("option", {value: name}, name);
      option.style.fontFamily = `"${name}"`;
      return option;
    }));
    const o = current();
    if (o && o.type === "text") {
      ensureFontOption(o.font);
      select.value = o.font;
    }
  } catch (error) {
    // The built-in font choices remain available.
  }
}

async function addImportedAsset(asset, name) {
  showPhotoLibraryWarning(asset);
  if (!canAdd()) return;
  const id = uid();
  await loadImage(id, asset);
  assetPool.set(id, asset);
  const scale = 40 / Math.max(asset.width, asset.height);
  const o = makeObject("image", {
    name: name.slice(0, 120) || "Image",
    asset: id,
    w: clamp(asset.width * scale, .5, 500),
    h: clamp(asset.height * scale, .5, 500)
  });
  addObject(o);
  for (const warning of asset.warnings || []) toast(warning, true);
  if (asset.opaque && !asset.qr) {
    toast("This image has an opaque background. Use “Remove background” to cut around its contents.");
  }
}

function choosePDFPages(name, count) {
  return new Promise((resolve) => {
    let finished = false;
    const finish = (pages) => {
      if (finished) return;
      finished = true;
      resolve(pages);
    };
    const list = el("div", {class: "list pdf-pages"});
    const boxes = [];
    for (let i = 0; i < count; i++) {
      const box = el("input", {type: "checkbox", checked: i === 0});
      boxes.push(box);
      list.append(el("label", {class: "check"}, box, `Page ${i + 1}`));
    }
    const error = el("p", {class: "dialog-error"});
    const importButton = el("button", {
      id: "pdf-import", class: "primary",
      onclick: () => {
        const pages = boxes.flatMap((box, i) => box.checked ? [i] : []);
        if (!pages.length) { error.textContent = "Select at least one page."; return; }
        if (doc.objects.length + pages.length > 200) {
          error.textContent = "A project can contain up to 200 objects.";
          return;
        }
        finish(pages);
        closeDialog();
      }
    }, "Import");
    openDialog("Import PDF",
      el("p", {}, `${name} — ${count} page${count === 1 ? "" : "s"}`),
      list, error,
      el("div", {class: "dialog-actions"},
        el("button", {onclick: () => closeDialog()}, "Cancel"),
        importButton
      )
    );
    dialogCleanup = () => finish([]);
  });
}

function rasterizeAsset(o, includeEffects = false, includeMask = false) {
  const entry = images.get(o.asset);
  const asset = assetPool.get(o.asset);
  if (!entry || !asset) throw new Error("The image is not available.");
  let source = entry.image;
  if (includeMask) source = imageSource(o);
  else if (includeEffects && o.effect && images.has(o.effect.asset)) {
    source = images.get(o.effect.asset).image;
  }
  const longest = Math.max(asset.width, asset.height);
  const scale = asset.kind === "svg" ? 1500 / longest : Math.min(1, 3000 / longest);
  const c = document.createElement("canvas");
  c.width = Math.max(1, Math.round(asset.width * scale));
  c.height = Math.max(1, Math.round(asset.height * scale));
  c.getContext("2d").drawImage(source, 0, 0, c.width, c.height);
  return c.toDataURL("image/png");
}

function editableImage(id, documentRef) {
  const o = doc.objects.find((item) => item.id === id);
  if (doc !== documentRef || !o || o.type !== "image" || o.locked) {
    throw new Error("The image changed or is locked. Try again.");
  }
  return o;
}

function openEffects() {
  const target = current();
  if (!target || target.type !== "image" || target.locked) return;
  const documentRef = doc;
  const initial = target.effect || {};
  const original = rasterizeAsset(target);
  let active = true, sequence = 0, timer = null;
  let result = null, pending = false;

  const style = el("select", {id: "effect-style"},
    ...[
      ["none", "None"], ["mono", "Black and white"], ["noir", "Noir"],
      ["sepia", "Sepia"], ["comic", "Comic"], ["posterize", "Posterize"],
      ["sharpen", "Sharpen"], ["invert", "Invert colors"]
    ].map(([value, text]) => el("option", {value}, text))
  );
  style.value = initial.style || "none";
  const controls = {};
  const sliders = ["brightness", "contrast", "saturation"].map((key) => {
    const input = el("input", {
      id: `effect-${key}`, type: "range", min: -100, max: 100, step: 1,
      value: String(initial[key] || 0)
    });
    const output = el("span", {}, input.value);
    controls[key] = input;
    input.addEventListener("input", () => { output.textContent = input.value; });
    input.resetOutput = () => { output.textContent = input.value; };
    return el("label", {},
      el("span", {}, `${key[0].toUpperCase() + key.slice(1)}: `, output), input);
  });
  const preview = el("img", {id: "effect-preview", class: "mac-preview", alt: "Image effects preview"});
  const status = el("p", {id: "effect-status", class: "muted", role: "status"});
  const apply = el("button", {id: "effect-apply", class: "primary"}, "Apply");

  function values() {
    return {
      style: style.value,
      brightness: Number(controls.brightness.value),
      contrast: Number(controls.contrast.value),
      saturation: Number(controls.saturation.value)
    };
  }
  function neutral(v) {
    return v.style === "none" && !v.brightness && !v.contrast && !v.saturation;
  }
  async function render() {
    const currentSequence = ++sequence;
    const v = values();
    pending = true;
    apply.disabled = true;
    status.className = "muted";
    status.textContent = "Updating preview…";
    try {
      let asset = null;
      if (!neutral(v)) asset = await api("/api/effects", {image: original, effects: v});
      if (!active || currentSequence !== sequence) return;
      result = {asset, values: v};
      // Show the existing transparency mask in the preview.
      const c = document.createElement("canvas");
      const image = new Image();
      image.src = asset ? asset.src : original;
      await image.decode();
      if (!active || currentSequence !== sequence) return;
      c.width = image.naturalWidth;
      c.height = image.naturalHeight;
      const g = c.getContext("2d");
      g.drawImage(image, 0, 0);
      const o = doc.objects.find((item) => item.id === target.id);
      if (o && o.mask && maskPool.has(o.mask)) {
        g.globalCompositeOperation = "destination-in";
        g.drawImage(maskPool.get(o.mask).image, 0, 0, c.width, c.height);
      }
      preview.src = c.toDataURL("image/png");
      pending = false;
      apply.disabled = false;
      status.textContent = "";
    } catch (error) {
      if (active && currentSequence === sequence) {
        pending = false;
        status.className = "dialog-error";
        status.textContent = error.message;
      }
    }
  }
  function schedule() {
    ++sequence;
    pending = true;
    apply.disabled = true;
    clearTimeout(timer);
    timer = setTimeout(render, 200);
  }
  style.addEventListener("change", schedule);
  for (const input of Object.values(controls)) input.addEventListener("input", schedule);

  const reset = el("button", {
    id: "effect-reset",
    onclick: () => {
      style.value = "none";
      for (const input of Object.values(controls)) {
        input.value = "0";
        input.resetOutput();
      }
      schedule();
    }
  }, "Reset");

  apply.addEventListener("click", async () => {
    if (pending || !result) return;
    apply.disabled = true;
    try {
      let id = null;
      if (result.asset) {
        id = uid();
        await loadImage(id, result.asset);
      }
      if (!active) return;
      const o = editableImage(target.id, documentRef);
      if (id) {
        assetPool.set(id, result.asset);
        o.effect = {...result.values, asset: id};
      } else {
        delete o.effect;
      }
      closeDialog();
      commit();
    } catch (error) {
      if (active) {
        status.className = "dialog-error";
        status.textContent = error.message;
        apply.disabled = false;
      }
    }
  });

  openDialog("Image effects",
    el("div", {class: "mac-form"},
      el("label", {}, "Effect", style),
      el("div", {class: "effect-sliders"}, ...sliders),
      preview, status
    ),
    el("div", {class: "dialog-actions"},
      reset,
      el("button", {onclick: () => closeDialog()}, "Cancel"),
      apply
    )
  );
  dialogCleanup = () => { active = false; clearTimeout(timer); };
  render();
}

async function openRecognition() {
  const target = current();
  if (!target || target.type !== "image") return;
  let active = true;
  const status = el("p", {id: "ocr-status", class: "muted", role: "status"}, "Recognizing text…");
  const text = el("textarea", {id: "ocr-text", rows: 8, maxlength: 500, "aria-label": "Recognized text", hidden: true});
  const add = el("button", {id: "ocr-add", class: "primary", disabled: true}, "Add as text");
  const copy = el("button", {id: "ocr-copy", disabled: true}, "Copy");
  openDialog("Recognize text", status, text,
    el("div", {class: "dialog-actions"},
      el("button", {onclick: () => closeDialog()}, "Close"), copy, add
    )
  );
  dialogCleanup = () => { active = false; };

  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text.value);
      status.textContent = "Text copied.";
    } catch {
      text.focus();
      text.select();
      status.textContent = document.execCommand("copy") ? "Text copied." : "Select and copy the text.";
    }
  });
  add.addEventListener("click", () => {
    const value = text.value.trim();
    if (!value) { status.textContent = "Enter some text to add."; return; }
    if (value.length > 500) { status.textContent = "Text must be 500 characters or less."; return; }
    if (!canAdd()) return;
    const o = makeObject("text", {
      text: value, font: "Arial", align: "center", fill: "#20343b"
    });
    const t = textLayout(o);
    o.w = 40;
    o.h = o.w * t.height / t.width;
    if (o.h > 60) { o.w *= 60 / o.h; o.h = 60; }
    o.w = clamp(o.w, .5, 500);
    o.h = clamp(o.h, .5, 500);
    closeDialog();
    addObject(o);
  });
  try {
    const result = await api("/api/ocr", {image: rasterizeAsset(target, true, true)});
    if (!active) return;
    const recognized = result.lines.join("\n");
    text.hidden = false;
    text.value = recognized.slice(0, 500);
    if (!recognized) {
      status.textContent = "No text was found in this image.";
    } else {
      status.textContent = recognized.length > 500
        ? "Only the first 500 characters are shown."
        : "Edit the recognized text before adding it.";
    }
    add.disabled = copy.disabled = !recognized;
    text.addEventListener("input", () => {
      add.disabled = copy.disabled = !text.value.trim();
    });
  } catch (error) {
    if (active) {
      status.className = "dialog-error";
      status.textContent = error.message;
    }
  }
}

function openQR() {
  let active = true;
  const text = el("textarea", {
    id: "qr-text", rows: 4, placeholder: "Text or link", "aria-label": "QR code text or link"
  });
  const correction = el("select", {id: "qr-correction"},
    el("option", {value: "L"}, "Low"),
    el("option", {value: "M"}, "Medium"),
    el("option", {value: "Q"}, "High"),
    el("option", {value: "H"}, "Highest")
  );
  correction.value = "M";
  const status = el("p", {id: "qr-status", class: "dialog-error", role: "status"});
  const add = el("button", {id: "qr-add", class: "primary"}, "Add QR code");
  add.addEventListener("click", async () => {
    add.disabled = true;
    status.textContent = "";
    try {
      const asset = await api("/api/qr", {text: text.value, correction: correction.value});
      if (!active) return;
      asset.qr = true;
      closeDialog();
      await addImportedAsset(asset, "QR code");
    } catch (error) {
      if (active) {
        status.textContent = error.message;
        add.disabled = false;
      }
    }
  });
  openDialog("QR code",
    el("div", {class: "mac-form"},
      el("label", {}, "Text or link", text),
      el("label", {}, "Error correction", correction),
      status
    ),
    el("div", {class: "dialog-actions"},
      el("button", {onclick: () => closeDialog()}, "Cancel"), add
    )
  );
  dialogCleanup = () => { active = false; };
  text.focus();
}

/* Native requests return imported files as base64 data. */
window.crycutNativeReply = (reply) => {
  const pending = nativePending.get(reply.id);
  if (!pending) return;
  nativePending.delete(reply.id);
  if (reply.error) pending.reject(new Error(reply.error));
  else pending.resolve(reply);
};

function nativeRequest(action, payload = {}) {
  return new Promise((resolve, reject) => {
    const id = ++nativeSequence;
    nativePending.set(id, {resolve, reject});
    try {
      if (nativeBridge) {
        nativeBridge.postMessage({id, action, ...payload});
      } else {
        api("/api/native", {action, ...payload})
          .then((reply) => window.crycutNativeReply({...reply, id}))
          .catch((error) => window.crycutNativeReply({id, error: error.message}));
      }
    } catch (error) {
      nativePending.delete(id);
      reject(error);
    }
  });
}

let nativeBusy = false;
async function importFromNative(action, payload = {}) {
  if (nativeBusy) {
    toast("Finish or cancel the open macOS window first.", true);
    return;
  }
  if (!canAdd()) return;
  nativeBusy = true;
  const documentRef = doc;
  try {
    const reply = await nativeRequest(action, payload);
    if (reply.cancelled || !reply.files || !reply.files.length) return;
    if (doc !== documentRef) {
      throw new Error("The project changed while the macOS window was open. Import the image again.");
    }
    await importNativeFiles(reply.files);
  } finally {
    nativeBusy = false;
  }
}

function openPlayground() {
  const o = current();
  const content = el("div", {class: "mac-form"});
  const prompt = el("textarea", {
    id: "playground-prompt", rows: 3, maxlength: 500,
    placeholder: "Describe the image", "aria-label": "Image description"
  });
  content.append(el("label", {}, "Description", prompt));
  const useImage = el("input", {id: "playground-use-image", type: "checkbox"});
  if (o && o.type === "image") {
    content.append(el("label", {class: "check"}, useImage, `Use “${o.name}” as a starting image`));
  }
  const start = el("button", {id: "playground-start", class: "primary"}, "Open Image Playground");
  start.addEventListener("click", () => {
    let payload;
    try {
      payload = {prompt: prompt.value.trim()};
      if (useImage.checked) payload.image = rasterizeAsset(o, true, true);
    } catch (error) {
      toast(error.message, true);
      return;
    }
    closeDialog();
    attempt(() => importFromNative("playground", payload));
  });
  openDialog("Image Playground", content,
    el("div", {class: "dialog-actions"},
      el("button", {onclick: () => closeDialog()}, "Cancel"), start
    )
  );
}

$("image-effects").addEventListener("click", () => attempt(openEffects));
$("recognize-text").addEventListener("click", () => attempt(openRecognition));
$("add-qr").addEventListener("click", openQR);
$("image-playground").addEventListener("click", openPlayground);
$("import-photos").addEventListener("click", () => attempt(() => importFromNative("photos")));
$("import-device").addEventListener("click", () => attempt(() => importFromNative("continuity")));

loadFonts();
api("/api/capabilities").then((capabilities) => {
  if (!capabilities.macos) return;
  $("mac-import-tools").hidden = false;
  $("mac-image-tools").hidden = false;
  $("import").textContent = "Import images, SVG or PDF";
  $("import-file").accept =
    ".png,.jpg,.jpeg,.svg,.heic,.heif,.webp,.tif,.tiff,.pdf,image/png,image/jpeg,image/svg+xml,image/heic,image/heif,image/webp,image/tiff,application/pdf";
}).catch(() => {});

function windowUndo() { undo(); }
function windowRedo() { redo(); }

async function importNativeFiles(files) {
  if (dialog.open) {
    throw new Error("Close the open dialog and import the image again.");
  }
  const converted = files.map((file) => {
    const binary = atob(file.data);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return new File([bytes], file.name, {type: file.type || "application/octet-stream"});
  });
  await importFiles(converted);
}
