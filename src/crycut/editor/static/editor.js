"use strict";

const $ = (id) => document.getElementById(id);
const W = 96, H = 170;
let token = document.querySelector('meta[name="crycut-token"]').content;
const canvas = $("canvas");
const ctx = canvas.getContext("2d");
const images = new Map();
const assetPool = new Map();
const maskPool = new Map();

function uid() {
  return crypto.randomUUID ? crypto.randomUUID() :
    Date.now().toString(36) + Math.random().toString(36).slice(2);
}
function blank() {
  return {
    format: "crycut-editor", version: 1, name: "Untitled",
    background: "#ffffff", border: 1.25, borderColor: "#ffffff",
    spacing: 3, margin: 3, objects: []
  };
}
let doc = blank();
let selected = null;
let multiSelection = [];
let undoStack = [], redoStack = [];
let baseline = "";
let savedState = "";
let savedName = null;
let revision = 0;
let cutPaths = [];
let cutRevision = -1;
let previewTimer = null;
let previewRunning = false;
let zoom = 1, fit = true;
let gesture = null;
let printer = {};
let job = null;
let jobTimer = null;
let draftTimer = null;

function state() { return JSON.stringify(doc); }
function current() { return doc.objects.find((o) => o.id === selected) || null; }
function dirty() { return state() !== savedState; }
function clamp(v, lo, hi) { return Math.min(hi, Math.max(lo, v)); }
function round(v, n = 2) { return Number(v.toFixed(n)); }
function normalizeAngle(a) {
  a = ((a + 180) % 360 + 360) % 360 - 180;
  return round(a === -180 ? 180 : a);
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && !key.startsWith("aria")) node[key] = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) {
    if (child !== null && child !== undefined) node.append(child);
  }
  return node;
}

function toast(message, error = false) {
  const node = el("div", {class: "toast" + (error ? " error" : ""), role: error ? "alert" : "status"}, message);
  const host = $("dialog").open ? $("dialog") : $("toasts");
  host.append(node);
  setTimeout(() => node.remove(), error ? 6500 : 3000);
}

async function api(path, body, binary = false) {
  const options = {headers: {"X-Crycut-Token": token}};
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Cannot reach the local editor. Check that Open Krikut Design Space is still running.");
  }
  if (response.status === 403) {
    // The local server may have restarted with a new session token.
    const page = await fetch("/", {cache: "no-store"});
    if (page.ok) {
      const parsed = new DOMParser().parseFromString(await page.text(), "text/html");
      const fresh = parsed.querySelector('meta[name="crycut-token"]')?.content;
      if (fresh && fresh !== token) {
        token = fresh;
        return api(path, body, binary);
      }
    }
  }
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try { message = (await response.json()).error || message; } catch { /* Keep status message. */ }
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return binary ? response.blob() : response.json();
}

async function attempt(action) {
  try { return await action(); }
  catch (error) { toast(error.message || String(error), true); return undefined; }
}

/* ---------- Rendering ---------- */

function font(o, size = 100) {
  const fallback = o.font === "Georgia" ? "serif" : o.font === "Courier New" ? "monospace" : "sans-serif";
  return `${o.italic ? "italic " : ""}${o.bold ? "bold " : ""}${size}px "${o.font}", ${fallback}`;
}
const measureCanvas = document.createElement("canvas");
const measureCtx = measureCanvas.getContext("2d");

function textLayout(o) {
  if (typeof specialText === "function" && specialText(o)) {
    const c = renderSpecialText(o);
    return {lines: [], positions: [], left: 0, top: 0, width: c.width, height: c.height};
  }
  measureCtx.font = font(o);
  const lines = o.text.split("\n");
  const lineHeight = 120;
  let left = Infinity, right = -Infinity, top = Infinity, bottom = -Infinity;
  const metrics = lines.map((line) => measureCtx.measureText(line || " "));
  const width = Math.max(1, ...metrics.map((m) => m.width));
  const positions = metrics.map((m) => {
    if (o.align === "left") return 0;
    if (o.align === "right") return width - m.width;
    return (width - m.width) / 2;
  });
  metrics.forEach((m, i) => {
    left = Math.min(left, positions[i] - (m.actualBoundingBoxLeft || 0));
    right = Math.max(right, positions[i] + (m.actualBoundingBoxRight ?? m.width));
    top = Math.min(top, i * lineHeight - (m.actualBoundingBoxAscent ?? 80));
    bottom = Math.max(bottom, i * lineHeight + (m.actualBoundingBoxDescent ?? 20));
  });
  return {
    lines, positions, left, top,
    width: Math.max(1, right - left), height: Math.max(1, bottom - top)
  };
}

function shapePath(c, o) {
  const inset = Math.min(o.strokeWidth / 2, o.w / 4, o.h / 4);
  const w = o.w - 2 * inset, h = o.h - 2 * inset;
  const x = -w / 2, y = -h / 2;
  c.beginPath();
  if (o.type === "rect") {
    const r = Math.min(o.radius, w / 2, h / 2);
    if (r > 0) c.roundRect(x, y, w, h, r);
    else c.rect(x, y, w, h);
  } else if (o.type === "ellipse") {
    c.ellipse(0, 0, w / 2, h / 2, 0, 0, Math.PI * 2);
  } else if (o.type === "heart") {
    c.moveTo(0, h * .5);
    c.bezierCurveTo(-w * .12, h * .35, -w * .5, h * .08, -w * .5, -h * .18);
    c.bezierCurveTo(-w * .5, -h * .55, -w * .12, -h * .62, 0, -h * .28);
    c.bezierCurveTo(w * .12, -h * .62, w * .5, -h * .55, w * .5, -h * .18);
    c.bezierCurveTo(w * .5, h * .08, w * .12, h * .35, 0, h * .5);
    c.closePath();
  } else {
    let points;
    if (o.type === "triangle") points = [[0, -1], [1, 1], [-1, 1]];
    else {
      const count = o.type === "star" ? 10 : 6;
      points = Array.from({length: count}, (_, i) => {
        const angle = -Math.PI / 2 + i * 2 * Math.PI / count;
        const radius = o.type === "star" && i % 2 ? .45 : 1;
        return [Math.cos(angle) * radius, Math.sin(angle) * radius];
      });
      const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
      const minX = Math.min(...xs), maxX = Math.max(...xs);
      const minY = Math.min(...ys), maxY = Math.max(...ys);
      points = points.map(([px, py]) => [
        (px - minX) / (maxX - minX) * 2 - 1,
        (py - minY) / (maxY - minY) * 2 - 1
      ]);
    }
    points.forEach(([px, py], i) => {
      if (i === 0) c.moveTo(px * w / 2, py * h / 2);
      else c.lineTo(px * w / 2, py * h / 2);
    });
    c.closePath();
  }
}

function imageSource(o) {
  const entry = images.get(o.asset);
  if (!entry) return null;
  const base = baseImageSource(o, entry);
  if (!o.mask) return base;
  const mask = maskPool.get(o.mask);
  if (!mask) return base;
  const key = `${o.asset}:${o.removeWhite}:${o.effect ? o.effect.asset : ""}`;
  if (!mask.rendered.has(key)) {
    const asset = assetPool.get(o.asset);
    const c = document.createElement("canvas");
    const scale = asset.kind === "svg"
      ? 1500 / Math.max(asset.width, asset.height)
      : Math.min(1, 3000 / Math.max(asset.width, asset.height));
    c.width = Math.max(1, Math.round(asset.width * scale));
    c.height = Math.max(1, Math.round(asset.height * scale));
    const g = c.getContext("2d");
    g.drawImage(base, 0, 0, c.width, c.height);
    g.globalCompositeOperation = "destination-in";
    g.drawImage(mask.image, 0, 0, c.width, c.height);
    mask.rendered.set(key, c);
  }
  return mask.rendered.get(key);
}

function layoutKey(o) {
  return `${o.asset}:${o.removeWhite}:${o.effect ? o.effect.asset : ""}`;
}

