"use strict";

/* ---------- Advanced artwork rendering ---------- */

const designCache = new Map();

function makeCanvas(width, height) {
  const c = document.createElement("canvas");
  c.width = Math.max(1, Math.round(width));
  c.height = Math.max(1, Math.round(height));
  return c;
}

function graphemes(text) {
  if (typeof Intl !== "undefined" && Intl.Segmenter) {
    return [...new Intl.Segmenter(undefined, {granularity: "grapheme"}).segment(text)].map((s) => s.segment);
  }
  return Array.from(text);
}

function trimCanvas(c) {
  const g = c.getContext("2d");
  const {width, height} = c;
  const data = g.getImageData(0, 0, width, height).data;
  let left = width, top = height, right = -1, bottom = -1;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      if (data[(y * width + x) * 4 + 3] > 0) {
        if (x < left) left = x;
        if (x > right) right = x;
        if (y < top) top = y;
        if (y > bottom) bottom = y;
      }
    }
  }
  if (right < 0) return makeCanvas(1, 1);
  const out = makeCanvas(right - left + 1, bottom - top + 1);
  out.getContext("2d").drawImage(c, left, top, out.width, out.height, 0, 0, out.width, out.height);
  return out;
}

function specialText(o) {
  return o.type === "text" && !!(o.monogram || o.curve || o.letterSpacing);
}

const textCache = new Map();
function renderCurvedText(o, chars, spacing, curve) {
  const line = chars.flatMap((items, i) => i ? [{ch: " ", width: 30}, ...items] : items);
  const length = Math.max(1, line.reduce((sum, ch) => sum + ch.width, 0) + Math.max(0, line.length - 1) * spacing);
  const angle = Math.abs(curve) * Math.PI / 180;
  const direction = curve > 0 ? 1 : -1;
  const savedAlign = measureCtx.textAlign, savedBaseline = measureCtx.textBaseline;
  measureCtx.font = font(o);
  measureCtx.textAlign = "center";
  measureCtx.textBaseline = "alphabetic";
  let cursor = 0;
  const placements = line.map((ch) => {
    const m = measureCtx.measureText(ch.ch);
    const center = cursor + ch.width / 2;
    cursor += ch.width + spacing;
    const left = -m.actualBoundingBoxLeft;
    const right = m.actualBoundingBoxRight;
    const top = -m.actualBoundingBoxAscent;
    const bottom = m.actualBoundingBoxDescent;
    return {...ch, theta: (center - length / 2) * angle / length,
      left, right, top, bottom, visible: !!ch.ch.trim() && right > left && bottom > top};
  });
  measureCtx.textAlign = savedAlign;
  measureCtx.textBaseline = savedBaseline;

  const visible = placements.filter((p) => p.visible);
  const pairs = [];
  for (let i = 1; i < visible.length; i++) {
    const a = visible[i - 1], b = visible[i];
    pairs.push({a, b, delta: b.theta - a.theta});
  }
  if (visible.length > 1 && angle > Math.PI) {
    const a = visible[visible.length - 1], b = visible[0];
    pairs.push({a, b, delta: 2 * Math.PI - (a.theta - b.theta)});
  }

  // Keep neighboring letters apart along the inner edge of the curve.
  // Use the font's advance widths so script fonts retain their connections.
  const extentAngle = (p, radius, side) => {
    const half = Math.max(0, p.width / 2 + Math.min(0, spacing) / 2);
    const ink = side > 0 ? p.right : -p.left;
    const horizontal = Math.min(half, Math.max(0, ink));
    let result = 0;
    for (const v of [p.top, p.bottom]) {
      const radial = radius - direction * v;
      if (radial <= 0) return Infinity;
      result = Math.max(result, Math.atan2(horizontal, radial));
    }
    return result;
  };
  const fits = (radius) => {
    for (const p of visible) {
      const inner = direction > 0 ? p.bottom : -p.top;
      if (radius - inner < 20) return false;
    }
    for (const {a, b, delta} of pairs) {
      if (delta <= 0) continue;
      if (extentAngle(a, radius, 1) + extentAngle(b, radius, -1) > delta + 1e-9) return false;
    }
    return true;
  };
  // For upward curves, preserve spacing through the middle of the letters.
  // For downward curves, preserve spacing along their inner, upper edge.
  let reference = 0;
  for (const p of visible) {
    const depth = direction > 0
      ? Math.max(0, p.bottom) + Math.max(0, -p.top) / 2
      : Math.max(0, -p.top);
    reference = Math.max(reference, depth);
  }
  if (spacing < 0) reference *= Math.max(0, 1 + spacing / 20);
  let radius = length / angle + reference;
  if (!fits(radius)) {
    let low = radius, high = Math.max(radius, 200);
    while (!fits(high) && high < 1e8) high *= 2;
    for (let i = 0; i < 40; i++) {
      const mid = (low + high) / 2;
      if (fits(mid)) high = mid; else low = mid;
    }
    radius = high;
  }

  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const p of visible) {
    p.x = radius * Math.sin(p.theta);
    p.y = direction * radius * (1 - Math.cos(p.theta));
    p.rotation = direction * p.theta;
    const cos = Math.cos(p.rotation), sin = Math.sin(p.rotation);
    for (const u of [p.left, p.right]) {
      for (const v of [p.top, p.bottom]) {
        const x = p.x + u * cos - v * sin;
        const y = p.y + u * sin + v * cos;
        minX = Math.min(minX, x); maxX = Math.max(maxX, x);
        minY = Math.min(minY, y); maxY = Math.max(maxY, y);
      }
    }
  }
  if (!visible.length) return makeCanvas(1, 1);
  const width = Math.max(1, maxX - minX), height = Math.max(1, maxY - minY);
  const padding = 4;
  const scale = Math.min(2, 2400 / Math.max(width, height),
    Math.sqrt(6000000 / (width * height)));
  const c = makeCanvas(Math.ceil(width * scale) + padding * 2, Math.ceil(height * scale) + padding * 2);
  const g = c.getContext("2d");
  g.font = font(o); g.fillStyle = o.fill;
  g.textBaseline = "alphabetic"; g.textAlign = "center";
  for (const p of visible) {
    g.save();
    g.translate((p.x - minX) * scale + padding, (p.y - minY) * scale + padding);
    g.scale(scale, scale);
    g.rotate(p.rotation);
    g.fillText(p.ch, 0, 0);
    g.restore();
  }
  return c;
}

