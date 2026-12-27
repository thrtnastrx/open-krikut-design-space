"use strict";

/* ---------- Multiple selection and groups ---------- */

function selectionObjects() {
  if (!selected) return [];
  if (multiSelection.includes(selected)) {
    return doc.objects.filter((o) => multiSelection.includes(o.id));
  }
  const o = current();
  return o ? [o] : [];
}

function setSelection(ids) {
  const unique = [...new Set(ids)].filter((id) => doc.objects.some((o) => o.id === id));
  multiSelection = unique;
  selected = unique.length ? unique[unique.length - 1] : null;
}

function isSelected(id) {
  return selectionObjects().some((o) => o.id === id);
}

function groupMembers(o, individual = false) {
  if (!o) return [];
  if (individual || !o.groups || !o.groups.length) return [o];
  const outer = o.groups[0];
  return doc.objects.filter((item) => item.groups && item.groups[0] === outer && !item.hidden);
}

function objectBounds(objects) {
  let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
  for (const o of objects) {
    const e = layoutExtent(o);
    const x = o.x + e.dx, y = o.y + e.dy;
    left = Math.min(left, x - e.w / 2);
    right = Math.max(right, x + e.w / 2);
    top = Math.min(top, y - e.h / 2);
    bottom = Math.max(bottom, y + e.h / 2);
  }
  return {left, top, right, bottom, x: (left + right) / 2, y: (top + bottom) / 2,
    w: right - left, h: bottom - top};
}

function toggleSelection(o, individual = false) {
  const ids = selectionObjects().map((item) => item.id);
  const members = groupMembers(o, individual).map((item) => item.id);
  if (members.every((id) => ids.includes(id))) {
    setSelection(ids.filter((id) => !members.includes(id)));
  } else {
    setSelection([...ids, ...members]);
  }
}

function cloneObjects(objects, dx = 0, dy = 0) {
  const groups = new Map();
  return objects.map((o) => {
    const copy = structuredClone(o);
    copy.id = uid();
    copy.x = clamp(o.x + dx, -500, 500);
    copy.y = clamp(o.y + dy, -500, 500);
    if (copy.groups) {
      copy.groups = copy.groups.map((g) => {
        if (!groups.has(g)) groups.set(g, uid());
        return groups.get(g);
      });
    }
    return copy;
  });
}

function groupSelection() {
  const objects = selectionObjects();
  if (objects.length < 2) throw new Error("Select at least two objects to group.");
  if (objects.some((o) => o.locked)) throw new Error("Unlock the selected objects before grouping.");
  if (objects.some((o) => (o.groups || []).length >= 20)) throw new Error("Too many nested groups.");
  const id = uid();
  for (const o of objects) o.groups = [id, ...(o.groups || [])];
  setSelection(objects.map((o) => o.id));
  commit();
}

function ungroupSelection() {
  const objects = selectionObjects();
  const outer = new Set(objects.filter((o) => o.groups && o.groups.length).map((o) => o.groups[0]));
  if (!outer.size) throw new Error("Select a group to ungroup.");
  const members = doc.objects.filter((o) => o.groups && outer.has(o.groups[0]));
  if (members.some((o) => o.locked)) throw new Error("Unlock the group before ungrouping.");
  for (const o of members) {
    o.groups = o.groups.slice(1);
    if (!o.groups.length) delete o.groups;
  }
  setSelection(objects.map((o) => o.id));
  commit();
}

/* Groups move as one unit during alignment and automatic arrangement. */
function selectionUnits(objects) {
  const units = [];
  const seen = new Set();
  for (const o of objects) {
    if (seen.has(o.id)) continue;
    const group = o.groups && o.groups[0];
    const members = group ? objects.filter((item) => item.groups && item.groups[0] === group) : [o];
    members.forEach((item) => seen.add(item.id));
    units.push(members);
  }
  return units;
}

function translateObjects(objects, dx, dy) {
  for (const o of objects) {
    o.x = clamp(round(o.x + dx, 3), -500, 500);
    o.y = clamp(round(o.y + dy, 3), -500, 500);
  }
}