function baseImageSource(o, entry) {
  if (o.effect && images.has(o.effect.asset)) {
    const effected = images.get(o.effect.asset);
    if (!o.removeWhite) return effected.image;
    if (!effected.cleared || effected.clearedFor !== o.asset) {
      const original = baseImageSource({...o, effect: undefined}, entry);
      const c = document.createElement("canvas");
      c.width = original.width;
      c.height = original.height;
      const g = c.getContext("2d");
      g.drawImage(effected.image, 0, 0, c.width, c.height);
      const result = g.getImageData(0, 0, c.width, c.height);
      const cleared = original.getContext("2d").getImageData(0, 0, c.width, c.height);
      for (let i = 3; i < result.data.length; i += 4) {
        result.data[i] = cleared.data[i];
      }
      g.putImageData(result, 0, 0);
      effected.cleared = c;
      effected.clearedFor = o.asset;
    }
    return effected.cleared;
  }
  if (!o.removeWhite) return entry.image;
  if (!entry.cleared) {
    const c = document.createElement("canvas");
    const asset = assetPool.get(o.asset);
    const scale = Math.min(1, 3000 / Math.max(asset.width, asset.height));
    const upscale = asset.kind === "svg" ? 1500 / Math.max(asset.width, asset.height) : scale;
    c.width = Math.max(1, Math.round(asset.width * upscale));
    c.height = Math.max(1, Math.round(asset.height * upscale));
    const g = c.getContext("2d");
    g.drawImage(entry.image, 0, 0, c.width, c.height);
    const data = g.getImageData(0, 0, c.width, c.height);
    for (let i = 0; i < data.data.length; i += 4) {
      const low = Math.min(data.data[i], data.data[i + 1], data.data[i + 2]);
      if (low >= 245) data.data[i + 3] = 0;
      else if (low > 225) data.data[i + 3] = Math.round(data.data[i + 3] * (245 - low) / 20);
    }
    g.putImageData(data, 0, 0);
    entry.cleared = c;
  }
  return entry.cleared;
}

function drawObject(c, o) {
  if (o.hidden) return;
  c.save();
  c.translate(o.x, o.y);
  c.rotate(o.rotation * Math.PI / 180);
  c.globalAlpha = o.opacity;
  if (o.flipX || o.flipY) c.scale(o.flipX ? -1 : 1, o.flipY ? -1 : 1);
  if (advancedArtwork(o)) {
    const transform = c.getTransform();
    const scale = Math.hypot(transform.a, transform.b) || 6;
    c.drawImage(renderAdvanced(o, scale), -o.w / 2, -o.h / 2, o.w, o.h);
  } else drawBaseArtwork(c, o);
  c.restore();
}

function rotatePoint(x, y, degrees) {
  const a = degrees * Math.PI / 180;
  return {x: x * Math.cos(a) - y * Math.sin(a), y: x * Math.sin(a) + y * Math.cos(a)};
}
function world(o, x, y) {
  const p = rotatePoint(x, y, o.rotation);
  return {x: o.x + p.x, y: o.y + p.y};
}
function local(o, p) { return rotatePoint(p.x - o.x, p.y - o.y, -o.rotation); }
function extent(o) {
  const a = o.rotation * Math.PI / 180;
  return {
    w: Math.abs(o.w * Math.cos(a)) + Math.abs(o.h * Math.sin(a)),
    h: Math.abs(o.w * Math.sin(a)) + Math.abs(o.h * Math.cos(a))
  };
}

const visibleBoundsCache = new Map();

/* Visible artwork bounds inside the object box, as fractions of width and height. */
function visibleBounds(o) {
  if (o.type !== "image") return null;
  const key = [
    o.id, o.asset, o.mask || "", o.removeWhite ? 1 : 0,
    o.effect ? o.effect.asset : "", JSON.stringify(o.crop || null),
    JSON.stringify(o.warp || null), o.flipX ? 1 : 0, o.flipY ? 1 : 0, revision
  ].join(":");
  if (visibleBoundsCache.has(key)) return visibleBoundsCache.get(key);
  if (!images.get(o.asset)) return null;
  let source = null;
  if (o.warp) {
    const asset = assetPool.get(o.asset);
    const longest = Math.max(asset?.width || o.w, asset?.height || o.h, 1);
    source = renderAdvanced(o, 800 / longest);
  } else {
    source = imageSource(o);
  }
  if (!source) return null;
  const width = source.naturalWidth || source.width;
  const height = source.naturalHeight || source.height;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const g = canvas.getContext("2d", {willReadFrequently: true});
  g.drawImage(source, 0, 0, width, height);
  const crop = o.crop || {left: 0, top: 0, right: 0, bottom: 0};
  const x0 = Math.max(0, Math.floor(width * crop.left));
  const y0 = Math.max(0, Math.floor(height * crop.top));
  const x1 = Math.min(width, Math.ceil(width * (1 - crop.right)));
  const y1 = Math.min(height, Math.ceil(height * (1 - crop.bottom)));
  const data = g.getImageData(0, 0, width, height).data;
  let left = x1, top = y1, right = -1, bottom = -1;
  for (let y = y0; y < y1; y++) {
    for (let x = x0; x < x1; x++) {
      if (data[(y * width + x) * 4 + 3] > 0) {
        if (x < left) left = x;
        if (x > right) right = x;
        if (y < top) top = y;
        if (y > bottom) bottom = y;
      }
    }
  }
  const cropW = Math.max(1, x1 - x0), cropH = Math.max(1, y1 - y0);
  let bounds = right < 0 || (left <= x0 && top <= y0 && right >= x1 - 1 && bottom >= y1 - 1)
    ? null
    : {
        left: (left - x0) / cropW, top: (top - y0) / cropH,
        right: (right + 1 - x0) / cropW, bottom: (bottom + 1 - y0) / cropH
      };
  if (bounds && (o.flipX || o.flipY)) {
    bounds = {
      left: o.flipX ? 1 - bounds.right : bounds.left,
      right: o.flipX ? 1 - bounds.left : bounds.right,
      top: o.flipY ? 1 - bounds.bottom : bounds.top,
      bottom: o.flipY ? 1 - bounds.top : bounds.bottom
    };
  }
  visibleBoundsCache.set(key, bounds);
  if (visibleBoundsCache.size > 200) visibleBoundsCache.delete(visibleBoundsCache.keys().next().value);
  return bounds;
}

/* Size of the visible image after background removal or other transparency. */
function visibleSize(o) {
  const b = visibleBounds(o);
  if (!b) return {w: o.w, h: o.h, dx: 0, dy: 0};
  const offset = rotatePoint(
    o.w * ((b.left + b.right) / 2 - .5),
    o.h * ((b.top + b.bottom) / 2 - .5),
    o.rotation
  );
  return {
    w: o.w * (b.right - b.left),
    h: o.h * (b.bottom - b.top),
    dx: offset.x,
    dy: offset.y
  };
}

function scaleToVisibleSize(o, width, height) {
  const before = visibleSize(o);
  if (width != null) o.w = clamp(round(o.w * width / before.w, 3), .5, 500);
  if (height != null) o.h = clamp(round(o.h * height / before.h, 3), .5, 500);
  const after = visibleSize(o);
  o.x = clamp(round(o.x + before.dx - after.dx, 3), -500, 500);
  o.y = clamp(round(o.y + before.dy - after.dy, 3), -500, 500);
}

/* Bounds used for layout exclude transparent margins of masked images. */
function layoutExtent(o) {
  const size = visibleSize(o);
  if (!size.dx && !size.dy && size.w === o.w && size.h === o.h) return {...extent(o), dx: 0, dy: 0};
  const e = extent({...o, w: size.w, h: size.h});
  return {...e, dx: size.dx, dy: size.dy};
}

function hasCurvedSelection(o) {
  return !!(o.curvedSelection || (o.type === "text" && o.curve && !o.monogram));
}

function handles(o) {
  const scale = canvas.getBoundingClientRect().width / W || 4;
  let pad = 0;
  const signs = [[-1, -1], [1, -1], [1, 1], [-1, 1]];
  const bounds = visibleBounds(o) || {left: 0, top: 0, right: 1, bottom: 1};
  const corner = (sx, sy, padding) => {
    const x = -o.w / 2 + (sx < 0 ? bounds.left : bounds.right) * o.w + sx * padding;
    const y = -o.h / 2 + (sy < 0 ? bounds.top : bounds.bottom) * o.h + sy * padding;
    return world(o, x, y);
  };
  if (hasCurvedSelection(o)) {
    // Keep selection controls outside the first and last letters and their cut border.
    pad = 9 / scale + Math.max(0, doc.border || 0);
    const inset = 6 / scale;
    const fits = (padding) => signs.every(([sx, sy]) => {
      const p = corner(sx, sy, padding);
      return p.x >= inset && p.x <= W - inset && p.y >= inset && p.y <= H - inset;
    });
    if (!fits(pad)) {
      let low = 0, high = pad;
      if (fits(0)) {
        for (let i = 0; i < 12; i++) {
          const mid = (low + high) / 2;
          if (fits(mid)) low = mid; else high = mid;
        }
        pad = low;
      } else pad = 0;
    }
  }
  return {
    pad,
    corners: signs.map(([sx, sy]) => ({sx, sy, ...corner(sx, sy, pad)})),
    rotate: (() => {
      const bounds = visibleBounds(o) || {top: 0};
      return world(o, 0, -o.h / 2 + bounds.top * o.h - pad - 25 / scale);
    })()
  };
}

