"use strict";

/* ---------- Three-face box corner sticker ---------- */

const boxCornerAxes = {
  upperLeft: [-Math.sqrt(3) / 2, -.5],
  upperRight: [Math.sqrt(3) / 2, -.5],
  down: [0, 1]
};

// Each face is a right-angled piece. Its two edges follow the projected box
// edges in clockwise order, preserving the image's orientation.
const boxCornerFaces = [
  {id: "top", name: "Top", a: boxCornerAxes.upperLeft, b: boxCornerAxes.upperRight,
    direction: -90, foldedDirection: -90},
  {id: "right", name: "Right", a: boxCornerAxes.upperRight, b: boxCornerAxes.down,
    direction: 30, foldedDirection: 0},
  {id: "left", name: "Left", a: boxCornerAxes.down, b: boxCornerAxes.upperLeft,
    direction: 150, foldedDirection: -180}
];

let boxCornerSample = null;
function boxCornerSampleImage() {
  if (boxCornerSample) return boxCornerSample;
  const c = makeCanvas(1000, 1000), g = c.getContext("2d");
  g.fillStyle = "#f6c85f";
  g.fillRect(0, 0, 1000, 1000);
  for (let i = 0; i < 16; i++) {
    const a = i * Math.PI / 8, b = a + Math.PI / 16;
    g.fillStyle = i % 2 ? "#f3b94f" : "#ffda7a";
    g.beginPath(); g.moveTo(500, 500);
    g.lineTo(500 + 1000 * Math.cos(a), 500 + 1000 * Math.sin(a));
    g.lineTo(500 + 1000 * Math.cos(b), 500 + 1000 * Math.sin(b));
    g.closePath(); g.fill();
  }
  const rings = [[390, "#e76f51"], [335, "#fff4d6"], [280, "#168c85"], [220, "#fff4d6"]];
  for (const [r, fill] of rings) {
    g.fillStyle = fill; g.beginPath(); g.arc(500, 500, r, 0, Math.PI * 2); g.fill();
  }
  g.fillStyle = "#263f59";
  g.beginPath();
  for (let i = 0; i < 10; i++) {
    const a = -Math.PI / 2 + i * Math.PI / 5, r = i % 2 ? 85 : 185;
    g.lineTo(500 + r * Math.cos(a), 500 + r * Math.sin(a));
  }
  g.closePath(); g.fill();
  g.fillStyle = "#ffda7a";
  g.beginPath(); g.arc(500, 500, 42, 0, Math.PI * 2); g.fill();
  boxCornerSample = c;
  return c;
}

function boxCornerOutline(shape) {
  const {upperLeft: l, upperRight: r, down: d} = boxCornerAxes;
  const add = (a, b) => [a[0] + b[0], a[1] + b[1]];
  return shape === "square"
    ? [l, add(l, r), r, add(r, d), d, add(d, l)]
    : [l, r, d];
}

function boxCornerInside(points, p) {
  let sign = 0;
  for (let i = 0; i < points.length; i++) {
    const a = points[i], b = points[(i + 1) % points.length];
    const cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]);
    if (Math.abs(cross) < 1e-9) continue;
    if (!sign) sign = Math.sign(cross);
    else if (Math.sign(cross) !== sign) return false;
  }
  return true;
}

function boxCornerImagePlacement(source, options) {
  const sw = source.naturalWidth || source.width, sh = source.naturalHeight || source.height;
  const outline = boxCornerOutline(options.shape);
  let scale;
  if (options.fit === "contain") {
    let low = 0, high = 4 / Math.max(sw, sh);
    for (let i = 0; i < 40; i++) {
      const mid = (low + high) / 2;
      const w = sw * mid / 2, h = sh * mid / 2;
      if ([[-w, -h], [w, -h], [w, h], [-w, h]].every((p) => boxCornerInside(outline, p))) low = mid;
      else high = mid;
    }
    scale = low;
  } else {
    const maxX = Math.max(...outline.map((p) => Math.abs(p[0])));
    const maxY = Math.max(...outline.map((p) => Math.abs(p[1])));
    scale = Math.max(2 * maxX / sw, 2 * maxY / sh);
  }
  scale *= options.zoom || 1;
  return {
    x: -sw * scale / 2 + (options.offsetX || 0),
    y: -sh * scale / 2 + (options.offsetY || 0),
    w: sw * scale, h: sh * scale
  };
}

