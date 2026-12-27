"use strict";

/* ---------- Editable templates ---------- */

function templateShape(type, x, y, w, h, fill, extra = {}) {
  return makeObject(type, {x, y, w, h, fill, ...extra});
}
function templateText(name, text, x, y, w, h, fill = "#20343b", extra = {}) {
  const o = makeObject("text", {
    name, text, x, y, w, h, fill, font: "Arial", align: "center",
    bold: true, templateRole: "text", ...extra
  });
  fitTemplateText(o, w, h);
  return o;
}
function fitTemplateText(o, maxW, maxH) {
  const t = textLayout(o);
  const scale = Math.min(maxW / t.width, maxH / t.height);
  o.w = clamp(round(t.width * scale, 3), .5, 500);
  o.h = clamp(round(t.height * scale, 3), .5, 500);
}

let templatePlaceholder = null;
async function placeholderAsset() {
  if (templatePlaceholder && assetPool.has(templatePlaceholder)) return templatePlaceholder;
  const c = makeCanvas(600, 600), g = c.getContext("2d");
  const gradient = g.createLinearGradient(0, 0, 0, 600);
  gradient.addColorStop(0, "#8ecae6"); gradient.addColorStop(1, "#e0f4ff");
  g.fillStyle = gradient; g.fillRect(0, 0, 600, 600);
  g.fillStyle = "#ffd166"; g.beginPath(); g.arc(440, 150, 65, 0, Math.PI * 2); g.fill();
  g.fillStyle = "#52796f";
  g.beginPath(); g.moveTo(0, 600); g.lineTo(0, 430); g.lineTo(190, 230); g.lineTo(390, 450);
  g.lineTo(490, 340); g.lineTo(600, 450); g.lineTo(600, 600); g.closePath(); g.fill();
  templatePlaceholder = await storeAsset({
    src: c.toDataURL("image/png"), width: 600, height: 600, kind: "png", opaque: true, warnings: []
  });
  return templatePlaceholder;
}

const builtInTemplates = [
  {
    id: "label", name: "Pantry label", category: "Labels",
    build: () => [
      templateShape("rect", 0, 0, 76, 40, "#fff4d6", {radius: 5, stroke: "#b77932", strokeWidth: 1}),
      templateText("Title", "HONEY", 0, -6, 62, 13, "#7a4b1e", {font: "Georgia"}),
      templateText("Subtitle", "From our kitchen", 0, 10, 54, 6, "#7a4b1e", {bold: false})
    ]
  },
  {
    id: "planner", name: "Planner reminder", category: "Planner",
    build: () => [
      templateShape("rect", 0, 0, 70, 48, "#f1eaff", {radius: 4}),
      templateShape("rect", 0, -15, 70, 18, "#7656a5", {radius: 4}),
      templateText("Heading", "REMINDER", 0, -15, 56, 7, "#ffffff"),
      templateText("Task", "Make time\nfor something fun", 0, 8, 58, 20, "#493666", {bold: false})
    ]
  },
  {
    id: "gift", name: "Gift tag", category: "Gifts",
    build: () => [
      templateShape("rect", 0, 0, 48, 70, "#dcefe8", {radius: 8, stroke: "#168c85", strokeWidth: .8}),
      templateShape("star", 0, -20, 16, 16, "#e7a93b"),
      templateText("Recipient", "For you", 0, 2, 38, 13, "#164e48", {font: "Georgia"}),
      templateText("Sender", "With love", 0, 20, 34, 7, "#164e48", {bold: false})
    ]
  },
  {
    id: "photo", name: "Round photo sticker", category: "Photos",
    build: (photo) => [
      templateShape("ellipse", 0, 0, 62, 62, "#ffffff", {
        stroke: "#ffffff", strokeWidth: 1,
        fillStyle: {type: "photo", asset: photo, scale: 1, x: 0, y: 0},
        name: "Photo", templateRole: "image"
      }),
      templateShape("rect", 0, 23, 54, 14, "#20343b", {radius: 3}),
      templateText("Caption", "Summer days", 0, 23, 46, 7, "#ffffff")
    ]
  },
  {
    id: "polaroid", name: "Polaroid photo", category: "Photos",
    build: (photo) => [
      templateShape("rect", 0, 0, 62, 74, "#ffffff", {stroke: "#d5d5d5", strokeWidth: .4}),
      templateShape("rect", 0, -6, 54, 54, "#ffffff", {
        fillStyle: {type: "photo", asset: photo, scale: 1, x: 0, y: 0},
        name: "Photo", templateRole: "image"
      }),
      templateText("Caption", "A favorite moment", 0, 29, 50, 7, "#20343b", {font: "Georgia", italic: true})
    ]
  },
  {
    id: "badge", name: "Celebration badge", category: "Celebrations",
    build: () => [
      templateShape("ellipse", 0, 0, 64, 64, "#ffe0d6", {
        fillStyle: {type: "pattern", pattern: "dots", color: "#ffc9b8", scale: 5}
      }),
      templateText("Top text", "HAPPY BIRTHDAY", 0, -13, 48, 14, "#9c3d32", {curve: 120}),
      templateShape("heart", 0, 5, 18, 17, "#d95d50"),
      templateText("Name", "Alex", 0, 21, 34, 9, "#9c3d32", {font: "Georgia"})
    ]
  }
];