function alignSelection(mode, toSheet = false) {
  const objects = selectionObjects().filter((o) => !o.hidden);
  if (!objects.length) throw new Error("Select objects to align.");
  if (objects.some((o) => o.locked)) throw new Error("Unlock the selected objects before aligning.");
  let units = selectionUnits(objects);
  const sheet = toSheet || units.length === 1;
  const bounds = sheet ? {left: 0, top: 0, right: W, bottom: H, x: W / 2, y: H / 2} : objectBounds(objects);
  if (mode === "horizontal" || mode === "vertical") {
    if (units.length < 3) throw new Error("Select at least three objects or groups to distribute.");
    const horizontal = mode === "horizontal";
    units.sort((a, b) => {
      const p = objectBounds(a), q = objectBounds(b);
      return horizontal ? p.left - q.left : p.top - q.top;
    });
    const boxes = units.map(objectBounds);
    const start = horizontal ? boxes[0].left : boxes[0].top;
    const end = Math.max(...boxes.map((b) => horizontal ? b.right : b.bottom));
    const total = boxes.reduce((sum, b) => sum + (horizontal ? b.w : b.h), 0);
    const gap = (end - start - total) / (units.length - 1);
    let cursor = start;
    units.forEach((unit, i) => {
      const b = boxes[i];
      const delta = cursor - (horizontal ? b.left : b.top);
      translateObjects(unit, horizontal ? delta : 0, horizontal ? 0 : delta);
      cursor += (horizontal ? b.w : b.h) + gap;
    });
  } else {
    for (const unit of units) {
      const b = objectBounds(unit);
      let dx = 0, dy = 0;
      if (mode === "left") dx = bounds.left - b.left;
      if (mode === "center") dx = bounds.x - b.x;
      if (mode === "right") dx = bounds.right - b.right;
      if (mode === "top") dy = bounds.top - b.top;
      if (mode === "middle") dy = bounds.y - b.y;
      if (mode === "bottom") dy = bounds.bottom - b.bottom;
      translateObjects(unit, dx, dy);
    }
  }
  commit();
}

function flipSelection(horizontal) {
  const objects = selectionObjects().filter((o) => !o.hidden);
  if (!objects.length) throw new Error("Select an object to flip.");
  if (objects.some((o) => o.locked)) throw new Error("Unlock the selected objects before flipping.");
  const b = objectBounds(objects);
  for (const o of objects) {
    if (horizontal) {
      o.x = clamp(round(2 * b.x - o.x, 3), -500, 500);
      o.flipX = !o.flipX;
    } else {
      o.y = clamp(round(2 * b.y - o.y, 3), -500, 500);
      o.flipY = !o.flipY;
    }
    o.rotation = normalizeAngle(-o.rotation);
  }
  commit();
}