function boxCornerPath(g, shape, size) {
  g.beginPath();
  g.moveTo(0, 0);
  g.lineTo(size, 0);
  if (shape === "square") g.lineTo(size, size);
  g.lineTo(0, size);
  g.closePath();
}

function renderBoxCornerFaces(source, options, resolution = 800) {
  const placement = boxCornerImagePlacement(source, options);
  return boxCornerFaces.map((face) => {
    const c = makeCanvas(resolution, resolution), g = c.getContext("2d");
    g.save();
    boxCornerPath(g, options.shape, resolution);
    g.clip();
    g.fillStyle = options.background || "#ffffff";
    g.fillRect(0, 0, resolution, resolution);
    const [ax, ay] = face.a, [bx, by] = face.b;
    const det = ax * by - bx * ay;
    // Map the viewed image back onto the physical, undistorted face.
    g.transform(
      resolution * by / det, -resolution * ay / det,
      -resolution * bx / det, resolution * ax / det,
      0, 0
    );
    g.imageSmoothingEnabled = true;
    g.imageSmoothingQuality = "high";
    g.drawImage(source, placement.x, placement.y, placement.w, placement.h);
    g.restore();
    return c;
  });
}

function boxCornerLayout(options, size) {
  return boxCornerFaces.map((face) => {
    const direction = options.layout === "net" ? face.foldedDirection : face.direction;
    const rotation = normalizeAngle(direction - 45);
    const center = rotatePoint(size / 2, size / 2, rotation);
    return {face, rotation, x: center.x, y: center.y};
  });
}

function boxCornerMaxSize(options) {
  const edge = doc.margin + doc.border;
  let left = 0, right = 0, top = 0, bottom = 0;
  for (const item of boxCornerLayout(options, 1)) {
    for (const [u, v] of [[-.5, -.5], [.5, -.5], [.5, .5], [-.5, .5]]) {
      const p = rotatePoint(u, v, item.rotation);
      left = Math.min(left, item.x + p.x); right = Math.max(right, item.x + p.x);
      top = Math.min(top, item.y + p.y); bottom = Math.max(bottom, item.y + p.y);
    }
  }
  return Math.floor(Math.min(
    (W - 2 * edge) / (right - left),
    (H - 2 * edge) / (bottom - top)
  ) * 10) / 10;
}

function drawBoxCornerFlat(c, faces, options) {
  const g = c.getContext("2d");
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.clearRect(0, 0, c.width, c.height);
  const layout = boxCornerLayout(options, 1);
  const points = [];
  for (const item of layout) {
    for (const [u, v] of [[0, 0], [1, 0], [1, 1], [0, 1]]) {
      if (options.shape === "triangle" && u === 1 && v === 1) continue;
      points.push(rotatePoint(u, v, item.rotation));
    }
  }
  const xs = points.map((p) => p.x), ys = points.map((p) => p.y);
  const left = Math.min(...xs), right = Math.max(...xs);
  const top = Math.min(...ys), bottom = Math.max(...ys);
  const pad = 80;
  const scale = Math.min((c.width - 2 * pad) / (right - left), (c.height - 2 * pad) / (bottom - top));
  const cx = c.width / 2 - (left + right) / 2 * scale;
  const cy = c.height / 2 - (top + bottom) / 2 * scale;
  layout.forEach((item, i) => {
    g.save();
    g.translate(cx, cy);
    g.rotate(item.rotation * Math.PI / 180);
    g.drawImage(faces[i], 0, 0, scale, scale);
    g.restore();

    const direction = item.rotation + 45;
    g.fillStyle = "#263f46";
    g.font = "600 20px Arial, sans-serif";
    g.textAlign = "center";
    g.textBaseline = "middle";
    const unit = rotatePoint(1, 0, direction);
    const width = g.measureText(item.face.name).width;
    const support = Math.abs(unit.x) * width / 2 + Math.abs(unit.y) * 10;
    const distance = (options.shape === "square" ? 1.414 : .707) * scale + support + 8;
    g.fillText(item.face.name, cx + unit.x * distance, cy + unit.y * distance);
  });
  g.fillStyle = "#263238";
  g.beginPath(); g.arc(cx, cy, 3.5, 0, Math.PI * 2); g.fill();
}

