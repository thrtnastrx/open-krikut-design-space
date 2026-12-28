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
    id: "first-aid", name: "First aid supplies", category: "First aid",
    // 114 × 34 mm, stored rotated so it fits the 96 mm sheet width.
    // Rotate 90° clockwise after cutting to match the organizer front.
    build: () => {
      const red = "#c62828";
      return [
        templateShape("rect", 0, 0, 34, 114, "#fffdf8", {
          radius: 3, stroke: red, strokeWidth: 0.6, name: "Sticker"
        }),
        templateShape("rect", 0, 40, 6.5, 18, red, {radius: 0.8, name: "Cross upright"}),
        templateShape("rect", 0, 40, 18, 6.5, red, {radius: 0.8, name: "Cross bar"}),
        templateText("Label", "first aid supplies", 0, -14, 80, 14, red, {
          rotation: -90, font: "Arial"
        })
      ];
    }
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

const templateLibraryAssets = new Map();
const templateLibraryData = new Map();
const templateTextBoxes = new WeakMap();
const templateFilters = {query: "", category: "all", collection: "all", page: 0};
const TEMPLATE_PAGE_SIZE = 24;

function templateDate(value) {
  return value.replace(/\{\{Date(?:\+(\d+))?(?::(\w+))?\}\}/g, (_, offset, format) => {
    const d = new Date();
    d.setDate(d.getDate() + Number(offset || 0));
    const month = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    const year = d.getFullYear();
    if (format === "mmyy") return `${month}/${String(year).slice(-2)}`;
    if (format === "month") return d.toLocaleDateString("en-US", {month: "long", year: "numeric"});
    if (format === "short") return `${month}/${day}`;
    return `${year}-${month}-${day}`;
  });
}

async function fetchLibraryTemplates(ids) {
  const missing = ids.filter((id) => !templateLibraryData.has(id));
  if (missing.length) {
    const result = await api("/api/templates/library/get", {ids: missing});
    await Promise.all(Object.entries(result.assets).map(async ([key, asset]) => {
      if (!templateLibraryAssets.has(key)) {
        const pending = storeAsset(asset);
        templateLibraryAssets.set(key, pending);
        pending.catch(() => templateLibraryAssets.delete(key));
      }
    }));
    const loaded = new Map();
    await Promise.all(Object.keys(result.assets).map(async (key) => {
      loaded.set(key, await templateLibraryAssets.get(key));
    }));
    for (const t of result.templates) {
      for (const o of t.objects) {
        if (o.type === "image") o.asset = loaded.get(o.asset);
      }
      templateLibraryData.set(t.id, t);
    }
  }
  return ids.map((id) => templateLibraryData.get(id));
}

function libraryTemplateObjects(template) {
  return template.objects.map((source) => {
    const values = structuredClone(source);
    if (values.type === "text") values.text = templateDate(values.text);
    const o = makeObject(values.type, values);
    if (o.type === "text") {
      const box = {x: o.x, y: o.y, w: o.w, h: o.h};
      fitTemplateText(o, box.w, box.h);
      if (o.align === "left") o.x = box.x - box.w / 2 + o.w / 2;
      if (o.align === "right") o.x = box.x + box.w / 2 - o.w / 2;
      templateTextBoxes.set(o, box);
    }
    return o;
  });
}

async function templateLicensesDialog() {
  const result = await api("/api/templates/library/licenses");
  openDialog("Template licenses",
    ...result.licenses.map((license) => el("details", {class: "image-license template-license"},
      el("summary", {}, `${license.source} — ${license.license}`),
      el("pre", {}, license.text))),
    el("div", {class: "dialog-actions"},
      el("button", {type: "button", onclick: () => attempt(templatesDialog)}, "Back to Templates")));
  dialog.classList.add("library-dialog");
}