// Preserve the proportions of curved text saved by earlier versions.
function migrateCurvedText(project) {
  if (project.curvedTextLayout === 2) return;
  walkObjects(project.objects, (o) => {
    if (o.type !== "text" || !o.curve || o.monogram) return;
    const spacing = o.letterSpacing || 0;
    const curve = o.curve;
    measureCtx.font = font(o);
    const chars = o.text.split("\n").map((line) => graphemes(line).map((ch) => ({
      ch, width: measureCtx.measureText(ch).width
    })));
    let c, g;
    // Use one continuous line for curved text.
    const line = chars.flatMap((items, i) => i ? [{ch: " ", width: 30}, ...items] : items);
    const length = Math.max(1, line.reduce((sum, ch) => sum + ch.width, 0) + Math.max(0, line.length - 1) * spacing);
    const angle = Math.abs(curve) * Math.PI / 180;
    const radius = length / angle;
    // Limit canvas dimensions for very shallow curves by drawing into a
    // coordinate system centered on the top of the arc.
    const direction = curve > 0 ? 1 : -1;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    const placements = [];
    let cursor = 0;
    for (const ch of line) {
      const center = cursor + ch.width / 2;
      const theta = (center - length / 2) / radius;
      const x = radius * Math.sin(theta);
      const y = direction * radius * (1 - Math.cos(theta));
      placements.push({...ch, x, y, rotation: direction * theta});
      minX = Math.min(minX, x); maxX = Math.max(maxX, x);
      minY = Math.min(minY, y); maxY = Math.max(maxY, y);
      cursor += ch.width + spacing;
    }
    c = makeCanvas(maxX - minX + 400, maxY - minY + 400);
    g = c.getContext("2d");
    g.font = font(o); g.fillStyle = o.fill;
    g.textBaseline = "alphabetic"; g.textAlign = "center";
    for (const p of placements) {
      g.save();
      g.translate(p.x - minX + 200, p.y - minY + 200);
      g.rotate(p.rotation);
      g.fillText(p.ch, 0, 0);
      g.restore();
    }
    const before = trimCanvas(c);
    const after = renderSpecialText(o);
    const oldRatio = before.width / before.height;
    const newRatio = after.width / after.height;
    let w = o.w, h = o.h * oldRatio / newRatio;
    if (h > o.h) {
      w *= o.h / h;
      h = o.h;
    }
    o.w = clamp(round(w, 3), .5, 500);
    o.h = clamp(round(h, 3), .5, 500);
  });
}