function draw() {
  const rect = canvas.getBoundingClientRect();
  if (!rect.width) return;
  const dpr = window.devicePixelRatio || 1;
  const pw = Math.round(rect.width * dpr), ph = Math.round(rect.height * dpr);
  if (canvas.width !== pw || canvas.height !== ph) {
    canvas.width = pw; canvas.height = ph;
  }
  const scale = pw / W;
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.fillStyle = doc.background;
  ctx.fillRect(0, 0, W, H);
  if ($("snap").checked) {
    ctx.fillStyle = "#80808055";
    for (let x = 5; x < W; x += 5)
      for (let y = 5; y < H; y += 5)
        ctx.fillRect(x - .08, y - .08, .16, .16);
  }
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  doc.objects.forEach((o) => drawObject(ctx, o));

  if ($("show-cuts").checked && cutRevision === revision) {
    ctx.save();
    ctx.strokeStyle = "#ff0088";
    ctx.lineWidth = 1.5 * dpr / scale;
    for (const path of cutPaths) {
      ctx.beginPath();
      path.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
      ctx.closePath();
      ctx.stroke();
    }
    ctx.restore();
  }

  const o = current();
  const multiple = multiSelection.length > 1 && multiSelection.includes(selected);
  if (multiple || (typeof marquee !== "undefined" && marquee)) drawDesignSelection(scale, dpr);
  if (o && !o.hidden && !multiple) {
    const h = handles(o);
    const px = dpr / scale;
    ctx.save();
    ctx.strokeStyle = "#087f78";
    ctx.fillStyle = "#ffffff";
    ctx.lineWidth = 1.3 * px;
    ctx.beginPath();
    h.corners.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y));
    ctx.closePath();
    ctx.stroke();
    if (!o.locked) {
      const bounds = visibleBounds(o) || {top: 0};
      const top = world(o, 0, -o.h / 2 + bounds.top * o.h - h.pad);
      ctx.beginPath(); ctx.moveTo(top.x, top.y); ctx.lineTo(h.rotate.x, h.rotate.y); ctx.stroke();
      for (const p of h.corners) {
        ctx.fillRect(p.x - 4.5 * px, p.y - 4.5 * px, 9 * px, 9 * px);
        ctx.strokeRect(p.x - 4.5 * px, p.y - 4.5 * px, 9 * px, 9 * px);
      }
      ctx.beginPath();
      ctx.arc(h.rotate.x, h.rotate.y, 5.5 * px, 0, Math.PI * 2);
      ctx.fill(); ctx.stroke();
    }
    ctx.restore();
  }
}

function resizeCanvas() {
  const ws = $("workspace");
  let width;
  if (fit) {
    const availableW = Math.max(180, ws.clientWidth - 44);
    const availableH = Math.max(280, ws.clientHeight - 65);
    width = Math.min(availableW, availableH * W / H, 720);
    zoom = width / (W * 3.7795);
  } else {
    width = W * 3.7795 * zoom;
  }
  canvas.style.width = `${width}px`;
  canvas.style.height = `${width * H / W}px`;
  $("zoom-label").textContent = `${Math.round(zoom * 100)}%`;
  draw();
}

/* ---------- State and history ---------- */

function commit() {
  const next = state();
  if (next === baseline) { sync(); return; }
  undoStack.push(baseline);
  if (undoStack.length > 100) undoStack.shift();
  redoStack = [];
  baseline = next;
  changed();
}

function changed() {
  revision++;
  multiSelection = multiSelection.filter((id) => doc.objects.some((o) => o.id === id));
  if (selected && !current()) selected = multiSelection.length ? multiSelection[multiSelection.length - 1] : null;
  sync();
  schedulePreview();
  scheduleDraft();
}

function restore(serialized) {
  doc = JSON.parse(serialized);
  baseline = serialized;
  if (!current()) selected = multiSelection.find((id) => doc.objects.some((o) => o.id === id)) || null;
  changed();
}
function undo() {
  if (gesture || !undoStack.length) return;
  redoStack.push(state());
  restore(undoStack.pop());
}
function redo() {
  if (gesture || !redoStack.length) return;
  undoStack.push(state());
  restore(redoStack.pop());
}

const appTitle = document.title;

function updateSaveState() {
  $("save-state").textContent = dirty() ? "Unsaved changes" : savedName ? "Saved" : "New project";
  document.title = `${dirty() ? "* " : ""}${doc.name} — ${appTitle}`;
}

function sync() {
  if (document.activeElement !== $("project-name")) $("project-name").value = doc.name;
  $("undo").disabled = !undoStack.length;
  $("redo").disabled = !redoStack.length;
  const o = current();
  for (const id of ["duplicate", "delete", "fill"]) $(id).disabled = !o;
  if (o && o.locked) $("delete").disabled = true;
  const index = o ? doc.objects.indexOf(o) : -1;
  $("forward").disabled = !o || o.locked || index === doc.objects.length - 1;
  $("backward").disabled = !o || o.locked || index === 0;
  $("arrange").disabled = !doc.objects.some((item) => !item.hidden && !item.locked);
  $("empty-state").hidden = doc.objects.length > 0;
  $("layer-count").textContent = String(doc.objects.length);
  $("layers-empty").hidden = doc.objects.length > 0;

  const list = $("layers");
  list.replaceChildren();
  [...doc.objects].reverse().forEach((item) => {
    const li = el("li", {class: ((item.id === selected || (multiSelection.includes(selected) && multiSelection.includes(item.id)) ? "selected " : "")) + (item.hidden ? "hidden-layer" : "")});
    li.dataset.id = item.id;
    if (item.locked) li.classList.add("locked-layer");
    li.append(
      el("button", {
        class: "layer-name",
        title: item.locked ? `${item.name} — locked` :
          item.groups && item.groups.length ? `${item.name} — drag to reorder the group; Option/Alt-drag to move only this layer` :
          `${item.name} — drag to reorder`,
        onclick: (e) => {
          if (e.shiftKey || e.metaKey || e.ctrlKey) toggleSelection(item, e.altKey);
          else setSelection(groupMembers(item, e.altKey).map((member) => member.id));
          if (!item.hidden || e.shiftKey || e.metaKey || e.ctrlKey) sync();
          else { setSelection([item.id]); sync(); }
        }
      }, (item.groups && item.groups.length ? "▣ " : "") + item.name),
      el("button", {
        class: "layer-toggle", title: item.hidden ? "Show layer" : "Hide layer",
        "aria-label": `${item.hidden ? "Show" : "Hide"} ${item.name}`,
        onclick: () => { item.hidden = !item.hidden; commit(); }
      }, item.hidden ? "Show" : "Hide"),
      el("button", {
        class: "layer-toggle", title: item.locked ? "Unlock layer" : "Lock layer",
        "aria-label": `${item.locked ? "Unlock" : "Lock"} ${item.name}`,
        onclick: () => { item.locked = !item.locked; commit(); }
      }, item.locked ? "Unlock" : "Lock")
    );
    list.append(li);
  });

  $("properties-empty").hidden = !!o;
  $("property-fields").hidden = !o;
  if (o) {
    $("property-fields").disabled = o.locked;
    $("text-fields").hidden = o.type !== "text";
    $("image-fields").hidden = o.type !== "image";
    $("paint-fields").hidden = o.type === "image";
    $("stroke-field").hidden = o.type === "text";
    $("radius-field").hidden = o.type !== "rect";
    if (o.type === "text" && typeof ensureFontOption === "function") ensureFontOption(o.font);
    for (const key of ["name", "text", "font", "align", "x", "y", "w", "h", "rotation", "fill", "stroke", "strokeWidth", "radius"]) {
      const input = $("p-" + key);
      if (input && o[key] !== undefined) {
        const shown = (key === "w" || key === "h") ? visibleSize(o)[key] : o[key];
        input.value = typeof shown === "number" ? String(round(shown)) : shown;
      }
    }
    $("p-opacity").value = String(round(o.opacity * 100, 0));
    for (const key of ["bold", "italic", "removeWhite"]) $("p-" + key).checked = o[key];
    $("remove-background").textContent = o.mask ? "Edit background removal" : "Remove background";
  }
  for (const key of ["border", "borderColor", "background", "spacing", "margin"]) {
    $("s-" + key).value = String(doc[key]);
  }
  updateSaveState();
  if (typeof renderProjectTabs === "function") renderProjectTabs();
  if (typeof syncDesign === "function") syncDesign();
  draw();
}

/* ---------- Objects ---------- */

function makeObject(type, values = {}) {
  const labels = {
    rect: "Rectangle", ellipse: "Ellipse", triangle: "Triangle", star: "Star",
    heart: "Heart", polygon: "Hexagon", text: "Text", image: "Image"
  };
  const count = doc.objects.filter((o) => o.type === type).length + 1;
  return {
    id: uid(), type, name: `${labels[type]} ${count}`,
    x: W / 2, y: H / 2, w: 25, h: 25, rotation: 0,
    fill: "#168c85", stroke: "#20343b", strokeWidth: 0, opacity: 1, radius: 0,
    hidden: false, locked: false, bold: type === "text", italic: false,
    removeWhite: false, ...values
  };
}

function canAdd(count = 1) {
  if (doc.objects.length + count > 200) {
    toast("A project can contain up to 200 objects.", true);
    return false;
  }
  return true;
}