async function templatesDialog() {
  const [savedResult, libraryResult] = await Promise.allSettled([
    api("/api/templates"), api("/api/templates/library")
  ]);
  if (savedResult.status === "rejected") throw savedResult.reason;
  const saved = savedResult.value.templates;
  const library = libraryResult.status === "fulfilled"
    ? libraryResult.value : {collections: [], templates: []};
  const photo = await placeholderAsset();

  const collections = new Map(library.collections.map((c) => [c.id, c]));
  collections.set("classic", {id: "classic", name: "Classic templates", license: "Unlicense"});
  collections.set("saved", {id: "saved", name: "My templates", license: ""});

  const entries = [];
  for (const t of saved) {
    entries.push({
      key: `saved:${t.name}`, name: t.name, category: "My templates", collection: "saved",
      search: `${t.name} My templates`, saved: t
    });
  }
  const bundled = library.templates.map((t) => ({...t, key: t.id}));
  entries.push({
    key: "box-corner", name: "Box corner sticker", category: "Gifts", collection: "original",
    search: "Box corner sticker Gifts cube 3D three faces triangles squares wrap Open Krikut originals",
    boxCorner: true
  });
  entries.push(...bundled.filter((t) => t.collection === "original"));
  for (const t of builtInTemplates) {
    const category = t.id === "label" ? "Kitchen & pantry" : t.category;
    entries.push({
      key: t.id, name: t.name, category, collection: "classic",
      search: `${t.name} ${category} Classic templates`, builtin: t
    });
  }
  entries.push(...bundled.filter((t) => t.collection !== "original"));

  const search = el("input", {
    id: "template-search", type: "search", class: "grow",
    placeholder: "Search templates", "aria-label": "Search templates",
    maxLength: 200, autocomplete: "off", value: templateFilters.query
  });
  const collectionOptions = [["all", "All collections"]];
  for (const c of collections.values()) {
    const count = entries.filter((e) => e.collection === c.id).length;
    if (count) collectionOptions.push([c.id, `${c.name} (${count})`]);
  }
  if (!collectionOptions.some(([id]) => id === templateFilters.collection)) templateFilters.collection = "all";
  const collection = designSelect(collectionOptions, templateFilters.collection, {
    id: "template-collection", "aria-label": "Template collection"
  });
  const categories = el("div", {class: "library-tabs template-categories", role: "group", "aria-label": "Template categories"});
  const status = el("p", {class: "muted", id: "template-status", role: "status"});
  const grid = el("div", {class: "library-grid template-grid", id: "template-grid"});
  const previous = el("button", {type: "button", id: "template-previous"}, "Previous");
  const next = el("button", {type: "button", id: "template-next"}, "Next");
  const pageLabel = el("span", {class: "muted"});
  const pagination = el("div", {class: "image-pagination template-pagination"}, previous, pageLabel, next);
  const save = el("button", {
    id: "save-template", disabled: !doc.objects.some((o) => !o.hidden),
    onclick: () => attempt(saveTemplateDialog)
  }, selectionObjects().length ? "Save selection as template" : "Save sheet as template");
  const licenses = el("button", {
    type: "button", class: "link", id: "template-licenses",
    onclick: () => attempt(templateLicensesDialog)
  }, "Licenses");
  const root = el("div", {class: "template-library"},
    el("div", {class: "library-toolbar"}, search, collection),
    categories,
    el("div", {class: "library-toolbar template-actions"}, save, licenses),
    status, grid, pagination);

  let sequence = 0;
  const active = () => dialog.open && root.isConnected;

  function matches(entry, ignoreCategory = false) {
    if (templateFilters.collection !== "all" && entry.collection !== templateFilters.collection) return false;
    if (!ignoreCategory && templateFilters.category !== "all" && entry.category !== templateFilters.category) return false;
    const haystack = entry.search.toLocaleLowerCase();
    return templateFilters.query.toLocaleLowerCase().split(/\s+/).filter(Boolean)
      .every((word) => haystack.includes(word));
  }

  function renderCategories() {
    const names = [...new Set(entries.map((e) => e.category))].sort((a, b) => a.localeCompare(b));
    if (names.includes("My templates")) {
      names.splice(names.indexOf("My templates"), 1);
      names.unshift("My templates");
    }
    if (templateFilters.category !== "all" && !names.includes(templateFilters.category)) {
      templateFilters.category = "all";
    }
    const counts = new Map();
    let total = 0;
    for (const e of entries) {
      if (!matches(e, true)) continue;
      counts.set(e.category, (counts.get(e.category) || 0) + 1);
      total++;
    }
    const shown = ["all", ...names.filter((name) =>
      counts.get(name) || name === templateFilters.category)];
    categories.replaceChildren(...shown.map((name) => {
      const selected = templateFilters.category === name;
      return el("button", {
        type: "button", "data-category": name, "aria-selected": String(selected),
        "aria-pressed": String(selected),
        onclick: () => {
          templateFilters.category = name;
          templateFilters.page = 0;
          render();
        }
      }, `${name === "all" ? "All" : name} (${name === "all" ? total : counts.get(name) || 0})`);
    }));
  }

  function card(entry, objects, error = null) {
    const c = collections.get(entry.collection);
    if (entry.saved) {
      const t = entry.saved;
      const open = el("button", {
        class: "library-item", "data-saved-template": t.name,
        onclick: () => attempt(async () => {
          const result = await api("/api/templates/open", {name: t.name});
          editTemplate(t.name, await loadTemplateObjects(result.project));
        })
      }, el("span", {class: "saved-template-icon", ariaHidden: "true"}, "▤"),
        el("span", {}, t.name), el("small", {}, "My template"));
      const removeButton = el("button", {
        class: "link", "aria-label": `Delete template ${t.name}`,
        onclick: () => attempt(async () => {
          if (await confirmAction("Delete template?", `Delete the saved template “${t.name}”?`, "Delete")) {
            await api("/api/templates/delete", {name: t.name});
          }
          await templatesDialog();
        })
      }, "Delete");
      return el("div", {class: "saved-template"}, open, removeButton);
    }
    if (error) {
      return el("div", {class: "library-item"}, el("span", {}, entry.name),
        el("small", {}, "Preview unavailable"));
    }
    return el("button", {
      type: "button", class: "library-item", "data-template": entry.key,
      title: `${entry.name} — ${c.name}`,
      onclick: () => attempt(async () => {
        if (entry.boxCorner) {
          boxCornerDialog();
        } else if (entry.builtin) {
          editTemplate(entry.name, entry.builtin.build(photo));
        } else {
          const [t] = await fetchLibraryTemplates([entry.id]);
          editTemplate(t.name, libraryTemplateObjects(t), {
            collection: c, source: t.source
          });
        }
      })
    }, entry.boxCorner ? boxCornerThumbnail() : templateThumbnail(objects), el("span", {}, entry.name),
      el("small", {}, entry.category),
      el("small", {}, `${c.name}${c.license ? ` · ${c.license}` : ""}`));
  }

  async function render() {
    const request = ++sequence;
    renderCategories();
    const found = entries.filter((e) => matches(e));
    const pages = Math.max(1, Math.ceil(found.length / TEMPLATE_PAGE_SIZE));
    templateFilters.page = clamp(templateFilters.page, 0, pages - 1);
    const page = templateFilters.page;
    const visible = found.slice(page * TEMPLATE_PAGE_SIZE, (page + 1) * TEMPLATE_PAGE_SIZE);
    const count = found.length;
    status.textContent = count
      ? `${count.toLocaleString()} template${count === 1 ? "" : "s"}`
      : "No templates found.";
    if (libraryResult.status === "rejected") {
      status.textContent += " The included template collections could not be loaded.";
    }
    pagination.hidden = pages <= 1;
    previous.disabled = page <= 0;
    next.disabled = page >= pages - 1;
    pageLabel.textContent = `Page ${page + 1} of ${pages}`;
    grid.setAttribute("aria-busy", "true");

    const ids = visible.filter((e) => e.id).map((e) => e.id);
    let failure = null;
    try {
      if (ids.length) await fetchLibraryTemplates(ids);
    } catch (e) {
      failure = e;
    }
    if (request !== sequence || !active()) return;
    grid.replaceChildren(...visible.map((entry) => {
      try {
        if (entry.saved) return card(entry, []);
        if (entry.boxCorner) {
          return card(entry, []);
        }
        if (entry.builtin) return card(entry, entry.builtin.build(photo));
        const t = templateLibraryData.get(entry.id);
        if (!t) return card(entry, [], failure || new Error("Missing template"));
        return card(entry, libraryTemplateObjects(t));
      } catch (e) {
        failure = e;
        return card(entry, [], e);
      }
    }));
    if (failure) status.textContent += ` ${failure.message || failure}`;
    grid.removeAttribute("aria-busy");
  }

  search.addEventListener("input", () => {
    templateFilters.query = search.value;
    templateFilters.page = 0;
    render();
  });
  collection.addEventListener("change", () => {
    templateFilters.collection = collection.value;
    templateFilters.page = 0;
    render();
  });
  const changePage = async (delta) => {
    templateFilters.page += delta;
    await render();
    if (active()) status.scrollIntoView({block: "start"});
  };
  previous.addEventListener("click", () => changePage(-1));
  next.addEventListener("click", () => changePage(1));

  openDialog("Templates", root);
  dialog.classList.add("library-dialog");
  await render();
}