function monogramLetter(o, letter) {
  const size = 300;
  const probe = makeCanvas(1, 1).getContext("2d");
  probe.font = font(o, size);
  probe.textAlign = "left";
  probe.textBaseline = "alphabetic";
  const m = probe.measureText(letter);
  const left = m.actualBoundingBoxLeft || 0;
  const right = m.actualBoundingBoxRight || m.width;
  const ascent = m.actualBoundingBoxAscent || size;
  const descent = m.actualBoundingBoxDescent || 0;
  const thickness = 4;
  const padding = thickness + 4;
  const c = makeCanvas(Math.ceil(left + right + padding * 2), Math.ceil(ascent + descent + padding * 2));
  const g = c.getContext("2d");
  g.font = probe.font;
  g.textAlign = "left";
  g.textBaseline = "alphabetic";
  g.fillStyle = "#000";
  const x = left + padding, y = ascent + padding;
  // Thicken the strokes slightly so the letters fill more of the monogram.
  for (let i = 0; i < 12; i++) {
    const angle = i * Math.PI / 6;
    g.fillText(letter, x + Math.cos(angle) * thickness, y + Math.sin(angle) * thickness);
  }
  g.fillText(letter, x, y);
  return trimCanvas(c);
}

function renderMonogram(o) {
  const size = 800, center = size / 2;
  const c = makeCanvas(size, size), g = c.getContext("2d");
  const style = o.monogram.style;
  const framed = ["circle", "diamond", "square"].includes(style);
  const letters = graphemes(o.text.trim().toUpperCase()).filter((letter) => letter.trim());
  const glyphs = letters.map((letter) => monogramLetter(o, letter));

  const sourceSize = 800;
  const source = makeCanvas(sourceSize, sourceSize), s = source.getContext("2d");
  const gap = 14;
  if (glyphs.length && style === "stacked") {
    const height = (sourceSize - gap * (glyphs.length - 1)) / glyphs.length;
    glyphs.forEach((glyph, i) => s.drawImage(glyph, 0, i * (height + gap), sourceSize, height));
  } else if (glyphs.length) {
    const classic = style === "classic" && glyphs.length === 3;
    const weights = glyphs.map((glyph, i) => {
      if (classic) return i === 1 ? 1.35 : 1;
      let weight = Math.pow(clamp(glyph.width / glyph.height, .3, 1.8), .55);
      if (glyphs.length > 1 && (style === "circle" || style === "diamond") &&
          (i === 0 || i === glyphs.length - 1)) weight *= 1.15;
      return weight;
    });
    const total = weights.reduce((sum, weight) => sum + weight, 0);
    const available = sourceSize - gap * (glyphs.length - 1);
    let x = 0;
    glyphs.forEach((glyph, i) => {
      const width = available * weights[i] / total;
      const height = classic && i !== 1 ? sourceSize * .84 : sourceSize;
      s.drawImage(glyph, x, (sourceSize - height) / 2, width, height);
      x += width + gap;
    });
  }

  let left = 12, right = 788, top = 12, bottom = 788;
  let column = () => [top, bottom];
  const innerPath = () => {
    g.beginPath();
    if (style === "circle") g.arc(center, center, 352, 0, Math.PI * 2);
    else if (style === "diamond") {
      g.moveTo(center, 48); g.lineTo(752, center); g.lineTo(center, 752); g.lineTo(48, center); g.closePath();
    } else if (style === "square") g.roundRect(48, 48, 704, 704, 52);
    else g.rect(12, 12, 776, 776);
  };
  if (style === "circle") {
    left = top = 48; right = bottom = 752;
    column = (x) => {
      const dx = x - center;
      const half = Math.sqrt(Math.max(0, 352 * 352 - dx * dx));
      return [center - half, center + half];
    };
  } else if (style === "diamond") {
    left = top = 48; right = bottom = 752;
    column = (x) => {
      const half = Math.max(0, 352 - Math.abs(x - center));
      return [center - half, center + half];
    };
  } else if (style === "square") {
    left = top = 48; right = bottom = 752;
    column = (x) => {
      const radius = 52;
      const dx = x < left + radius ? left + radius - x : x > right - radius ? x - (right - radius) : 0;
      const inset = dx > 0 ? radius - Math.sqrt(Math.max(0, radius * radius - dx * dx)) : 0;
      return [top + inset, bottom - inset];
    };
  }

  const src = s.getImageData(0, 0, sourceSize, sourceSize).data;
  const layer = makeCanvas(size, size), l = layer.getContext("2d");
  const output = l.createImageData(size, size);
  const dst = output.data;
  const paint = makeCanvas(1, 1).getContext("2d");
  paint.fillStyle = o.fill;
  paint.fillRect(0, 0, 1, 1);
  const rgba = paint.getImageData(0, 0, 1, 1).data;

  for (let x = left; x < right; x++) {
    const px = x + .5;
    const [upper, lower] = column(px);
    if (lower <= upper) continue;
    const sx = clamp((px - left) / (right - left), 0, 1) * sourceSize - .5;
    const x0 = clamp(Math.floor(sx), 0, sourceSize - 1);
    const x1 = Math.min(sourceSize - 1, x0 + 1);
    const fx = clamp(sx - x0, 0, 1);
    for (let y = Math.max(0, Math.floor(upper)); y < Math.min(size, Math.ceil(lower)); y++) {
      const py = y + .5;
      if (py < upper || py > lower) continue;
      const sy = clamp((py - upper) / (lower - upper), 0, 1) * sourceSize - .5;
      const y0 = clamp(Math.floor(sy), 0, sourceSize - 1);
      const y1 = Math.min(sourceSize - 1, y0 + 1);
      const fy = clamp(sy - y0, 0, 1);
      const a = src[(y0 * sourceSize + x0) * 4 + 3] * (1 - fx) + src[(y0 * sourceSize + x1) * 4 + 3] * fx;
      const b = src[(y1 * sourceSize + x0) * 4 + 3] * (1 - fx) + src[(y1 * sourceSize + x1) * 4 + 3] * fx;
      const alpha = a * (1 - fy) + b * fy;
      if (!alpha) continue;
      const i = (y * size + x) * 4;
      dst[i] = rgba[0]; dst[i + 1] = rgba[1]; dst[i + 2] = rgba[2];
      dst[i + 3] = alpha * rgba[3] / 255;
    }
  }
  l.putImageData(output, 0, 0);
  g.save();
  innerPath();
  g.clip();
  g.drawImage(layer, 0, 0);
  g.restore();

  if (framed) {
    g.strokeStyle = o.monogram.accent;
    g.lineWidth = 18;
    g.lineJoin = "round";
    g.beginPath();
    if (style === "circle") g.arc(center, center, 370, 0, Math.PI * 2);
    else if (style === "diamond") {
      g.moveTo(center, 20); g.lineTo(780, center); g.lineTo(center, 780); g.lineTo(20, center); g.closePath();
    } else g.roundRect(30, 30, 740, 740, 70);
    g.stroke();
  }
  return trimCanvas(c);
}