function addObject(o) {
  if (!canAdd()) return;
  // Place new objects in a free area when possible.
  const placed = pack([...doc.objects.filter((item) => !item.hidden)], [o]);
  if (placed) {
    o.x = placed.get(o.id).x;
    o.y = placed.get(o.id).y;
  }
  doc.objects.push(o);
  selected = o.id;
  commit();
}

function addType(type) {
  const o = makeObject(type);
  if (type === "text") {
    Object.assign(o, {text: "Hello", font: "Arial", align: "center", fill: "#20343b"});
    const t = textLayout(o);
    o.w = 40;
    o.h = clamp(o.w * t.height / t.width, .5, 500);
  }
  addObject(o);
}

function duplicate() {
  const objects = selectionObjects();
  if (!objects.length || !canAdd(objects.length)) return;
  const copies = cloneObjects(objects, 4, 4);
  copies.forEach((copy) => {
    copy.name = (copy.name + " copy").slice(0, 120);
    copy.locked = false;
  });
  const index = Math.max(...objects.map((o) => doc.objects.indexOf(o)));
  doc.objects.splice(index + 1, 0, ...copies);
  setSelection(copies.map((o) => o.id));
  commit();
}
function remove() {
  const objects = selectionObjects();
  if (!objects.length) return;
  if (objects.some((o) => o.locked)) { toast("Unlock this layer before deleting it.", true); return; }
  const ids = new Set(objects.map((o) => o.id));
  doc.objects = doc.objects.filter((item) => !ids.has(item.id));
  setSelection([]);
  commit();
}
function moveLayer(delta) {
  const chosen = selectionObjects();
  if (chosen.length > 1) {
    if (chosen.some((o) => o.locked)) return;
    const ids = new Set(chosen.map((o) => o.id));
    const indices = chosen.map((o) => doc.objects.indexOf(o));
    if (delta > 0) indices.reverse();
    for (const i of indices) {
      const j = i + delta;
      if (j >= 0 && j < doc.objects.length && !ids.has(doc.objects[j].id)) {
        [doc.objects[i], doc.objects[j]] = [doc.objects[j], doc.objects[i]];
      }
    }
    commit();
    return;
  }
  const o = current();
  if (!o || o.locked) return;
  const i = doc.objects.indexOf(o), j = i + delta;
  if (j < 0 || j >= doc.objects.length) return;
  [doc.objects[i], doc.objects[j]] = [doc.objects[j], doc.objects[i]];
  commit();
}

/* Place movable objects around fixed ones, accounting for borders and spacing. */
function pack(fixed, movable) {
  const edge = doc.margin + doc.border;
  const gap = doc.spacing + 2 * doc.border;
  const occupied = fixed.map((o) => {
    const e = layoutExtent(o);
    return {x: o.x + e.dx - e.w / 2, y: o.y + e.dy - e.h / 2, w: e.w, h: e.h};
  });
  const result = new Map();
  const ordered = [...movable].sort((a, b) => layoutExtent(b).h - layoutExtent(a).h);
  for (const o of ordered) {
    const e = layoutExtent(o);
    const xs = new Set([edge]), ys = new Set([edge]);
    for (const r of occupied) {
      xs.add(r.x + r.w + gap);
      ys.add(r.y + r.h + gap);
    }
    const sortedX = [...xs].filter((x) => x >= edge - .001).sort((a, b) => a - b);
    const sortedY = [...ys].filter((y) => y >= edge - .001).sort((a, b) => a - b);
    let found = null;
    for (const y of sortedY) {
      if (y + e.h > H - edge + .001) break;
      for (const x of sortedX) {
        if (x + e.w > W - edge + .001) break;
        const overlap = occupied.some((r) =>
          x < r.x + r.w + gap - .001 && x + e.w + gap > r.x + .001 &&
          y < r.y + r.h + gap - .001 && y + e.h + gap > r.y + .001
        );
        if (!overlap) { found = {x, y, w: e.w, h: e.h}; break; }
      }
      if (found) break;
    }
    if (!found) return null;
    occupied.push(found);
    result.set(o.id, {
      x: round(found.x + e.w / 2 - e.dx, 3),
      y: round(found.y + e.h / 2 - e.dy, 3)
    });
  }
  return result;
}

function arrange() {
  const fixed = doc.objects.filter((o) => !o.hidden && o.locked);
  const movable = doc.objects.filter((o) => !o.hidden && !o.locked);
  if (!movable.length) return;
  const result = packUnits(fixed, movable);
  if (!result) {
    toast("The objects don't fit on one sheet with the current spacing. Make them smaller or reduce spacing.", true);
    return;
  }
  for (const o of movable) Object.assign(o, result.get(o.id));
  commit();
  toast("Objects arranged.");
}

function repeatSelected() {
  const objects = selectionObjects();
  if (!objects.length) return;
  const count = Number($("fill-count").value);
  if (!Number.isInteger(count) || count < 2 || count > 100) {
    toast("Enter a total of 2 to 100 copies.", true);
    return;
  }
  if (!canAdd((count - 1) * objects.length)) return;
  const copies = [];
  for (let i = 0; i < count - 1; i++) {
    for (const copy of cloneObjects(objects)) {
      copy.locked = false; copy.hidden = false;
      copy.name = `${copy.name} ${i + 2}`.slice(0, 120);
      copies.push(copy);
    }
  }
  const fixed = doc.objects.filter((item) => !item.hidden && item.locked);
  const movable = [...doc.objects.filter((item) => !item.hidden && !item.locked), ...copies];
  const result = packUnits(fixed, movable);
  if (!result) {
    toast(`${copies.length + objects.length} objects don't fit with the other objects. Try fewer copies or make the objects smaller.`, true);
    return;
  }
  doc.objects.push(...copies);
  for (const item of movable) Object.assign(item, result.get(item.id));
  commit();
}

/* ---------- Pointer interaction ---------- */

function pointer(e) {
  const r = canvas.getBoundingClientRect();
  return {x: (e.clientX - r.left) / r.width * W, y: (e.clientY - r.top) / r.height * H};
}
function hitHandle(o, p) {
  if (!o || o.hidden || o.locked) return null;
  const tolerance = 9 * W / canvas.getBoundingClientRect().width;
  const h = handles(o);
  if (Math.hypot(p.x - h.rotate.x, p.y - h.rotate.y) <= tolerance) return {mode: "rotate"};
  for (const c of h.corners) {
    if (Math.hypot(p.x - c.x, p.y - c.y) <= tolerance) return {mode: "resize", corner: c};
  }
  return null;
}
function hitObject(p) {
  return [...doc.objects].reverse().find((o) => {
    if (o.hidden) return false;
    const q = local(o, p);
    if (Math.abs(q.x) > o.w / 2 || Math.abs(q.y) > o.h / 2) return false;
    if (advancedArtwork(o) || o.flipX || o.flipY) {
      if (o.type === "image" || advancedArtwork(o)) {
        const qx = o.flipX ? -q.x : q.x, qy = o.flipY ? -q.y : q.y;
        if (advancedArtwork(o)) {
          const source = renderAdvanced(o, 6);
          const x = clamp(Math.floor((qx / o.w + .5) * source.width), 0, source.width - 1);
          const y = clamp(Math.floor((qy / o.h + .5) * source.height), 0, source.height - 1);
          return source.getContext("2d").getImageData(x, y, 1, 1).data[3] > 0;
        }
        const source = imageSource(o);
        if (o.mask && source) {
          const x = clamp(Math.floor((qx / o.w + .5) * source.width), 0, source.width - 1);
          const y = clamp(Math.floor((qy / o.h + .5) * source.height), 0, source.height - 1);
          return source.getContext("2d").getImageData(x, y, 1, 1).data[3] > 0;
        }
        return true;
      }
    }
    if (o.type === "image" && o.mask) {
      const source = imageSource(o);
      if (source) {
        const x = clamp(Math.floor((q.x / o.w + .5) * source.width), 0, source.width - 1);
        const y = clamp(Math.floor((q.y / o.h + .5) * source.height), 0, source.height - 1);
        return source.getContext("2d").getImageData(x, y, 1, 1).data[3] > 0;
      }
    }
    return true;
  }) || null;
}
function snap(v) { return $("snap").checked ? Math.round(v / 2) * 2 : v; }

canvas.addEventListener("pointerdown", (e) => {
  if (e.button !== 0) return;
  canvas.focus({preventScroll: true});
  const p = pointer(e);
  if (beginDesignGesture(e, p)) return;
  const o = current();
  const handle = hitHandle(o, p);
  if (o && !o.locked) {
    gesture = {
      mode: handle ? handle.mode : "move",
      corner: handle && handle.corner,
      start: p, original: {...o}, id: o.id, pointerId: e.pointerId
    };
    canvas.setPointerCapture(e.pointerId);
  }
  sync();
});