function drawBoxCornerFolded(c, faces, options) {
  const g = c.getContext("2d");
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.clearRect(0, 0, c.width, c.height);
  const scale = Math.min(c.width, c.height) / 3.65;
  const cx = c.width / 2, cy = c.height / 2;
  const box = 1.7;
  const colors = {top: "#e3c9a3", right: "#c9a77d", left: "#d6b68d"};
  boxCornerFaces.forEach((face, i) => {
    g.save();
    g.setTransform(
      face.a[0] * scale, face.a[1] * scale,
      face.b[0] * scale, face.b[1] * scale,
      cx, cy
    );
    g.fillStyle = colors[face.id];
    g.fillRect(0, 0, box, box);
    g.strokeStyle = "#9c7c55";
    g.lineWidth = 1.5 / scale;
    g.strokeRect(0, 0, box, box);
    g.drawImage(faces[i], 0, 0, 1, 1);
    if (options.seams) {
      g.strokeStyle = "rgba(38,50,56,.55)";
      g.lineWidth = 1.5 / scale;
      g.setLineDash([6 / scale, 5 / scale]);
      g.beginPath(); g.moveTo(0, 0); g.lineTo(1, 0); g.stroke();
    }
    g.restore();
  });
  g.font = "600 20px Arial, sans-serif";
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.fillStyle = "#263f46";
  for (const face of boxCornerFaces) {
    const p = rotatePoint(1.55 * scale, 0, face.direction);
    g.fillText(face.name, cx + p.x, cy + p.y);
  }
}

function boxCornerObjectSource(o) {
  const id = o.type === "image" ? o.asset : o.fillStyle && o.fillStyle.type === "photo" ? o.fillStyle.asset : null;
  if (!id || !images.has(id)) return null;
  const asset = assetPool.get(id);
  const source = o.type === "image" ? imageSource(o) : images.get(id).image;
  if (!source) return null;
  const sw = source.naturalWidth || source.width || asset.width;
  const sh = source.naturalHeight || source.height || asset.height;
  const ratio = Math.min(1, 2400 / Math.max(sw, sh));
  const scale = asset.kind === "svg" ? 1600 / Math.max(sw, sh) : ratio;
  const crop = o.type === "image" && o.crop ? o.crop : {left: 0, top: 0, right: 0, bottom: 0};
  const cw = sw * (1 - crop.left - crop.right), ch = sh * (1 - crop.top - crop.bottom);
  const c = makeCanvas(cw * scale, ch * scale);
  if (crop.shape) {
    return {source: cropImageCanvas(source, crop, c.width, c.height), attribution: asset.attribution || null};
  }
  c.getContext("2d").drawImage(source, sw * crop.left, sh * crop.top, cw, ch, 0, 0, c.width, c.height);
  return {source: c, attribution: asset.attribution || null};
}

let boxCornerThumbnailCache = null;
function boxCornerThumbnail() {
  if (!boxCornerThumbnailCache) {
    const options = {shape: "triangle", layout: "symmetric", fit: "cover", zoom: 1, background: "#ffffff"};
    const c = makeCanvas(480, 400);
    drawBoxCornerFlat(c, renderBoxCornerFaces(boxCornerSampleImage(), options, 240), options);
    boxCornerThumbnailCache = c;
  }
  const copy = makeCanvas(480, 400);
  copy.getContext("2d").drawImage(boxCornerThumbnailCache, 0, 0);
  return copy;
}