function renderSpecialText(o) {
  const key = JSON.stringify([o.text, o.font, o.bold, o.italic, o.align, o.fill, o.curve, o.letterSpacing, o.monogram]);
  if (textCache.has(key)) return textCache.get(key);
  let result;
  if (o.monogram) {
    result = renderMonogram(o);
  } else {
    const spacing = o.letterSpacing || 0;
    const lines = o.text.split("\n");
    measureCtx.font = font(o);
    const chars = lines.map((line) => graphemes(line).map((ch) => ({
      ch, width: measureCtx.measureText(ch).width
    })));
    const widths = chars.map((line) => Math.max(1,
      line.reduce((sum, ch) => sum + ch.width, 0) + Math.max(0, line.length - 1) * spacing));
    const curve = o.curve || 0;
    let c, g;
    if (!curve) {
      const width = Math.max(...widths);
      c = makeCanvas(width + 300, lines.length * 120 + 300);
      g = c.getContext("2d");
      g.font = font(o); g.fillStyle = o.fill; g.textBaseline = "alphabetic"; g.textAlign = "left";
      chars.forEach((line, row) => {
        let x = 150 + (o.align === "left" ? 0 : o.align === "right" ? width - widths[row] : (width - widths[row]) / 2);
        for (const ch of line) {
          g.fillText(ch.ch, x, 200 + row * 120);
          x += ch.width + spacing;
        }
      });
    } else {
      // Use one continuous line for curved text.
      c = renderCurvedText(o, chars, spacing, curve);
    }
    result = trimCanvas(c);
  }
  if (textCache.size > 60) textCache.delete(textCache.keys().next().value);
  textCache.set(key, result);
  return result;
}