function templateThumbnail(objects) {
  const b = objectBounds(objects);
  const c = makeCanvas(240, 160), g = c.getContext("2d");
  const scale = Math.min(220 / Math.max(1, b.w), 140 / Math.max(1, b.h));
  g.translate(120, 80); g.scale(scale, scale); g.translate(-b.x, -b.y);
  objects.forEach((o) => drawObject(g, o));
  return c;
}

async function loadTemplateObjects(project) {
  const validated = (await api("/api/projects/validate", {project})).project;
  const mapping = new Map(), maskMapping = new Map();
  for (const [old, asset] of Object.entries(validated.assets)) mapping.set(old, await storeAsset(asset));
  for (const [old, src] of Object.entries(validated.masks || {})) {
    const id = uid();
    maskPool.set(id, await loadMask(src));
    maskMapping.set(old, id);
  }
  const objects = structuredClone(validated.objects);
  migrateCurvedText({...validated, objects});
  walkObjects(objects, (o) => {
    if (o.type === "image") {
      o.asset = mapping.get(o.asset);
      if (o.mask) o.mask = maskMapping.get(o.mask);
      if (o.effect) o.effect.asset = mapping.get(o.effect.asset);
    }
    if (o.fillStyle && o.fillStyle.type === "photo") o.fillStyle.asset = mapping.get(o.fillStyle.asset);
  });
  return objects;
}

async function templatesDialog() {
  const saved = (await api("/api/templates")).templates;
  const photo = await placeholderAsset();
  const grid = el("div", {class: "library-grid template-grid"});
  for (const template of builtInTemplates) {
    const objects = template.build(photo);
    grid.append(el("button", {
      class: "library-item", "data-template": template.id,
      onclick: () => attempt(() => editTemplate(template.name, template.build(photo)))
    }, templateThumbnail(objects), el("span", {}, template.name), el("small", {}, template.category)));
  }
  for (const template of saved) {
    const open = el("button", {
      class: "library-item",
      onclick: () => attempt(async () => {
        const result = await api("/api/templates/open", {name: template.name});
        editTemplate(template.name, await loadTemplateObjects(result.project));
      })
    }, el("span", {class: "saved-template-icon", ariaHidden: "true"}, "▤"),
      el("span", {}, template.name), el("small", {}, "My template"));
    const removeButton = el("button", {
      class: "link", "aria-label": `Delete template ${template.name}`,
      onclick: () => attempt(async () => {
        if (await confirmAction("Delete template?", `Delete the saved template “${template.name}”?`, "Delete")) {
          await api("/api/templates/delete", {name: template.name});
        }
        await templatesDialog();
      })
    }, "Delete");
    grid.append(el("div", {class: "saved-template"}, open, removeButton));
  }
  const save = el("button", {
    id: "save-template", disabled: !doc.objects.some((o) => !o.hidden),
    onclick: () => attempt(saveTemplateDialog)
  }, selectionObjects().length ? "Save selection as template" : "Save sheet as template");
  openDialog("Templates",
    el("div", {class: "library-toolbar"}, save),
    grid);
  dialog.classList.add("library-dialog");
}