function boxCornerDialog() {
  const reference = doc;
  const options = {
    shape: "triangle", layout: "symmetric", fit: "cover", zoom: 1,
    offsetX: 0, offsetY: 0, background: "#ffffff", seams: false
  };
  let source = boxCornerSampleImage(), attribution = null;
  let uploaded = null;
  let busy = false;
  let frame = 0;

  const existing = doc.objects.filter((o) => !o.hidden &&
    (o.type === "image" || (o.fillStyle && o.fillStyle.type === "photo")));
  const selectedImage = selectionObjects().find((o) => existing.includes(o));

  const upload = el("input", {
    type: "file", id: "box-corner-file",
    accept: ".png,.jpg,.jpeg,.svg,image/png,image/jpeg,image/svg+xml"
  });
  const choose = designSelect([
    ["sample", "Sample image"],
    ...existing.map((o, i) => [`sheet-${i}`, o.name || `Image ${i + 1}`])
  ], "sample", {id: "box-corner-source"});
  const shape = designSelect([["triangle", "Three triangles"], ["square", "Three squares"]],
    options.shape, {id: "box-corner-shape"});
  const layout = designSelect([
    ["symmetric", "Three pieces joined at center"],
    ["net", "Connected net for folding"]
  ], options.layout, {id: "box-corner-layout"});
  const fitMode = designSelect([["cover", "Fill sticker (crop edges)"], ["contain", "Fit entire image"]],
    options.fit, {id: "box-corner-fit"});
  const maxInitial = boxCornerMaxSize(options);
  const size = designInput("number", Math.min(30, maxInitial), {
    id: "box-corner-size", min: 5, max: maxInitial, step: 1
  });
  const zoomInput = designInput("range", 100, {id: "box-corner-zoom", min: 25, max: 300, step: 5});
  const offsetX = designInput("range", 0, {id: "box-corner-x", min: -100, max: 100, step: 1});
  const offsetY = designInput("range", 0, {id: "box-corner-y", min: -100, max: 100, step: 1});
  const background = designInput("color", "#ffffff", {id: "box-corner-background"});
  const seams = el("input", {type: "checkbox", id: "box-corner-seams"});
  const flat = makeCanvas(600, 520), folded = makeCanvas(600, 520);
  flat.id = "box-corner-flat"; folded.id = "box-corner-folded";
  flat.setAttribute("role", "img"); flat.setAttribute("aria-label", "Flat box corner pieces");
  folded.setAttribute("role", "img"); folded.setAttribute("aria-label", "Folded box corner preview");
  const error = el("p", {class: "dialog-error", role: "alert", id: "box-corner-error"});
  const hint = el("p", {class: "muted box-corner-hint"});

  function readOptions() {
    options.shape = shape.value;
    options.layout = layout.value;
    options.fit = fitMode.value;
    options.zoom = Number(zoomInput.value) / 100;
    options.offsetX = Number(offsetX.value) / 100;
    options.offsetY = Number(offsetY.value) / 100;
    options.background = background.value;
    options.seams = seams.checked;
  }

  function render() {
    frame = 0;
    readOptions();
    const faces = renderBoxCornerFaces(source, options, 700);
    drawBoxCornerFlat(flat, faces, options);
    drawBoxCornerFolded(folded, faces, options);
    const max = boxCornerMaxSize(options);
    size.max = String(max);
    hint.textContent = options.layout === "net"
      ? "Fold along the two joined edges and place the center on the box corner. The remaining edge is open."
      : "Place the inner corner of each piece at the box corner, matching the top, left, and right faces in the folded preview.";
  }
  function schedule() {
    if (!frame) frame = requestAnimationFrame(render);
  }

  for (const input of [shape, layout, fitMode, background, seams]) input.addEventListener("change", schedule);
  for (const input of [zoomInput, offsetX, offsetY]) input.addEventListener("input", schedule);
  for (const input of [shape, layout]) {
    input.addEventListener("change", () => {
      readOptions();
      const max = boxCornerMaxSize(options);
      if (Number(size.value) > max && max >= 5) size.value = String(max);
      error.textContent = "";
    });
  }

  choose.addEventListener("change", () => {
    error.textContent = "";
    if (choose.value === "sample") {
      source = boxCornerSampleImage(); attribution = null;
    } else if (choose.value === "upload" && uploaded) {
      ({source, attribution} = uploaded);
    } else if (choose.value.startsWith("sheet-")) {
      const o = existing[Number(choose.value.slice(6))];
      const result = o && boxCornerObjectSource(o);
      if (result) ({source, attribution} = result);
    }
    schedule();
  });

  let uploadSequence = 0;
  upload.addEventListener("change", async () => {
    const file = upload.files[0];
    if (!file) return;
    const sequence = ++uploadSequence;
    busy = true;
    insert.disabled = true;
    error.textContent = "";
    try {
      const asset = await readArtworkFile(file);
      const image = new Image();
      await new Promise((resolve, reject) => {
        image.onload = resolve;
        image.onerror = () => reject(new Error("The browser could not display this image."));
        image.src = asset.src;
      });
      if (sequence !== uploadSequence) return;
      uploaded = {source: image, attribution: asset.attribution || null};
      ({source, attribution} = uploaded);
      let option = [...choose.options].find((o) => o.value === "upload");
      if (!option) {
        option = el("option", {value: "upload"});
        choose.append(option);
      }
      option.textContent = file.name;
      choose.value = "upload";
      zoomInput.value = "100"; offsetX.value = "0"; offsetY.value = "0";
      render();
    } catch (e) {
      error.textContent = e.message || String(e);
    } finally {
      if (sequence === uploadSequence) {
        busy = false;
        insert.disabled = false;
      }
      upload.value = "";
    }
  });

  const chooseLibraryPhoto = photoLibraryPickerButton(async (asset, name) => {
    const image = new Image();
    await new Promise((resolve, reject) => {
      image.onload = resolve;
      image.onerror = () => reject(new Error("The browser could not display this image."));
      image.src = asset.src;
    });
    ++uploadSequence;
    busy = false;
    insert.disabled = false;
    uploaded = {source: image, attribution: asset.attribution || null};
    ({source, attribution} = uploaded);
    let option = [...choose.options].find((o) => o.value === "upload");
    if (!option) {
      option = el("option", {value: "upload"});
      choose.append(option);
    }
    option.textContent = name;
    choose.value = "upload";
    zoomInput.value = "100"; offsetX.value = "0"; offsetY.value = "0";
    error.textContent = "";
    render();
  }, {id: "box-corner-my-photos"});

  const insert = el("button", {type: "button", class: "primary", id: "box-corner-insert"}, "Add to sheet");
  insert.addEventListener("click", async () => {
    if (busy) return;
    busy = true;
    insert.disabled = true;
    error.textContent = "";
    try {
      readOptions();
      const max = boxCornerMaxSize(options);
      if (max < 5) throw new Error("The sheet margins leave too little space for this sticker.");
      const length = numericValue(size, "Edge length", 5, max);
      const snapshot = {...options};
      const resolution = Math.round(clamp(length * 24, 600, 1200));
      const faces = renderBoxCornerFaces(source, snapshot, resolution);
      const stored = [];
      for (const face of faces) {
        const asset = {
          src: face.toDataURL("image/png"), width: face.width, height: face.height,
          kind: "png", opaque: false, warnings: []
        };
        if (attribution) asset.attribution = structuredClone(attribution);
        stored.push(await storeAsset(asset));
      }
      if (!root.isConnected || !dialog.open) return;
      if (doc !== reference) throw new Error("The sheet changed. Open the template again.");
      const objects = boxCornerLayout(snapshot, length).map((item, i) => makeObject("image", {
        name: `Box corner — ${item.face.name}`, asset: stored[i],
        x: item.x, y: item.y, w: length, h: length, rotation: item.rotation
      }));
      insertTemplate(objects, objectBounds(objects).w);
      closeDialog();
    } catch (e) {
      error.textContent = e.message || String(e);
    } finally {
      busy = false;
      insert.disabled = false;
    }
  });

  const reset = el("button", {type: "button", id: "box-corner-reset"}, "Reset image position");
  reset.addEventListener("click", () => {
    zoomInput.value = "100"; offsetX.value = "0"; offsetY.value = "0";
    schedule();
  });

  const root = el("div", {class: "box-corner"},
    el("div", {class: "box-corner-controls"},
      designField("Choose an image", upload),
      el("div", {class: "box-corner-library"}, chooseLibraryPhoto),
      designField("Image", choose),
      designField("Shape", shape),
      designField("Flat layout", layout),
      designField("Box edge length (mm)", size),
      designField("Image placement", fitMode),
      designField("Zoom", zoomInput),
      designField("Horizontal position", offsetX),
      designField("Vertical position", offsetY),
      designField("Background", background)),
    el("div", {class: "box-corner-previews"},
      el("figure", {}, el("figcaption", {}, "Flat pieces for printing"), flat),
      el("figure", {}, el("figcaption", {}, "Folded corner preview"), folded)),
    el("div", {class: "box-corner-extra"},
      el("label", {class: "check"}, seams, "Show seams in folded preview"), reset),
    hint, error,
    el("div", {class: "dialog-actions"},
      el("button", {type: "button", onclick: () => attempt(templatesDialog)}, "Back"),
      insert)
  );

  if (selectedImage) {
    const result = boxCornerObjectSource(selectedImage);
    if (result) {
      ({source, attribution} = result);
      choose.value = `sheet-${existing.indexOf(selectedImage)}`;
    }
  }
  openDialog("Box corner sticker", root);
  dialog.classList.add("library-dialog");
  dialogCleanup = () => {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
  };
  render();
}