function arrangeDialog() {
  const objects = selectionObjects();
  if (!objects.length) throw new Error("Select one or more objects first.");
  const sheet = el("input", {type: "checkbox", id: "align-sheet"});
  const grid = el("div", {class: "design-grid"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  const run = (action) => {
    try { action(); error.textContent = ""; }
    catch (e) { error.textContent = e.message; }
  };
  for (const [mode, label] of [
    ["left", "Align left"], ["center", "Align center"], ["right", "Align right"],
    ["top", "Align top"], ["middle", "Align middle"], ["bottom", "Align bottom"],
    ["horizontal", "Distribute horizontally"], ["vertical", "Distribute vertically"]
  ]) {
    grid.append(el("button", {id: "align-" + mode, onclick: () => run(() => alignSelection(mode, sheet.checked))}, label));
  }
  grid.append(
    el("button", {id: "flip-horizontal", onclick: () => run(() => flipSelection(true))}, "Flip horizontally"),
    el("button", {id: "flip-vertical", onclick: () => run(() => flipSelection(false))}, "Flip vertically")
  );
  openDialog("Arrange selection",
    el("label", {class: "check"}, sheet, "Align to the sheet"),
    grid, error,
    el("div", {class: "dialog-actions"}, el("button", {class: "primary", onclick: () => closeDialog()}, "Done"))
  );
}

/* ---------- Multi-selection pointer gestures ---------- */

let marquee = null;

function beginDesignGesture(e, p) {
  const additive = e.shiftKey || e.metaKey || e.ctrlKey;
  const objects = selectionObjects();
  const multiple = objects.length > 1;
  let handle = null;
  if (!additive) {
    handle = multiple ? hitHandle(selectionFrame(objects), p) : hitHandle(current(), p);
  }
  const hit = handle ? null : hitObject(p);
  if (!handle && !hit) {
    marquee = {start: p, end: p, base: additive ? objects.map((o) => o.id) : [], pointerId: e.pointerId};
    if (!additive) setSelection([]);
    canvas.setPointerCapture(e.pointerId);
    sync();
    return true;
  }
  if (additive && hit) {
    toggleSelection(hit, e.altKey);
    sync();
    return true;
  }
  if (!handle && hit) {
    const members = groupMembers(hit, e.altKey);
    if (e.altKey || !isSelected(hit.id)) setSelection(members.map((o) => o.id));
  }
  const chosen = selectionObjects();
  if (chosen.length <= 1 && !handle) {
    const o = chosen[0];
    if (o && !o.locked) {
      gesture = {mode: "move", start: p, original: {...o}, id: o.id, pointerId: e.pointerId};
      canvas.setPointerCapture(e.pointerId);
    }
    sync();
    return true;
  }
  if (chosen.length <= 1 && handle) return false;
  const movable = chosen.filter((o) => !o.locked && !o.hidden);
  if (movable.length) {
    gesture = {
      mode: "multi", action: handle ? handle.mode : "move",
      corner: handle && handle.corner, start: p,
      frame: selectionFrame(chosen),
      originals: movable.map((o) => ({...o})),
      id: movable[0].id, original: {...movable[0]}, pointerId: e.pointerId
    };
    canvas.setPointerCapture(e.pointerId);
  }
  sync();
  return true;
}

function selectionFrame(objects) {
  const b = objectBounds(objects);
  return {x: b.x, y: b.y, w: Math.max(.5, b.w), h: Math.max(.5, b.h),
    rotation: 0, hidden: false, locked: objects.every((o) => o.locked),
    curvedSelection: objects.some((o) => hasCurvedSelection(o))};
}

function moveDesignGesture(e, p) {
  if (marquee) {
    if (e.pointerId === marquee.pointerId) { marquee.end = p; draw(); }
    return true;
  }
  if (!gesture || gesture.mode !== "multi") return false;
  if (e.pointerId !== gesture.pointerId) return true;
  const g = gesture, f = g.frame;
  let transform;
  if (g.action === "move") {
    let dx = p.x - g.start.x, dy = p.y - g.start.y;
    if ($("snap").checked) {
      dx = snap(f.x + dx) - f.x;
      dy = snap(f.y + dy) - f.y;
    }
    transform = (o) => ({x: o.x + dx, y: o.y + dy});
  } else if (g.action === "rotate") {
    let angle = Math.atan2(p.y - f.y, p.x - f.x) * 180 / Math.PI + 90;
    if (e.shiftKey) angle = Math.round(angle / 15) * 15;
    transform = (o) => {
      const q = rotatePoint(o.x - f.x, o.y - f.y, angle);
      return {x: f.x + q.x, y: f.y + q.y, rotation: normalizeAngle(o.rotation + angle)};
    };
  } else {
    const {sx, sy} = g.corner;
    const anchor = {x: f.x - sx * f.w / 2, y: f.y - sy * f.h / 2};
    const vx = sx * f.w, vy = sy * f.h;
    let end = p;
    if (f.curvedSelection) {
      end = {
        x: f.x + sx * f.w / 2 + p.x - g.start.x,
        y: f.y + sy * f.h / 2 + p.y - g.start.y
      };
    }
    let scale = ((end.x - anchor.x) * vx + (end.y - anchor.y) * vy) / (vx * vx + vy * vy);
    const minimum = Math.max(...g.originals.map((o) => Math.max(.5 / o.w, .5 / o.h)));
    const maximum = Math.min(...g.originals.map((o) => Math.min(500 / o.w, 500 / o.h)));
    scale = clamp(scale, minimum, maximum);
    transform = (o) => ({
      x: anchor.x + (o.x - anchor.x) * scale,
      y: anchor.y + (o.y - anchor.y) * scale,
      w: o.w * scale, h: o.h * scale
    });
  }
  for (const original of g.originals) {
    const o = doc.objects.find((item) => item.id === original.id);
    if (!o) continue;
    const next = transform(original);
    o.x = clamp(round(next.x, 3), -500, 500);
    o.y = clamp(round(next.y, 3), -500, 500);
    for (const key of ["w", "h", "rotation"]) if (key in next) o[key] = round(next[key], 3);
  }
  draw();
  return true;
}

function finishMarquee(e) {
  if (!marquee || (e && e.pointerId !== marquee.pointerId)) return;
  const m = marquee;
  marquee = null;
  const left = Math.min(m.start.x, m.end.x), right = Math.max(m.start.x, m.end.x);
  const top = Math.min(m.start.y, m.end.y), bottom = Math.max(m.start.y, m.end.y);
  if (right - left > .3 || bottom - top > .3) {
    const ids = [...m.base];
    for (const o of doc.objects) {
      if (o.hidden || o.locked) continue;
      const b = objectBounds([o]);
      if (b.right >= left && b.left <= right && b.bottom >= top && b.top <= bottom) {
        ids.push(...groupMembers(o).map((item) => item.id));
      }
    }
    setSelection(ids);
  }
  sync();
}

function drawDesignSelection(scale, dpr) {
  const objects = selectionObjects().filter((o) => !o.hidden);
  const px = dpr / scale;
  ctx.save();
  ctx.strokeStyle = "#087f78";
  ctx.fillStyle = "#ffffff";
  ctx.lineWidth = 1.3 * px;
  if (objects.length > 1) {
    ctx.setLineDash([4 * px, 3 * px]);
    for (const o of objects) {
      const h = handles(o);
      ctx.beginPath();
      h.corners.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y));
      ctx.closePath(); ctx.stroke();
    }
    ctx.setLineDash([]);
    const f = selectionFrame(objects), h = handles(f);
    ctx.beginPath();
    h.corners.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y));
    ctx.closePath(); ctx.stroke();
    if (!f.locked) {
      ctx.beginPath(); ctx.moveTo(f.x, f.y - f.h / 2 - h.pad); ctx.lineTo(h.rotate.x, h.rotate.y); ctx.stroke();
      for (const p of h.corners) {
        ctx.fillRect(p.x - 4.5 * px, p.y - 4.5 * px, 9 * px, 9 * px);
        ctx.strokeRect(p.x - 4.5 * px, p.y - 4.5 * px, 9 * px, 9 * px);
      }
      ctx.beginPath(); ctx.arc(h.rotate.x, h.rotate.y, 5.5 * px, 0, Math.PI * 2);
      ctx.fill(); ctx.stroke();
    }
  }
  if (marquee) {
    ctx.fillStyle = "#087f7822";
    const x = Math.min(marquee.start.x, marquee.end.x), y = Math.min(marquee.start.y, marquee.end.y);
    const w = Math.abs(marquee.end.x - marquee.start.x), h = Math.abs(marquee.end.y - marquee.start.y);
    ctx.fillRect(x, y, w, h); ctx.strokeRect(x, y, w, h);
  }
  ctx.restore();
}

/* ---------- Group-aware automatic arrangement ---------- */

function packUnits(fixed, movable) {
  const units = selectionUnits(movable);
  const proxies = units.map((unit, i) => {
    if (unit.length === 1) return unit[0];
    const b = objectBounds(unit);
    return {id: `unit-${i}`, type: "rect", x: b.x, y: b.y, w: b.w, h: b.h, rotation: 0};
  });
  const placed = pack(fixed, proxies);
  if (!placed) return null;
  const result = new Map();
  units.forEach((unit, i) => {
    const proxy = proxies[i], p = placed.get(proxy.id);
    for (const o of unit) {
      result.set(o.id, unit.length === 1 ? p : {
        x: clamp(round(o.x + p.x - proxy.x, 3), -500, 500),
        y: clamp(round(o.y + p.y - proxy.y, 3), -500, 500)
      });
    }
  });
  return result;
}