canvas.addEventListener("pointermove", (e) => {
  const p = pointer(e);
  if (moveDesignGesture(e, p)) return;
  if (!gesture) {
    const chosen = selectionObjects();
    const h = hitHandle(chosen.length > 1 ? selectionFrame(chosen) : current(), p);
    canvas.style.cursor = h ? (h.mode === "rotate" ? "grab" : "nwse-resize") :
      hitObject(p) ? "move" : "default";
    return;
  }
  if (e.pointerId !== gesture.pointerId) return;
  const o = doc.objects.find((item) => item.id === gesture.id);
  if (!o) return;
  const a = gesture.original;
  if (gesture.mode === "move") {
    o.x = clamp(round(snap(a.x + p.x - gesture.start.x), 3), -500, 500);
    o.y = clamp(round(snap(a.y + p.y - gesture.start.y), 3), -500, 500);
  } else if (gesture.mode === "rotate") {
    let angle = Math.atan2(p.y - a.y, p.x - a.x) * 180 / Math.PI + 90;
    if (e.shiftKey) angle = Math.round(angle / 15) * 15;
    o.rotation = normalizeAngle(angle);
  } else if (gesture.mode === "resize") {
    const {sx, sy} = gesture.corner;
    const startBounds = visibleBounds(a) || {left: 0, top: 0, right: 1, bottom: 1};
    const anchor = world(
      a,
      -a.w / 2 + (sx < 0 ? startBounds.right : startBounds.left) * a.w,
      -a.h / 2 + (sy < 0 ? startBounds.bottom : startBounds.top) * a.h
    );
    let end = p;
    if (hasCurvedSelection(a)) {
      const corner = world(a, sx * a.w / 2, sy * a.h / 2);
      end = {x: corner.x + p.x - gesture.start.x, y: corner.y + p.y - gesture.start.y};
    }
    const q = rotatePoint(end.x - anchor.x, end.y - anchor.y, -a.rotation);
    const startVisible = visibleSize(a);
    let w = Math.max(.5, sx * q.x), h = Math.max(.5, sy * q.y);
    if ($("keep-ratio").checked !== e.shiftKey) {
      const scale = Math.max(.001, (w * startVisible.w + h * startVisible.h) / (startVisible.w * startVisible.w + startVisible.h * startVisible.h));
      const minimum = Math.max(.5 / startVisible.w, .5 / startVisible.h);
      const maximum = Math.min(500 / startVisible.w, 500 / startVisible.h);
      const s = clamp(scale, minimum, maximum);
      w = startVisible.w * s; h = startVisible.h * s;
    }
    w = clamp(w, .5, 500); h = clamp(h, .5, 500);
    o.w = round(a.w * w / startVisible.w, 3);
    o.h = round(a.h * h / startVisible.h, 3);
    const endBounds = visibleBounds(o) || {left: 0, top: 0, right: 1, bottom: 1};
    const anchorLocal = {
      x: -o.w / 2 + (sx < 0 ? endBounds.right : endBounds.left) * o.w,
      y: -o.h / 2 + (sy < 0 ? endBounds.bottom : endBounds.top) * o.h
    };
    const placed = rotatePoint(anchorLocal.x, anchorLocal.y, a.rotation);
    o.x = clamp(round(anchor.x - placed.x, 3), -500, 500);
    o.y = clamp(round(anchor.y - placed.y, 3), -500, 500);
  }
  draw();
});

function endGesture(e) {
  if (marquee) { finishMarquee(e); return; }
  if (!gesture || (e && e.pointerId !== gesture.pointerId)) return;
  gesture = null;
  commit();
}
canvas.addEventListener("pointerup", endGesture);
canvas.addEventListener("pointercancel", endGesture);
canvas.addEventListener("lostpointercapture", endGesture);
canvas.addEventListener("dblclick", () => {
  const o = current();
  if (o && o.type === "text" && !o.locked) {
    $("p-text").focus();
    $("p-text").select();
  }
});

/* ---------- Property controls ---------- */

const numericLimits = {
  x: [-500, 500], y: [-500, 500], w: [.5, 500], h: [.5, 500],
  rotation: [-360, 360], strokeWidth: [0, 10], radius: [0, 100], opacity: [5, 100]
};

function bindProperty(key, transform = (v) => v) {
  const input = $("p-" + key);
  input.addEventListener("change", () => {
    const o = current();
    if (!o || o.locked) return;
    let value = input.type === "checkbox" ? input.checked : input.value;
    if (input.type === "number") {
      const [lo, hi] = numericLimits[key];
      value = Number(value);
      if (input.value.trim() === "" || !Number.isFinite(value) || value < lo || value > hi) {
        toast(`Enter a value between ${lo} and ${hi}.`, true);
        sync(); return;
      }
    }
    value = transform(value);
    if (key === "text" && !value.trim()) {
      toast("Text cannot be empty.", true); sync(); return;
    }
    if (key === "text" && o.monogram && graphemes(value.trim()).length > 3) {
      toast("A monogram must contain 1 to 3 letters.", true); sync(); return;
    }
    if (key === "name") {
      value = value.trim();
      if (!value) { sync(); return; }
    }
    if (key === "w" || key === "h") {
      const visible = visibleSize(o);
      const ratio = value / visible[key];
      const other = key === "w" ? "h" : "w";
      const next = $("keep-ratio").checked ? visible[other] * ratio : visible[other];
      if (next < .5 || next > 500 || o.w * ratio < .5 || o.h * ratio < .5) {
        toast("The resulting size must be between 0.5 and 500 mm.", true);
        sync(); return;
      }
      scaleToVisibleSize(o, key === "w" ? value : next, key === "h" ? value : next);
      commit();
      return;
    }
    const textChanged = o.type === "text" && ["text", "font", "align", "bold", "italic"].includes(key);
    const before = textChanged ? textLayout(o) : null;
    o[key] = value;
    if (textChanged) {
      const after = textLayout(o);
      o.w = clamp(round(o.w * after.width / before.width, 3), .5, 500);
      o.h = clamp(round(o.h * after.height / before.height, 3), .5, 500);
      const available = 2 * (doc.margin + doc.border);
      const e = extent(o);
      const scale = Math.min(1, (W - available) / e.w, (H - available) / e.h);
      if (scale < 1) {
        o.w = Math.max(.5, round(o.w * scale, 3));
        o.h = Math.max(.5, round(o.h * scale, 3));
      }
      const fitted = extent(o);
      const edge = doc.margin + doc.border;
      o.x = clamp(o.x, edge + fitted.w / 2, W - edge - fitted.w / 2);
      o.y = clamp(o.y, edge + fitted.h / 2, H - edge - fitted.h / 2);
    }
    commit();
  });
}
for (const key of ["name", "text", "font", "align", "x", "y", "w", "h", "rotation", "fill", "stroke", "strokeWidth", "radius", "bold", "italic", "removeWhite"]) {
  bindProperty(key);
}
bindProperty("opacity", (v) => v / 100);

for (const key of ["border", "borderColor", "background", "spacing", "margin"]) {
  $("s-" + key).addEventListener("change", () => {
    const input = $("s-" + key);
    let value = input.value;
    if (input.type === "number") {
      const max = key === "border" ? 10 : 30;
      value = Number(value);
      if (input.value.trim() === "" || !Number.isFinite(value) || value < 0 || value > max) {
        toast(`Enter a value between 0 and ${max} mm.`, true);
        sync(); return;
      }
    }
    doc[key] = value;
    commit();
  });
}
$("project-name").addEventListener("change", () => {
  const name = $("project-name").value.trim();
  if (!name) { sync(); return; }
  doc.name = name;
  commit();
});

/* ---------- Import and projects ---------- */

function readFile(file, asText = false) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error(`Cannot read ${file.name}`));
    if (asText) reader.readAsText(file);
    else reader.readAsDataURL(file);
  });
}

function loadImage(id, asset) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => { images.set(id, {image}); resolve(); };
    image.onerror = () => reject(new Error("The browser could not display an image."));
    image.src = asset.src;
  });
}

async function importFiles(files) {
  tabImports++;
  try {
    await importFilesIntoProject(files);
  } finally {
    tabImports--;
  }
}

async function importFilesIntoProject(files) {
  for (const file of files) {
    await attempt(async () => {
      if (!canAdd()) return;
      if (file.size > 15 * 1024 * 1024) throw new Error(`${file.name} is larger than 15 MB.`);
      const url = await readFile(file);
      const data = url.split(",")[1] || "";
      const asset = await api("/api/import", {name: file.name, data, saveToLibrary: true});
      const name = file.name.replace(/\.[^.]+$/, "").slice(0, 120) || "Image";
      if (asset.pdf) {
        const pages = await choosePDFPages(file.name, asset.pages);
        for (const page of pages) {
          if (!canAdd()) break;
          const pageName = asset.pages > 1 ? `${name.slice(0, 105)} ${page + 1}` : name;
          const rendered = await api("/api/import", {name: file.name, data, page, saveToLibrary: true, libraryName: pageName});
          await addImportedAsset(rendered, pageName);
        }
        return;
      }
      await addImportedAsset(asset, name);
    });
  }
}

