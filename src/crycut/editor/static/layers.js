"use strict";

/* ---------- Drag-and-drop layer ordering ---------- */

(() => {
  const list = $("layers");
  const section = list.closest(".layers-section");
  const panel = list.closest(".panel");
  let drag = null;
  let suppressClick = false;

  const outerGroup = (o) => (o.groups && o.groups[0]) || null;

  function movingLayers(item, individual) {
    if (individual) return [item];
    const chosen = selectionObjects();
    let ids;
    if (chosen.some((o) => o.id === item.id)) {
      ids = new Set(chosen.map((o) => o.id));
      // Include hidden members when the rest of their group is selected.
      for (const group of new Set(chosen.map(outerGroup).filter(Boolean))) {
        const members = doc.objects.filter((o) => outerGroup(o) === group);
        const visible = members.filter((o) => !o.hidden);
        if (visible.length && visible.every((o) => ids.has(o.id))) {
          members.forEach((o) => ids.add(o.id));
        }
      }
    } else {
      const group = outerGroup(item);
      ids = new Set(
        group
          ? doc.objects.filter((o) => outerGroup(o) === group).map((o) => o.id)
          : [item.id]
      );
    }
    return doc.objects.filter((o) => ids.has(o.id));
  }

  function inside(x, y, rect) {
    return x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom;
  }

  function destination(d) {
    const panelRect = panel.getBoundingClientRect();
    const sectionRect = section.getBoundingClientRect();
    if (!inside(d.x, d.y, panelRect) || !inside(d.x, d.y, sectionRect)) return null;

    const visual = [...doc.objects].reverse();
    const rows = new Map([...list.children].map((row) => [row.dataset.id, row]));
    const rects = visual.map((o) => rows.get(o.id)?.getBoundingClientRect());
    if (!visual.length || rects.some((r) => !r)) return null;

    let gap = visual.findIndex((o, i) => d.y < rects[i].top + rects[i].height / 2);
    if (gap < 0) gap = visual.length;

    const moving = visual.filter((o) => d.ids.has(o.id));
    // Keep other groups together by moving the insertion point to a group boundary.
    for (let attempt = 0; attempt < visual.length; attempt++) {
      if (gap <= 0 || gap >= visual.length) break;
      const above = visual[gap - 1].groups || [];
      const below = visual[gap].groups || [];
      const split = above.find((group, i) =>
        below[i] === group && !moving.every((o) => (o.groups || [])[i] === group)
      );
      if (!split) break;
      const level = above.indexOf(split);
      const belongs = (o) => (o.groups || [])[level] === split;
      let start = gap - 1, end = gap;
      while (start > 0 && belongs(visual[start - 1])) start--;
      while (end + 1 < visual.length && belongs(visual[end + 1])) end++;
      const middle = (rects[start].top + rects[end].bottom) / 2;
      gap = d.y < middle ? start : end + 1;
    }

    const next = [
      ...visual.slice(0, gap).filter((o) => !d.ids.has(o.id)),
      ...moving,
      ...visual.slice(gap).filter((o) => !d.ids.has(o.id))
    ].reverse();

    let y;
    if (gap === 0) y = rects[0].top;
    else if (gap === visual.length) y = rects[gap - 1].bottom;
    else y = (rects[gap - 1].bottom + rects[gap].top) / 2;
    const listRect = list.getBoundingClientRect();
    return {gap, next, y, left: listRect.left, width: listRect.width};
  }

  function render() {
    if (!drag || !drag.active) return;
    if (doc !== drag.document || state() !== drag.snapshot) {
      finish();
      return;
    }
    for (const row of list.children) {
      row.classList.toggle("layer-dragging", drag.ids.has(row.dataset.id));
    }
    drag.target = destination(drag);
    const target = drag.target;
    const panelRect = panel.getBoundingClientRect();
    if (!target || target.y < panelRect.top || target.y > panelRect.bottom) {
      drag.indicator.hidden = true;
      return;
    }
    drag.indicator.hidden = false;
    drag.indicator.style.top = `${target.y}px`;
    drag.indicator.style.left = `${target.left}px`;
    drag.indicator.style.width = `${target.width}px`;
    drag.indicator.dataset.gap = String(target.gap);
  }

  function autoScroll() {
    if (!drag || !drag.active) return;
    const rect = panel.getBoundingClientRect();
    if (inside(drag.x, drag.y, rect)) {
      const edge = 36;
      let speed = 0;
      if (drag.y < rect.top + edge) speed = -Math.ceil((rect.top + edge - drag.y) / 4);
      else if (drag.y > rect.bottom - edge) speed = Math.ceil((drag.y - (rect.bottom - edge)) / 4);
      if (speed) {
        const before = panel.scrollTop;
        panel.scrollTop += speed;
        if (panel.scrollTop !== before) render();
      }
    }
    if (drag && drag.active) drag.frame = requestAnimationFrame(autoScroll);
  }

  function finish() {
    if (!drag) return;
    const d = drag;
    drag = null;
    if (d.frame) cancelAnimationFrame(d.frame);
    if (d.indicator) d.indicator.remove();
    document.body.classList.remove("reordering-layers");
    for (const row of list.children) row.classList.remove("layer-dragging");
    if (d.active || d.blocked) {
      suppressClick = true;
      setTimeout(() => { suppressClick = false; }, 0);
    }
  }

  list.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !e.isPrimary || drag || gesture) return;
    if (e.shiftKey || e.metaKey || e.ctrlKey) return;
    const name = e.target.closest(".layer-name");
    const row = name && name.closest("li");
    if (!row || !list.contains(row)) return;
    const item = doc.objects.find((o) => o.id === row.dataset.id);
    if (!item) return;
    const moving = movingLayers(item, e.altKey);
    drag = {
      pointerId: e.pointerId,
      ids: new Set(moving.map((o) => o.id)),
      locked: moving.some((o) => o.locked),
      document: doc,
      snapshot: state(),
      startX: e.clientX, startY: e.clientY,
      x: e.clientX, y: e.clientY,
      active: false, blocked: false, target: null
    };
  });

  window.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.pointerId) return;
    drag.x = e.clientX;
    drag.y = e.clientY;
    if (!drag.active) {
      if (Math.hypot(drag.x - drag.startX, drag.y - drag.startY) < 5) return;
      if (drag.locked) {
        if (!drag.blocked) {
          drag.blocked = true;
          toast("Unlock the selected layers before moving them.", true);
        }
        return;
      }
      drag.active = true;
      drag.indicator = el("div", {id: "layer-drop-indicator", "aria-hidden": "true"});
      document.body.append(drag.indicator);
      document.body.classList.add("reordering-layers");
      window.getSelection()?.removeAllRanges();
      drag.frame = requestAnimationFrame(autoScroll);
    }
    e.preventDefault();
    render();
  });

  window.addEventListener("pointerup", (e) => {
    if (!drag || e.pointerId !== drag.pointerId) return;
    const d = drag;
    if (d.active) {
      d.x = e.clientX;
      d.y = e.clientY;
      const unchanged = doc === d.document && state() === d.snapshot;
      const target = unchanged ? destination(d) : null;
      finish();
      if (target && target.next.some((o, i) => o !== doc.objects[i])) {
        doc.objects = target.next;
        setSelection([...d.ids]);
        commit();
      }
    } else {
      finish();
    }
  });

  window.addEventListener("pointercancel", (e) => {
    if (drag && e.pointerId === drag.pointerId) finish();
  });
  window.addEventListener("blur", () => finish());
  window.addEventListener("scroll", () => { if (drag && drag.active) render(); }, true);

  window.addEventListener("keydown", (e) => {
    if (!drag) return;
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopImmediatePropagation();
      finish();
    } else if ((e.metaKey || e.ctrlKey) && ["z", "y"].includes(e.key.toLowerCase())) {
      finish();
    }
  }, true);

  window.addEventListener("click", (e) => {
    if (!suppressClick) return;
    suppressClick = false;
    e.preventDefault();
    e.stopImmediatePropagation();
  }, true);

  list.addEventListener("dragstart", (e) => e.preventDefault());
})();