function patternCanvas(fill, background, width, height, pixelsPerMM) {
  const c = makeCanvas(width, height), g = c.getContext("2d");
  g.fillStyle = background;
  g.fillRect(0, 0, c.width, c.height);
  const size = Math.max(2, (fill.scale || 4) * pixelsPerMM);
  const tile = makeCanvas(Math.ceil(size), Math.ceil(size));
  const t = tile.getContext("2d"), s = tile.width;
  t.fillStyle = fill.color; t.strokeStyle = fill.color;
  switch (fill.pattern) {
    case "stripes":
      t.fillRect(0, 0, s / 2, s); break;
    case "diagonal":
      t.lineWidth = s / 3;
      t.beginPath();
      for (const offset of [-s, 0, s]) {
        t.moveTo(offset, s); t.lineTo(offset + s, 0);
      }
      t.stroke(); break;
    case "dots":
      t.beginPath(); t.arc(s / 2, s / 2, s / 4, 0, Math.PI * 2); t.fill(); break;
    case "checker":
      t.fillRect(0, 0, s / 2, s / 2); t.fillRect(s / 2, s / 2, s / 2, s / 2); break;
    case "grid":
      t.fillRect(0, 0, Math.max(1, s / 8), s);
      t.fillRect(0, 0, s, Math.max(1, s / 8)); break;
    case "hearts":
      t.beginPath();
      t.moveTo(s * .5, s * .82);
      t.bezierCurveTo(s * .05, s * .5, s * .2, s * .1, s * .5, s * .32);
      t.bezierCurveTo(s * .8, s * .1, s * .95, s * .5, s * .5, s * .82);
      t.fill(); break;
  }
  g.fillStyle = g.createPattern(tile, "repeat");
  g.fillRect(0, 0, c.width, c.height);
  return c;
}

function fillCanvas(o, width, height, pixelsPerMM) {
  const fill = o.fillStyle;
  if (fill.type === "pattern") return patternCanvas(fill, o.fill, width, height, pixelsPerMM);
  const c = makeCanvas(width, height), g = c.getContext("2d");
  g.fillStyle = o.fill; g.fillRect(0, 0, c.width, c.height);
  const entry = images.get(fill.asset);
  if (entry) {
    const asset = assetPool.get(fill.asset);
    const iw = asset.width, ih = asset.height;
    const scale = Math.max(c.width / iw, c.height / ih) * (fill.scale || 1);
    const w = iw * scale, h = ih * scale;
    const x = (c.width - w) / 2 + (fill.x || 0) / 100 * c.width;
    const y = (c.height - h) / 2 + (fill.y || 0) / 100 * c.height;
    g.drawImage(entry.image, x, y, w, h);
  }
  return c;
}