function walkObjects(objects, visit) {
  for (const o of objects) {
    visit(o);
    if (o.merged) walkObjects(o.merged.objects, visit);
  }
}

function collectAssets(objects) {
  const assets = {}, masks = {};
  walkObjects(objects, (o) => {
    if (o.type === "image") {
      assets[o.asset] = assetPool.get(o.asset);
      if (o.effect) assets[o.effect.asset] = assetPool.get(o.effect.asset);
    }
    if (o.fillStyle && o.fillStyle.type === "photo") assets[o.fillStyle.asset] = assetPool.get(o.fillStyle.asset);
    if (o.mask) masks[o.mask] = maskPool.get(o.mask).src;
  });
  return {assets, masks};
}

function serializeProject() {
  const {assets, masks} = collectAssets(doc.objects);
  const project = {...JSON.parse(state()), assets, curvedTextLayout: 2};
  if (Object.keys(masks).length) project.masks = masks;
  return project;
}

async function prepareProject(project, storedName = null) {
  const validated = (await api("/api/projects/validate", {project})).project;
  const mapping = new Map();
  const loaded = [];
  for (const [oldId, asset] of Object.entries(validated.assets)) {
    const id = uid();
    await loadImage(id, asset);
    mapping.set(oldId, id);
    loaded.push([id, asset]);
  }
  const maskMapping = new Map();
  const loadedMasks = [];
  for (const [oldId, src] of Object.entries(validated.masks || {})) {
    const id = uid();
    loadedMasks.push([id, await loadMask(src)]);
    maskMapping.set(oldId, id);
  }
  for (const [id, asset] of loaded) assetPool.set(id, asset);
  for (const [id, mask] of loadedMasks) maskPool.set(id, mask);
  const next = {...validated};
  delete next.assets;
  delete next.masks;
  walkObjects(next.objects, (o) => {
    if (o.type === "image") {
      o.asset = mapping.get(o.asset);
      if (o.mask) o.mask = maskMapping.get(o.mask);
      if (o.effect) o.effect = {...o.effect, asset: mapping.get(o.effect.asset)};
    }
    if (o.fillStyle && o.fillStyle.type === "photo") {
      o.fillStyle = {...o.fillStyle, asset: mapping.get(o.fillStyle.asset)};
    }
  });
  migrateCurvedText(next);
  const serialized = JSON.stringify(next);
  return {
    id: uid(), doc: next, selected: null, multiSelection: [],
    undoStack: [], redoStack: [], baseline: serialized,
    savedName: storedName, savedState: storedName ? serialized : "",
    zoom: 1, fit: true
  };
}

async function loadProject(project, storedName = null) {
  const prepared = await prepareProject(project, storedName);
  doc = prepared.doc;
  selected = null;
  multiSelection = [];
  undoStack = []; redoStack = [];
  baseline = state();
  savedName = storedName;
  savedState = storedName ? state() : "";
  changed();
}

function download(blob, name) {
  if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.crycut) {
    attempt(async () => {
      const url = await readFile(blob);
      await nativeRequest("save-file", {name, data: url.split(",")[1] || ""});
    });
    return;
  }
  const url = URL.createObjectURL(blob);
  const a = el("a", {href: url, download: name});
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function filename() {
  return doc.name.replace(/[^\p{L}\p{N}_-]+/gu, "-").replace(/^-+|-+$/g, "") || "stickers";
}

/* ---------- Dialogs ---------- */

const dialog = $("dialog");
let dialogResolve = null;
let dialogCleanup = null;
function closeDialog(value = false) {
  if (dialogCleanup) {
    const cleanup = dialogCleanup;
    dialogCleanup = null;
    cleanup();
  }
  dialog.classList.remove("background-dialog", "library-dialog");
  if (dialogResolve) {
    const resolve = dialogResolve;
    dialogResolve = null;
    resolve(value);
  }
  if (dialog.open) dialog.close();
  $("dialog-body").replaceChildren();
}
function openDialog(title, ...content) {
  if (dialog.open) closeDialog();
  $("dialog-title").textContent = title;
  $("dialog-body").replaceChildren(...content);
  dialog.showModal();
}
$("dialog-close").addEventListener("click", () => closeDialog());
dialog.addEventListener("cancel", (e) => { e.preventDefault(); closeDialog(); });

function confirmAction(title, message, confirmText = "Continue") {
  return new Promise((resolve) => {
    openDialog(title,
      el("p", {}, message),
      el("div", {class: "dialog-actions"},
        el("button", {onclick: () => closeDialog(false)}, "Cancel"),
        el("button", {class: "primary", onclick: () => closeDialog(true)}, confirmText)
      )
    );
    dialogResolve = resolve;
  });
}
async function saveProject() {
  const tab = captureProjectTab();
  const project = serializeProject();
  const snapshot = state();
  try {
    await api("/api/projects/save", {project, overwrite: savedName === project.name});
  } catch (error) {
    if (error.status !== 409) throw error;
    const yes = await confirmAction("Replace saved project?", error.message + " Replace it with the current sheet?", "Replace");
    if (!yes) return;
    await api("/api/projects/save", {project, overwrite: true});
  }
  if (activeProjectTab === tab) {
    savedName = project.name;
    savedState = snapshot;
  } else {
    tab.savedName = project.name;
    tab.savedState = snapshot;
  }
  updateSaveState();
  renderProjectTabs();
  scheduleDraft();
  toast(`Saved “${project.name}”.`);
}

async function openProjects() {
  const {projects} = await api("/api/projects");
  const list = el("div", {class: "list"});
  if (!projects.length) list.append(el("p", {class: "muted"}, "No saved projects yet."));
  for (const p of projects) {
    const row = el("div", {class: "list-row"});
    row.append(
      el("button", {
        class: "grow",
        onclick: () => attempt(async () => {
          closeDialog();
          const existing = projectTabs.find((tab) =>
            (tab === activeProjectTab ? savedName : tab.savedName) === p.name);
          if (existing) {
            switchProjectTab(existing.id);
            return;
          }
          const result = await api("/api/projects/open", {name: p.name});
          await openProjectTab(result.project, p.name);
        })
      }, `${p.name} — ${p.objects} object${p.objects === 1 ? "" : "s"}`),
      el("button", {
        class: "danger", "aria-label": `Delete ${p.name}`,
        onclick: () => attempt(async () => {
          if (await confirmAction("Delete saved project?", `Delete the saved project “${p.name}”?`, "Delete")) {
            await api("/api/projects/delete", {name: p.name});
            for (const tab of projectTabs) {
              if (tab === activeProjectTab) {
                if (savedName === p.name) { savedName = null; savedState = ""; }
              } else if (tab.savedName === p.name) {
                tab.savedName = null; tab.savedState = "";
              }
            }
            updateSaveState();
            renderProjectTabs();
            scheduleDraft();
          }
          await openProjects();
        })
      }, "Delete")
    );
    list.append(row);
  }
  openDialog("Open project", list,
    el("div", {class: "dialog-actions"},
      el("button", {
        onclick: () => {
          const blob = new Blob([JSON.stringify(serializeProject())], {type: "application/json"});
          download(blob, filename() + ".crycut.json");
        }
      }, "Download current project"),
      el("button", {class: "primary", onclick: () => { closeDialog(); $("project-file").click(); }}, "Open project file…")
    )
  );
}

/* ---------- Preview, export, printing ---------- */

function outsideObjects() {
  return doc.objects.filter((o) => {
    if (o.hidden) return false;
    const e = layoutExtent(o), b = doc.border;
    const x = o.x + e.dx, y = o.y + e.dy;
    return x - e.w / 2 - b < -.001 || y - e.h / 2 - b < -.001 ||
      x + e.w / 2 + b > W + .001 || y + e.h / 2 + b > H + .001;
  });
}

function renderPayload() {
  if (!doc.objects.some((o) => !o.hidden)) throw new Error("Add at least one visible object to the sheet.");
  const outside = outsideObjects();
  if (outside.length) {
    throw new Error(`Move inside the sheet, including the cut border: ${outside.map((o) => o.name).join(", ")}.`);
  }
  const c = document.createElement("canvas");
  const scale = 16;
  c.width = W * scale; c.height = H * scale;
  const g = c.getContext("2d");
  g.scale(scale, scale);
  g.imageSmoothingEnabled = true;
  g.imageSmoothingQuality = "high";
  doc.objects.forEach((o) => drawObject(g, o));
  return {
    artwork: c.toDataURL("image/png"),
    settings: {background: doc.background, border: doc.border, borderColor: doc.borderColor,
      ...(doc.interiorCuts ? {interiorCuts: true} : {})}
  };
}