function editTemplate(name, original) {
  const reference = doc;
  const objects = cloneObjects(original);
  const fields = el("div", {class: "template-fields"});
  const preview = el("div", {class: "design-preview-host"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  const update = () => preview.replaceChildren(templateThumbnail(objects));

  for (const o of objects) {
    if (o.type === "text") {
      const input = el("textarea", {rows: o.text.includes("\n") ? 2 : 1, maxlength: 500, value: o.text});
      input.dataset.templateText = o.name;
      const maxW = o.w, maxH = o.h;
      input.addEventListener("input", () => {
        if (!input.value.trim()) return;
        o.text = input.value;
        if (o.monogram) {
          if (graphemes(o.text).length > 3) return;
        }
        fitTemplateText(o, maxW, maxH);
        update();
      });
      fields.append(designField(o.name, input));
    } else if (o.templateRole === "image" || o.type === "image") {
      const upload = el("input", {type: "file", accept: ".png,.jpg,.jpeg,.svg", "aria-label": `Replace ${o.name}`});
      upload.addEventListener("change", async () => {
        try {
          if (!upload.files[0]) return;
          const asset = await readArtworkFile(upload.files[0]);
          const id = await storeAsset(asset);
          if (o.type === "image") {
            o.asset = id;
            delete o.mask; delete o.effect; delete o.crop; delete o.merged;
            o.removeWhite = false;
          } else {
            o.fillStyle = {type: "photo", asset: id, scale: 1, x: 0, y: 0};
          }
          error.textContent = "";
          update();
        } catch (e) { error.textContent = e.message; }
      });
      fields.append(designField(`Replace ${o.name}`, upload));
    }
  }
  const widthInput = designInput("number", round(objectBounds(objects).w, 1), {
    min: 1, max: 170, step: 1, id: "template-width"
  });
  openDialog(name, preview, fields, designField("Width (mm)", widthInput), error,
    el("div", {class: "dialog-actions"},
      el("button", {onclick: () => attempt(templatesDialog)}, "Back"),
      el("button", {class: "primary", id: "insert-template", onclick: () => {
        try {
          if (doc !== reference) throw new Error("The sheet changed. Open the template again.");
          for (const input of fields.querySelectorAll("textarea")) {
            if (!input.value.trim()) throw new Error("Template text cannot be empty.");
          }
          for (const o of objects) {
            if (o.monogram && graphemes(o.text.trim()).length > 3) throw new Error("A monogram must contain 1 to 3 letters.");
          }
          insertTemplate(objects, numericValue(widthInput, "Width", 1, 170));
          closeDialog();
        } catch (e) { error.textContent = e.message; }
      }}, "Add to sheet")
    )
  );
  update();
}

function insertTemplate(objects, width) {
  if (!objects.length) throw new Error("This template is empty.");
  if (!canAdd(objects.length)) throw new Error("A project can contain up to 200 objects.");
  const b = objectBounds(objects);
  let scale = width / b.w;
  const edge = doc.margin + doc.border;
  if (b.w * scale > W - 2 * edge + .001 || b.h * scale > H - 2 * edge + .001) {
    throw new Error("The template is too large for the sheet. Reduce its width.");
  }
  const group = uid();
  for (const o of objects) {
    o.x = (o.x - b.x) * scale;
    o.y = (o.y - b.y) * scale;
    o.w = clamp(o.w * scale, .5, 500);
    o.h = clamp(o.h * scale, .5, 500);
    o.locked = false;
    o.groups = [group, ...(o.groups || [])].slice(0, 20);
  }
  const bounds = objectBounds(objects);
  const proxy = makeObject("rect", {x: 0, y: 0, w: bounds.w, h: bounds.h});
  const placed = pack(doc.objects.filter((o) => !o.hidden), [proxy]);
  let x = W / 2, y = H / 2;
  if (placed) ({x, y} = placed.get(proxy.id));
  else {
    x = clamp(x, edge + bounds.w / 2, W - edge - bounds.w / 2);
    y = clamp(y, edge + bounds.h / 2, H - edge - bounds.h / 2);
  }
  for (const o of objects) {
    o.x = clamp(round(o.x + x, 3), -500, 500);
    o.y = clamp(round(o.y + y, 3), -500, 500);
  }
  if (objects.length === 1) {
    objects[0].groups = objects[0].groups.slice(1);
    if (!objects[0].groups.length) delete objects[0].groups;
  }
  doc.objects.push(...objects);
  setSelection(objects.map((o) => o.id));
  commit();
  if (!placed) toast("There was no free space, so the template overlaps other objects.");
}

function saveTemplateDialog() {
  const chosen = selectionObjects();
  const objects = structuredClone((chosen.length ? chosen : doc.objects).filter((o) => !o.hidden));
  if (!objects.length) throw new Error("Add or select visible objects to save a template.");
  const name = designInput("text", chosen.length === 1 ? chosen[0].name.slice(0, 80) : doc.name,
    {maxlength: 80, id: "template-name"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  const save = async (overwrite = false) => {
    const title = name.value.trim();
    if (!title) throw new Error("Enter a template name.");
    const {assets, masks} = collectAssets(objects);
    const project = {...blank(), name: title, objects, assets, curvedTextLayout: 2};
    if (Object.keys(masks).length) project.masks = masks;
    try {
      await api("/api/templates/save", {project, overwrite});
    } catch (e) {
      if (e.status === 409 && !overwrite) {
        const yes = await confirmAction("Replace saved template?", e.message, "Replace");
        if (yes) await save(true);
        return;
      }
      throw e;
    }
    toast(`Saved template “${title}”.`);
    await templatesDialog();
  };
  openDialog("Save template", templateThumbnail(objects),
    designField("Template name", name), error,
    dialogActions("Save template", () => save(), error));
}