function warpCanvas(source, warp) {
  const amount = (warp.amount || 0) / 100;
  if (!amount) return source;
  const w = source.width, h = source.height;
  const input = source.getContext("2d").getImageData(0, 0, w, h);
  const out = makeCanvas(w, h), g = out.getContext("2d");
  const output = g.createImageData(w, h);
  const src = input.data, dst = output.data;
  const a = amount;
  for (let y = 0; y < h; y++) {
    const v = (y + .5) / h * 2 - 1;
    for (let x = 0; x < w; x++) {
      const u = (x + .5) / w * 2 - 1;
      let su = u, sv = v;
      switch (warp.type) {
        case "arc": {
          const bend = .35 * Math.abs(a);
          sv = (v + .0) / (1 - bend);
          sv += Math.sign(a) * bend / (1 - bend) * (1 - 2 * u * u);
          break;
        }
        case "wave":
          sv = v / (1 - .3 * Math.abs(a)) - Math.sin(u * Math.PI) * .3 * a / (1 - .3 * Math.abs(a));
          break;
        case "flag":
          sv = v / (1 - .3 * Math.abs(a)) - Math.sin((u + 1) * Math.PI) * .3 * a / (1 - .3 * Math.abs(a));
          su = u / (1 + .12 * a * Math.cos(v * Math.PI));
          break;
        case "bulge": {
          const r2 = Math.min(1, u * u + v * v);
          const factor = 1 - .45 * a * (1 - r2);
          su = u * factor; sv = v * factor;
          break;
        }
        case "pinch": {
          const factor = 1 + .65 * a * (1 - Math.abs(v));
          su = u * Math.max(.15, factor);
          break;
        }
        case "twist": {
          const r = Math.sqrt(u * u + v * v);
          const angle = a * Math.PI * Math.max(0, 1 - r);
          su = u * Math.cos(angle) - v * Math.sin(angle);
          sv = u * Math.sin(angle) + v * Math.cos(angle);
          break;
        }
        case "perspective": {
          const t = (v + 1) / 2;
          const factor = a >= 0 ? (1 - .7 * a) + .7 * a * t : 1 + .7 * a * t;
          su = u / Math.max(.15, factor);
          break;
        }
      }
      if (su < -1 || su > 1 || sv < -1 || sv > 1) continue;
      const fx = clamp((su + 1) / 2 * w - .5, 0, w - 1);
      const fy = clamp((sv + 1) / 2 * h - .5, 0, h - 1);
      const x0 = Math.floor(fx), y0 = Math.floor(fy);
      const x1 = Math.min(w - 1, x0 + 1), y1 = Math.min(h - 1, y0 + 1);
      const tx = fx - x0, ty = fy - y0;
      const i00 = (y0 * w + x0) * 4, i10 = (y0 * w + x1) * 4;
      const i01 = (y1 * w + x0) * 4, i11 = (y1 * w + x1) * 4;
      const w00 = (1 - tx) * (1 - ty), w10 = tx * (1 - ty);
      const w01 = (1 - tx) * ty, w11 = tx * ty;
      const alpha = src[i00 + 3] * w00 + src[i10 + 3] * w10 + src[i01 + 3] * w01 + src[i11 + 3] * w11;
      const target = (y * w + x) * 4;
      if (alpha > 0) {
        for (let k = 0; k < 3; k++) {
          dst[target + k] = (
            src[i00 + k] * src[i00 + 3] * w00 +
            src[i10 + k] * src[i10 + 3] * w10 +
            src[i01 + k] * src[i01 + 3] * w01 +
            src[i11 + k] * src[i11 + 3] * w11
          ) / alpha;
        }
      }
      dst[target + 3] = alpha;
    }
  }
  g.putImageData(output, 0, 0);
  return out;
}