function schedulePreview() {
  clearTimeout(previewTimer);
  cutPaths = []; cutRevision = -1;
  if (!doc.objects.some((o) => !o.hidden)) {
    $("cut-status").textContent = "Add artwork to see cut outlines.";
    $("cut-status").className = "muted";
    $("preview-state").textContent = "Ready";
    draw();
    return;
  }
  $("cut-status").textContent = "Updating cut outlines…";
  $("cut-status").className = "muted";
  $("preview-state").textContent = "Updating preview…";
  previewTimer = setTimeout(updatePreview, 450);
}

async function updatePreview() {
  if (previewRunning) {
    previewTimer = setTimeout(updatePreview, 250);
    return;
  }
  if (gesture) {
    previewTimer = setTimeout(updatePreview, 250);
    return;
  }
  const rev = revision;
  previewRunning = true;
  try {
    const result = await api("/api/preview", renderPayload());
    if (rev !== revision) return;
    cutPaths = result.paths;
    cutRevision = rev;
    $("cut-status").textContent = `${result.cuts} cut outline${result.cuts === 1 ? "" : "s"} · about ${Math.ceil(result.seconds / 60)} min per sheet`;
    $("cut-status").className = "muted";
    $("preview-state").textContent = "Preview up to date";
  } catch (error) {
    if (rev !== revision) return;
    $("cut-status").textContent = error.message;
    $("cut-status").className = "muted error-text";
    $("preview-state").textContent = "Preview unavailable";
  } finally {
    previewRunning = false;
    draw();
  }
}

function exportDialog() {
  try { renderPayload(); } catch (error) { toast(error.message, true); return; }
  const errorBox = el("p", {class: "dialog-error", role: "alert"});
  const options = [
    ["zip", "Complete sheet bundle (ZIP)", "Print image, cut paths, preview, and editable project"],
    ["jpg", "Print image (JPEG)", "1200 × 2100 printer image without cut guides"],
    ["png", "Preview image (PNG)", "Sheet with pink cut outlines"],
    ["plt", "Cut paths (PLT)", "Calibrated cutter commands"],
    ["pdf", "Print image (PDF)", "Printer image as a PDF document"]
  ];
  const list = el("div", {class: "export-options"});
  for (const [kind, title, description] of options) {
    const button = el("button", {}, el("strong", {}, title), el("small", {}, description));
    button.addEventListener("click", async () => {
      list.querySelectorAll("button").forEach((b) => b.disabled = true);
      errorBox.textContent = "";
      try {
        const body = {...renderPayload(), kind};
        if (kind === "zip") body.project = serializeProject();
        const blob = await api("/api/export", body, true);
        download(blob, `${filename()}-${kind === "zip" ? "sheet" : kind === "png" ? "preview" : kind === "plt" ? "cut" : "print"}.${kind}`);
        closeDialog();
        toast("Export downloaded.");
      } catch (error) {
        errorBox.textContent = error.message;
        list.querySelectorAll("button").forEach((b) => b.disabled = false);
      }
    });
    list.append(button);
  }
  openDialog("Export sheet", list, errorBox);
}

function showPrinter() {
  $("printer-name").textContent = printer.configured ? printer.name : "No printer configured";
  $("refresh-status").disabled = !printer.configured || !!(job && job.active);
}

async function refreshStatus() {
  const button = $("refresh-status");
  button.disabled = true;
  $("printer-status").className = "muted";
  $("printer-status").textContent = "Connecting to printer…";
  try {
    const s = await api("/api/printer/status", {});
    const list = el("dl");
    const rows = [
      ["State", s.state.name],
      ["Prints left", s.cartridge.prints_left === null ? "Unavailable" :
        `${s.cartridge.prints_left}${s.cartridge.capacity ? " / " + s.cartridge.capacity : ""}`],
      ["Sheets printed", s.usage.sticker_sheets_printed ?? "Unavailable"],
      ["Model", s.printer.model || "Unknown"],
      ["Firmware", s.firmware.main || "Unknown"],
      ["Alerts", s.state.alerts.join("; ") || "None"]
    ];
    for (const [k, v] of rows) list.append(el("dt", {}, k), el("dd", {class: k === "Alerts" && s.state.alerts.length ? "error-text" : ""}, String(v)));
    $("printer-status").replaceChildren(list);
  } catch (error) {
    $("printer-status").className = "muted error-text";
    $("printer-status").textContent = error.message;
  } finally {
    showPrinter();
  }
}

async function findPrinter() {
  const message = el("p", {}, "Looking for StickerPix printers…");
  const list = el("div", {class: "list"});
  openDialog("Find printer", message, list);
  try {
    const result = await api("/api/printer/discover", {});
    if (!message.isConnected) return;
    if (!result.printers.length) {
      message.textContent = "No printers found. Turn on the printer and Bluetooth, then try again.";
      return;
    }
    message.textContent = "Choose a printer. Close other apps that are connected to it.";
    for (const p of result.printers) {
      list.append(el("button", {
        class: "wide",
        onclick: async () => {
          list.querySelectorAll("button").forEach((b) => b.disabled = true);
          message.textContent = `Connecting to ${p.name}…`;
          try {
            const info = await api("/api/printer/select", {address: p.address});
            printer = {...printer, ...info};
            showPrinter();
            closeDialog();
            await refreshStatus();
          } catch (error) {
            message.textContent = error.message;
            list.querySelectorAll("button").forEach((b) => b.disabled = false);
          }
        }
      }, `${p.name} (${p.address})`));
    }
  } catch (error) {
    if (message.isConnected) message.textContent = error.message;
  }
}

async function printDialog() {
  if (job && job.active) { toast("A job is already running.", true); return; }
  let payload;
  try { payload = renderPayload(); }
  catch (error) { toast(error.message, true); return; }

  const copies = el("input", {id: "print-copies", type: "number", min: "1", max: "36", step: "1", value: "1"});
  const mode = el("select", {id: "print-mode"},
    el("option", {value: "physical", disabled: !printer.printing_enabled || !printer.configured}, "Print and cut on printer"),
    el("option", {value: "simulated"}, "Simulate without printer")
  );
  if (!printer.printing_enabled || !printer.configured) mode.value = "simulated";
  const errorBox = el("p", {class: "dialog-error", role: "alert"});
  const next = el("button", {class: "primary", id: "review-print"}, "Review sheet");
  const notes = [];
  if (!printer.printing_enabled) notes.push(el("p", {class: "muted"}, "Physical printing is disabled in this session."));
  else if (!printer.configured) notes.push(el("p", {class: "muted"}, "No printer is configured. You can still run a simulation."));
  openDialog("Print & cut",
    el("label", {}, "Number of sheets", copies),
    el("label", {}, "Mode", mode),
    ...notes, errorBox,
    el("div", {class: "dialog-actions"},
      el("button", {onclick: () => closeDialog()}, "Cancel"), next)
  );

  next.addEventListener("click", async () => {
    const count = Number(copies.value);
    if (!Number.isInteger(count) || count < 1 || count > 36) {
      errorBox.textContent = "Enter a number of sheets between 1 and 36.";
      return;
    }
    next.disabled = true;
    errorBox.textContent = "";
    try {
      const prepared = await api("/api/print/prepare", {
        ...payload, copies: count, simulated: mode.value === "simulated"
      });
      if (!next.isConnected) return;
      const check = el("input", {type: "checkbox", id: "confirm-media"});
      const send = el("button", {
        class: "primary", id: "confirm-print", disabled: true
      }, prepared.simulated ? "Start simulation" : "Send to printer");
      check.addEventListener("change", () => { send.disabled = !check.checked; });
      const reviewError = el("p", {class: "dialog-error", role: "alert"});
      const details = el("div", {},
        el("dl", {},
          el("dt", {}, "Printer"), el("dd", {}, prepared.printer.name),
          el("dt", {}, "Sheets"), el("dd", {}, String(prepared.copies)),
          el("dt", {}, "Cut outlines"), el("dd", {}, String(prepared.cuts)),
          el("dt", {}, "Estimated time"), el("dd", {}, `${Math.ceil(prepared.seconds * prepared.copies / 60)} min`)
        ),
        el("label", {class: "check"}, check,
          prepared.simulated ? "Run an offline simulation." : "Sticker media is loaded and the preview is correct.")
      );
      if (prepared.interiorCuts) {
        details.prepend(el("p", {class: "unverified-note"},
          "Interior cuts are unverified on StickerPix hardware."));
      }
      openDialog(prepared.simulated ? "Confirm simulation" : "Confirm print & cut",
        el("div", {class: "print-review"},
          el("img", {src: prepared.preview, alt: "Sheet to be printed and cut"}), details),
        reviewError,
        el("div", {class: "dialog-actions"},
          el("button", {onclick: () => closeDialog()}, "Cancel"), send)
      );
      send.addEventListener("click", async () => {
        send.disabled = true;
        check.disabled = true;
        try {
          const result = await api("/api/print/start", {token: prepared.token, confirmed: true});
          closeDialog();
          setJob(result.job);
        } catch (error) {
          reviewError.textContent = error.message + " Close this dialog and check the printer before trying again.";
          pollJob();
        }
      });
    } catch (error) {
      errorBox.textContent = error.message;
      next.disabled = false;
    }
  });
}