function editTemplate(name, original, info = null) {
  const reference = doc;
  const objects = cloneObjects(original);
  original.forEach((o, i) => {
    if (templateTextBoxes.has(o)) templateTextBoxes.set(objects[i], {...templateTextBoxes.get(o)});
  });
  const fields = el("div", {class: "template-fields"});
  const artworkFields = info ? el("details", {class: "template-artwork-fields"},
    el("summary", {}, "Replace artwork")) : null;
  const preview = el("div", {class: "design-preview-host"});
  const error = el("p", {class: "dialog-error", role: "alert"});
  const update = () => preview.replaceChildren(templateThumbnail(objects));

  for (const o of objects) {
    if (o.type === "text") {
      const input = el("textarea", {rows: o.text.includes("\n") ? 2 : 1, maxlength: 500, value: o.text});
      input.dataset.templateText = o.name;
      const box = templateTextBoxes.get(o);
      const maxW = box ? box.w : o.w, maxH = box ? box.h : o.h;
      input.addEventListener("input", () => {
        if (!input.value.trim()) return;
        o.text = input.value;
        if (o.monogram) {
          if (graphemes(o.text).length > 3) return;
        }
        fitTemplateText(o, maxW, maxH);
        if (box && o.align === "left") o.x = box.x - box.w / 2 + o.w / 2;
        if (box && o.align === "right") o.x = box.x + box.w / 2 - o.w / 2;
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
      const chooseLibraryPhoto = photoLibraryPickerButton(async (asset) => {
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
      });
      (artworkFields || fields).append(designField(`Replace ${o.name}`, upload), chooseLibraryPhoto);
    }
  }
  if (artworkFields && artworkFields.children.length > 1) fields.append(artworkFields);
  const initialBounds = objectBounds(objects);
  let initialWidth = round(initialBounds.w, 1);
  if (info) {
    const edge = doc.margin + doc.border;
    const availableW = Math.max(1, W - 2 * edge), availableH = Math.max(1, H - 2 * edge);
    if (initialBounds.w > availableW || initialBounds.h > availableH) {
      initialWidth = Math.max(1, Math.floor(
        initialBounds.w * Math.min(availableW / initialBounds.w, availableH / initialBounds.h) * 10
      ) / 10);
    }
  }
  const widthInput = designInput("number", initialWidth, {
    min: 1, max: 170, step: 1, id: "template-width"
  });
  const sourceInfo = info ? el("p", {class: "muted template-source", id: "template-source"},
    imageSourceLink(info.source, info.collection.name),
    " · ", imageSourceLink(info.collection.licenseUrl, info.collection.license)) : null;
  openDialog(name, preview, fields, designField("Width (mm)", widthInput), ...(sourceInfo ? [sourceInfo] : []), error,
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