function advancedArtwork(o) {
  return !!(o.crop || o.warp || o.fillStyle || specialText(o));
}

function drawBaseArtwork(c, o) {
  if (o.type === "image") {
    const source = imageSource(o);
    if (!source) return;
    if (o.crop) {
      const sw = source.naturalWidth || source.width, sh = source.naturalHeight || source.height;
      const cr = o.crop;
      c.save();
      if (cr.shape) {
        cropShapePath(c, cr.shape, -o.w / 2, -o.h / 2, o.w, o.h);
        c.clip();
      }
      c.drawImage(source,
        sw * cr.left, sh * cr.top,
        sw * (1 - cr.left - cr.right), sh * (1 - cr.top - cr.bottom),
        -o.w / 2, -o.h / 2, o.w, o.h);
      c.restore();
    } else c.drawImage(source, -o.w / 2, -o.h / 2, o.w, o.h);
  } else if (o.type === "text") {
    if (specialText(o)) {
      c.drawImage(renderSpecialText(o), -o.w / 2, -o.h / 2, o.w, o.h);
      return;
    }
    const t = textLayout(o);
    c.save();
    c.scale(o.w / t.width, o.h / t.height);
    c.translate(-t.left - t.width / 2, -t.top - t.height / 2);
    c.font = font(o);
    c.textBaseline = "alphabetic";
    c.textAlign = "left";
    c.fillStyle = o.fill;
    t.lines.forEach((line, i) => c.fillText(line, t.positions[i], i * 120));
    c.restore();
  } else {
    shapePath(c, o);
    c.fillStyle = o.fill;
    c.fill();
    if (o.strokeWidth > 0) {
      c.strokeStyle = o.stroke;
      c.lineWidth = o.strokeWidth;
      c.lineJoin = "round";
      c.stroke();
    }
  }
}

function renderAdvanced(o, requestedScale) {
  // Quantize resolution to avoid rebuilding caches during small zoom changes.
  let scale = requestedScale > 12 ? 16 : requestedScale > 6 ? 12 : 6;
  const limit = o.warp ? 1400 : 2400;
  scale = Math.min(scale, limit / Math.max(o.w, o.h));
  const width = Math.max(1, Math.round(o.w * scale));
  const height = Math.max(1, Math.round(o.h * scale));
  const key = JSON.stringify([
    o.type, o.asset, o.mask, o.effect, o.removeWhite, o.w, o.h, o.fill, o.stroke,
    o.strokeWidth, o.radius, o.text, o.font, o.bold, o.italic, o.align,
    o.crop, o.warp, o.fillStyle, o.curve, o.letterSpacing, o.monogram, width, height
  ]);
  if (designCache.has(key)) {
    const cached = designCache.get(key);
    designCache.delete(key); designCache.set(key, cached);
    return cached;
  }
  let c = makeCanvas(width, height);
  const g = c.getContext("2d");
  g.setTransform(width / o.w, 0, 0, height / o.h, width / 2, height / 2);
  if (o.fillStyle) {
    const fill = fillCanvas(o, width, height, scale);
    if (o.type === "text") {
      drawBaseArtwork(g, o);
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.globalCompositeOperation = "source-in";
      g.drawImage(fill, 0, 0);
    } else {
      g.save();
      shapePath(g, o); g.clip();
      g.drawImage(fill, -o.w / 2, -o.h / 2, o.w, o.h);
      g.restore();
      if (o.strokeWidth > 0) {
        shapePath(g, o);
        g.strokeStyle = o.stroke; g.lineWidth = o.strokeWidth; g.lineJoin = "round"; g.stroke();
      }
    }
  } else drawBaseArtwork(g, o);
  if (o.warp) c = warpCanvas(c, o.warp);
  designCache.set(key, c);
  let pixels = 0;
  for (const value of designCache.values()) pixels += value.width * value.height;
  while (designCache.size > 1 && (designCache.size > 80 || pixels > 24000000)) {
    const first = designCache.keys().next().value;
    const value = designCache.get(first);
    pixels -= value.width * value.height;
    designCache.delete(first);
  }
  return c;
}