function setJob(next) {
  const wasActive = !!(job && job.active);
  job = next;
  $("job").hidden = !job;
  if (job) {
    $("job-title").textContent = job.simulated ? "Simulation" : "Print job";
    $("job-progress").value = job.progress;
    $("job-message").textContent = job.message;
    $("job-message").className = job.state === "failed" ? "error-text" : "";
    $("job-alerts").textContent = (job.alerts || []).join("; ");
  }
  $("print").disabled = !!(job && job.active);
  showPrinter();
  clearTimeout(jobTimer);
  if (job && job.active) jobTimer = setTimeout(pollJob, 700);
  else if (wasActive) {
    $("printer-status").className = "muted";
    $("printer-status").textContent = "Check status for updated printer information.";
  }
}
async function pollJob() {
  try {
    const result = await api("/api/job");
    setJob(result.job);
  } catch (error) {
    if (job && job.active) {
      $("job-message").textContent = error.message;
      jobTimer = setTimeout(pollJob, 2000);
    }
  }
}

/* ---------- Browser draft recovery ---------- */

function draftDB(mode, value) {
  if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.crycut) {
    return nativeRequest(mode === "readonly" ? "draft-read" : "draft-write",
      mode === "readonly" ? {} : {draft: value}).then((reply) => {
        if (mode !== "readonly" && reply.saved !== true) {
          throw new Error("The Mac app did not confirm that the drafts were saved.");
        }
        return reply.draft;
      });
  }
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("crycut-editor", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("drafts");
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      try {
        const tx = db.transaction("drafts", mode);
        const store = tx.objectStore("drafts");
        const op = mode === "readonly" ? store.get("current") : store.put(value, "current");
        tx.oncomplete = () => { db.close(); resolve(op.result); };
        tx.onerror = () => { db.close(); reject(tx.error || new Error("Could not access draft storage.")); };
        tx.onabort = () => { db.close(); reject(tx.error || new Error("Draft storage was interrupted.")); };
      } catch (error) {
        db.close();
        reject(error);
      }
    };
  });
}
let draftWarningShown = false;
function scheduleDraft() {
  clearTimeout(draftTimer);
  if (typeof tabsReady === "undefined" || !tabsReady) return;
  draftTimer = setTimeout(() => {
    persistDrafts().then(() => { draftWarningShown = false; }).catch((error) => {
      if (!draftWarningShown) {
        draftWarningShown = true;
        toast("Could not save drafts: " + (error && error.message || String(error)), true);
      }
    });
  }, 500);
}

/* ---------- Events ---------- */

document.querySelectorAll("[data-add]").forEach((button) =>
  button.addEventListener("click", () => addType(button.dataset.add)));
$("undo").onclick = undo;
$("redo").onclick = redo;
$("duplicate").onclick = duplicate;
$("delete").onclick = remove;
$("forward").onclick = () => moveLayer(1);
$("backward").onclick = () => moveLayer(-1);
$("arrange").onclick = arrange;
$("fill").onclick = repeatSelected;
$("show-cuts").onchange = draw;
$("snap").onchange = draw;
$("zoom-in").onclick = () => { fit = false; zoom = Math.min(3, zoom * 1.2); resizeCanvas(); };
$("zoom-out").onclick = () => { fit = false; zoom = Math.max(.3, zoom / 1.2); resizeCanvas(); };
$("zoom-fit").onclick = () => { fit = true; resizeCanvas(); };
window.addEventListener("wheel", (e) => {
  if (!e.ctrlKey && !e.metaKey) return;
  e.preventDefault();
  if (dialog.open || gesture || marquee) return;
  if (!$("workspace").contains(e.target)) return;
  const delta = e.deltaY || 0;
  if (!delta) return;
  const pixels = delta * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? $("workspace").clientHeight : 1);
  const factor = Math.exp(-clamp(pixels, -200, 200) * .0025);
  const next = factor > 1
    ? Math.min(Math.max(3, zoom), zoom * factor)
    : Math.max(Math.min(.3, zoom), zoom * factor);
  if (next === zoom) return;
  const ws = $("workspace");
  const before = canvas.getBoundingClientRect();
  const fx = (e.clientX - before.left) / before.width;
  const fy = (e.clientY - before.top) / before.height;
  fit = false;
  zoom = next;
  resizeCanvas();
  const after = canvas.getBoundingClientRect();
  ws.scrollLeft += after.left + fx * after.width - e.clientX;
  ws.scrollTop += after.top + fy * after.height - e.clientY;
}, {passive: false});
$("import").onclick = () => $("import-file").click();
$("import-file").onchange = async (e) => {
  await importFiles([...e.target.files]);
  e.target.value = "";
};
$("project-file").onchange = async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  await attempt(async () => {
    if (file.size > 75 * 1024 * 1024) throw new Error("Project file is too large.");
    let project;
    try { project = JSON.parse(await readFile(file, true)); }
    catch { throw new Error("This file is not a valid project."); }
    await openProjectTab(project);
  });
};
$("new").onclick = () => attempt(newProjectTab);
$("save").onclick = () => attempt(saveProject);
$("open").onclick = () => attempt(openProjects);
$("export").onclick = exportDialog;
$("print").onclick = () => attempt(printDialog);
$("refresh-status").onclick = refreshStatus;
$("find-printer").onclick = findPrinter;

const workspace = $("workspace");
workspace.addEventListener("dragover", (e) => {
  e.preventDefault(); workspace.classList.add("dragging");
});
workspace.addEventListener("dragleave", () => workspace.classList.remove("dragging"));
workspace.addEventListener("drop", (e) => {
  e.preventDefault();
  workspace.classList.remove("dragging");
  if (e.dataTransfer && e.dataTransfer.files.length) importFiles([...e.dataTransfer.files]);
});
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => e.preventDefault());

document.addEventListener("keydown", (e) => {
  if (dialog.open) return;
  const mod = e.ctrlKey || e.metaKey;
  const key = e.key.toLowerCase();
  if (mod && key === "s") {
    e.preventDefault(); attempt(saveProject); return;
  }
  const editing = e.target.closest("input, textarea, select, [contenteditable=true]");
  if (editing) return;
  if (mod && key === "z") {
    e.preventDefault(); e.shiftKey ? redo() : undo();
  } else if (mod && key === "y") {
    e.preventDefault(); redo();
  } else if (mod && key === "d") {
    e.preventDefault(); duplicate();
  } else if (key === "delete" || key === "backspace") {
    if (current()) { e.preventDefault(); remove(); }
  } else if (mod && key === "a") {
    e.preventDefault();
    setSelection(doc.objects.filter((o) => !o.hidden && !o.locked).map((o) => o.id)); sync();
  } else if (mod && key === "g") {
    e.preventDefault(); attempt(e.shiftKey ? ungroupSelection : groupSelection);
  } else if (key === "escape") {
    setSelection([]); sync();
  } else if (key.startsWith("arrow")) {
    const objects = selectionObjects().filter((o) => !o.locked);
    if (!objects.length) return;
    e.preventDefault();
    const step = e.shiftKey ? 5 : .5;
    let dx = 0, dy = 0;
    if (key === "arrowleft") dx -= step;
    if (key === "arrowright") dx += step;
    if (key === "arrowup") dy -= step;
    if (key === "arrowdown") dy += step;
    translateObjects(objects, dx, dy);
    commit();
  }
});

window.addEventListener("beforeunload", (e) => {
  if (!anyTabDirty()) return;
  let keepDrafts = !!(editorSettings && editorSettings.keepDraftsOnQuit);
  // Read the shared preference synchronously because the Mac app or another
  // browser window may have changed it since this page loaded.
  try {
    const request = new XMLHttpRequest();
    request.open("GET", "/api/settings", false);
    request.setRequestHeader("X-Crycut-Token", token);
    request.send();
    if (request.status === 200) {
      keepDrafts = JSON.parse(request.responseText).settings.keepDraftsOnQuit === true;
    }
  } catch (error) { /* Use the last known preference if the server is unavailable. */ }
  if (keepDrafts &&
      tabsReady && !draftStorageBlocked && !retainedDraftTabs.length &&
      persistedSession === sessionSignature()) return;
  if (tabsReady && !draftStorageBlocked) persistDrafts().catch(() => {});
  e.preventDefault();
  e.returnValue = "";
});
new ResizeObserver(resizeCanvas).observe(workspace);

async function init() {
  baseline = state();
  savedState = state();
  sync();
  resizeCanvas();
  // Deferred scripts execute while the document is interactive.
  if (document.readyState !== "complete") {
    await new Promise((resolve) => document.addEventListener("DOMContentLoaded", resolve, {once: true}));
  }
  await restoreProjectTabs();
  await attempt(async () => { printer = await api("/api/printer"); showPrinter(); });
  await pollJob();
}
init();
