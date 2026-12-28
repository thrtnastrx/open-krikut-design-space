"use strict";

/* ---------- Local library of uploaded photos ---------- */

const photoLibraryChecked = new WeakMap();
let photoLibrarySync = Promise.resolve();

function showPhotoLibraryWarning(asset) {
  if (asset && asset.libraryWarning) {
    toast(asset.libraryWarning, true);
    delete asset.libraryWarning;
  }
}

async function photoLibraryId(src) {
  if (!window.crypto || !crypto.subtle) return null;
  const binary = atob(src.slice(src.indexOf(",") + 1));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(hash)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function photoLibraryCandidates(projects) {
  const result = [];
  for (const project of projects) {
    if (!project || !project.assets || !Array.isArray(project.objects)) continue;
    const seen = new Set();
    const include = (id, name) => {
      if (!id || seen.has(id)) return;
      seen.add(id);
      const asset = project.assets[id];
      if (asset && asset.src && !asset.qr && !asset.attribution) {
        result.push({asset, name: name || "Image"});
      }
    };
    const walk = (objects) => {
      for (const o of objects || []) {
        if (!o) continue;
        if (o.merged) walk(o.merged.objects);
        else if (o.type === "image") include(o.asset, o.name);
        if (o.fillStyle && o.fillStyle.type === "photo") include(o.fillStyle.asset, o.name);
      }
    };
    walk(project.objects);
  }
  return result;
}

function currentPhotoLibraryProjects() {
  ensureProjectTabs();
  const projects = projectTabs.map((tab) => {
    const objects = tabDocument(tab).objects;
    const assets = {};
    walkObjects(objects, (o) => {
      if (o.type === "image") assets[o.asset] = assetPool.get(o.asset);
      if (o.fillStyle && o.fillStyle.type === "photo") assets[o.fillStyle.asset] = assetPool.get(o.fillStyle.asset);
    });
    return {objects, assets};
  });
  for (const tab of retainedDraftTabs) {
    if (tab && tab.project) projects.push(tab.project);
  }
  return projects;
}

function syncPhotoLibrary(extraProjects = []) {
  // Capture current images now, before a tab can be closed.
  let candidates;
  try {
    candidates = photoLibraryCandidates([...currentPhotoLibraryProjects(), ...extraProjects]);
  } catch (error) {
    return Promise.reject(error);
  }
  const run = async () => {
    const warnings = [];
    let known = null;
    if (draftStorageBlocked) {
      try {
        const draft = await draftDB("readonly");
        if (draft) {
          const projects = Array.isArray(draft.tabs)
            ? draft.tabs.map((tab) => tab && tab.project)
            : [draft.project];
          candidates.push(...photoLibraryCandidates(projects));
        }
      } catch (error) {
        warnings.push("Could not read the previous draft: " + (error.message || String(error)));
      }
    }
    for (const {asset, name} of candidates) {
      if (photoLibraryChecked.get(asset) === asset.src) continue;
      try {
        if (!known) known = new Set((await api("/api/photos/known", {})).ids);
        const id = await photoLibraryId(asset.src);
        if (!id || !known.has(id)) {
          const result = await api("/api/photos/migrate", {asset, name});
          known.add(result.id);
        }
        photoLibraryChecked.set(asset, asset.src);
      } catch (error) {
        warnings.push(`Could not add “${name}” to My photos: ${error.message || String(error)}`);
      }
    }
    return warnings;
  };
  const result = photoLibrarySync.catch(() => []).then(run);
  photoLibrarySync = result;
  return result;
}

async function photoLibraryDialog(options = {}) {
  const picking = typeof options.onSelect === "function";
  const reference = doc;
  let page = 0;
  let sequence = 0;
  let timer = null;
  let busy = false;

  const search = el("input", {
    type: "search", id: "my-photos-search", placeholder: "Search my photos",
    "aria-label": "Search my photos", maxLength: 200, autocomplete: "off"
  });
  const upload = el("input", {
    type: "file", id: "my-photos-file", multiple: true, hidden: true,
    accept: $("import-file").accept
  });
  const uploadButton = el("button", {
    type: "button", id: "my-photos-upload", class: "primary",
    onclick: () => upload.click()
  }, "Upload photos");
  const status = el("p", {class: "muted", id: "my-photos-status", role: "status"});
  const error = el("div", {class: "dialog-error", id: "my-photos-error", role: "alert"});
  const panel = el("div", {class: "my-photos-panel", hidden: true});
  const grid = el("div", {class: "my-photos-grid", id: "my-photos-grid"});
  const previous = el("button", {type: "button"}, "Previous");
  const next = el("button", {type: "button"}, "Next");
  const pageLabel = el("span", {class: "muted"});
  const pagination = el("div", {class: "image-pagination", hidden: true}, previous, pageLabel, next);
  const toolbar = el("div", {class: "library-toolbar"}, search, picking ? null : uploadButton, upload);

  const root = el("div", {class: "my-photos"},
    toolbar,
    el("p", {class: "muted"}, "Uploaded photos are saved on this computer and shared by the Mac app and web editor."),
    error, panel, status, grid, pagination,
    el("div", {class: "dialog-actions"},
      el("button", {type: "button", onclick: () => finish()}, picking ? "Cancel" : "Done")));

  let nested = null;
  function finish() {
    clearTimeout(timer);
    if (nested) {
      nested.close();
      nested.remove();
    } else if (dialog.open && root.isConnected) {
      closeDialog();
    }
  }
  function active() {
    return nested ? nested.open && nested.isConnected : dialog.open && root.isConnected;
  }
  function hidePanel() {
    panel.hidden = true;
    panel.replaceChildren();
  }
  function showPanel(...children) {
    panel.replaceChildren(...children);
    panel.hidden = false;
    panel.scrollIntoView({block: "nearest"});
  }
  function report(e) {
    error.textContent = e && e.message ? e.message : String(e);
  }

  async function load(targetPage = page) {
    clearTimeout(timer);
    const request = ++sequence;
    grid.setAttribute("aria-busy", "true");
    try {
      const result = await api("/api/photos/browse", {query: search.value.trim(), page: targetPage});
      if (request !== sequence || !active()) return;
      page = result.page;
      grid.replaceChildren(...result.items.map(card));
      const query = search.value.trim();
      status.textContent = result.total
        ? `${result.total.toLocaleString()} photo${result.total === 1 ? "" : "s"}`
        : query ? "No photos match your search." : "No photos yet. Upload photos here or import them into a project.";
      if (result.warnings && result.warnings.length) {
        error.textContent = [...new Set([error.textContent, ...result.warnings].filter(Boolean))].join(" ");
      }
      pagination.hidden = result.pages <= 1;
      previous.disabled = page <= 0;
      next.disabled = page >= result.pages - 1;
      pageLabel.textContent = `Page ${page + 1} of ${result.pages}`;
    } catch (e) {
      if (request === sequence && active()) report(e);
    } finally {
      if (request === sequence) grid.removeAttribute("aria-busy");
    }
  }

  async function use(item) {
    if (busy) return;
    busy = true;
    tabImports++;
    error.textContent = "";
    try {
      const {asset, name} = await api("/api/photos/get", {id: item.id});
      if (!active()) return;
      if (doc !== reference) throw new Error("The project changed. Choose the photo again.");
      if (picking) {
        await options.onSelect(asset, name);
        finish();
      } else {
        if (!canAdd()) return;
        photoLibraryChecked.set(asset, asset.src);
        await addImportedAsset(asset, name);
        if (active()) finish();
      }
    } catch (e) {
      report(e);
    } finally {
      busy = false;
      tabImports--;
    }
  }

  function confirmRemove(item) {
    showPanel(
      el("p", {}, `Remove “${item.name}” from My photos? Projects that already use this photo will keep it.`),
      el("div", {class: "my-photos-panel-actions"},
        el("button", {type: "button", onclick: hidePanel}, "Cancel"),
        el("button", {
          type: "button", class: "danger", id: "my-photos-confirm-remove",
          onclick: async (e) => {
            e.currentTarget.disabled = true;
            try {
              await api("/api/photos/remove", {id: item.id});
              hidePanel();
              error.textContent = "";
              await load(page);
            } catch (err) {
              report(err);
              hidePanel();
            }
          }
        }, "Remove")));
  }

  function startRename(item) {
    const input = el("input", {
      type: "text", id: "my-photos-name", value: item.name,
      maxLength: 120, "aria-label": "Photo name"
    });
    const save = async () => {
      try {
        await api("/api/photos/rename", {id: item.id, name: input.value});
        hidePanel();
        error.textContent = "";
        await load(page);
      } catch (e) {
        report(e);
      }
    };
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        save();
      }
    });
    showPanel(el("label", {}, "Photo name", input),
      el("div", {class: "my-photos-panel-actions"},
        el("button", {type: "button", onclick: hidePanel}, "Cancel"),
        el("button", {type: "button", class: "primary", id: "my-photos-save-name", onclick: save}, "Save")));
    input.focus();
    input.select();
  }

  function card(item) {
    const preview = item.thumbnail
      ? el("img", {src: item.thumbnail, alt: "", loading: "lazy"})
      : el("span", {class: "muted"}, "Preview unavailable");
    return el("div", {class: "my-photo", "data-photo": item.id},
      el("button", {
        type: "button", class: "library-item my-photo-use",
        title: picking ? `Use ${item.name}` : `Add ${item.name} to sheet`,
        "aria-label": picking ? `Use ${item.name}` : `Add ${item.name} to sheet`,
        onclick: () => use(item)
      }, preview, el("span", {class: "my-photo-name"}, item.name),
      el("small", {}, `${Math.round(item.width)} × ${Math.round(item.height)}`)),
      picking ? null : el("div", {class: "my-photo-actions"},
        el("button", {
          type: "button", class: "my-photo-rename", "aria-label": `Rename ${item.name}`,
          onclick: () => startRename(item)
        }, "Rename"),
        el("button", {
          type: "button", class: "my-photo-remove", "aria-label": `Remove ${item.name}`,
          onclick: () => confirmRemove(item)
        }, "Remove")));
  }

  async function saveUpload(file, data, pageNumber = null, libraryName = null) {
    const body = {name: file.name, data, saveToLibrary: true};
    if (pageNumber !== null) body.page = pageNumber;
    if (libraryName) body.libraryName = libraryName;
    const asset = await api("/api/import", body);
    if (asset.libraryWarning) throw new Error(asset.libraryWarning);
    return asset;
  }

  function choosePages(file, count) {
    return new Promise((resolve) => {
      const choices = Array.from({length: count}, (_, i) =>
        el("input", {type: "checkbox", checked: i === 0}));
      const done = (pages) => {
        observer.disconnect();
        hidePanel();
        resolve(pages);
      };
      const observer = new MutationObserver(() => {
        if (!active()) {
          observer.disconnect();
          resolve([]);
        }
      });
      observer.observe(document.body, {childList: true, subtree: true});
      showPanel(
        el("p", {}, `Choose pages from ${file.name}`),
        el("div", {class: "list pdf-pages"}, ...choices.map((choice, i) =>
          el("label", {class: "check"}, choice, `Page ${i + 1}`))),
        el("div", {class: "my-photos-panel-actions"},
          el("button", {type: "button", onclick: () => done([])}, "Cancel"),
          el("button", {
            type: "button", class: "primary",
            onclick: () => done(choices.flatMap((choice, i) => choice.checked ? [i] : []))
          }, "Add to My photos")));
    });
  }

  upload.addEventListener("change", async () => {
    const files = [...upload.files];
    upload.value = "";
    if (!files.length || busy) return;
    busy = true;
    uploadButton.disabled = true;
    tabImports++;
    error.textContent = "";
    const errors = [];
    try {
      for (const file of files) {
        try {
          if (file.size > 15 * 1024 * 1024) throw new Error(`${file.name} is larger than 15 MB.`);
          status.textContent = `Saving ${file.name}…`;
          const url = await readFile(file);
          const data = url.split(",")[1] || "";
          const asset = await saveUpload(file, data);
          if (asset.pdf) {
            const pages = asset.pages === 1 ? [0] : await choosePages(file, asset.pages);
            const name = file.name.replace(/\.[^.]+$/, "").slice(0, 120) || "Image";
            for (const number of pages) {
              await saveUpload(file, data, number,
                asset.pages > 1 ? `${name.slice(0, 105)} ${number + 1}` : name);
            }
          }
        } catch (e) {
          errors.push(e.message || String(e));
        }
      }
      error.textContent = errors.join(" ");
      search.value = "";
      await load(0);
    } finally {
      busy = false;
      uploadButton.disabled = false;
      tabImports--;
    }
  });

  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => { if (active()) load(0); }, 180);
  });
  previous.addEventListener("click", () => load(page - 1));
  next.addEventListener("click", () => load(page + 1));

  if (picking) {
    nested = el("dialog", {class: "library-dialog my-photos-picker", "aria-label": "Choose from My photos"},
      el("div", {class: "dialog-heading"}, el("h2", {}, "Choose from My photos")), root);
    dialog.append(nested);
    nested.addEventListener("cancel", (e) => {
      e.preventDefault();
      e.stopPropagation();
      finish();
    });
    nested.showModal();
  } else {
    openDialog("My photos", root);
    dialog.classList.add("library-dialog");
    dialogCleanup = () => clearTimeout(timer);
  }
  search.focus();
  status.textContent = "Loading photos…";
  try {
    const warnings = await syncPhotoLibrary();
    if (warnings.length && active()) error.textContent = warnings.join(" ");
  } catch (e) {
    if (active()) report(e);
  }
  if (active()) await load(0);
}

function photoLibraryPickerButton(onSelect, attrs = {}) {
  return el("button", {
    type: "button", class: "my-photos-choose", ...attrs,
    onclick: () => attempt(() => photoLibraryDialog({onSelect}))
  }, "Choose from My photos");
}

document.addEventListener("DOMContentLoaded", () => {
  // Restore happens asynchronously; migrate once the previous session is available.
  const start = () => {
    if (!tabsReady) {
      setTimeout(start, 300);
      return;
    }
    syncPhotoLibrary().then((warnings) => {
      if (warnings.length) toast(warnings[0], true);
    }).catch((error) => toast("Could not update My photos: " + (error.message || String(error)), true));
  };
  start();
});

/* ---------- Saving cropped and background-removed images ---------- */

const editedPhotoOptions = [
  ["project", "Only this project"],
  ["new", "Save as new image in My photos"],
  ["replace", "Replace imported photo in My photos"]
];
let editedPhotoQueue = Promise.resolve();

function hasPhotoEdits(o) {
  return !!(o && o.type === "image" && (o.crop || o.mask || o.removeWhite));
}

function editedPhotoChoice(id) {
  let touched = false;
  const select = designSelect(editedPhotoOptions,
    (editorSettings && editorSettings.editedPhotos) || "project", {id});
  select.addEventListener("change", () => { touched = true; });
  const ready = (async () => {
    try {
      await waitForSettingsChanges();
      const result = await api("/api/settings");
      if (editorSettings) editorSettings.editedPhotos = result.settings.editedPhotos;
      if (!touched) select.value = result.settings.editedPhotos || "project";
    } catch {
      // Use the last loaded setting if the current setting cannot be read.
    }
  })();
  const element = el("label", {class: "edited-photo-choice"},
    el("span", {}, "Save edited image"), select);
  return {
    element, select, ready,
    get mode() { return select.value; },
    get touched() { return touched; }
  };
}

function renderEditedPhoto(o) {
  const asset = assetPool.get(o.asset);
  const source = imageSource(o);
  if (!asset || !source) throw new Error("The image is not available.");
  const entry = images.get(o.asset);
  const original = entry ? entry.image : source;
  const sw = asset.kind === "svg" ? asset.width
    : (original.naturalWidth || original.width || asset.width);
  const sh = asset.kind === "svg" ? asset.height
    : (original.naturalHeight || original.height || asset.height);
  const crop = o.crop || {left: 0, top: 0, right: 0, bottom: 0};
  const w = sw * (1 - crop.left - crop.right);
  const h = sh * (1 - crop.top - crop.bottom);
  let scale = asset.kind === "svg" ? 1500 / Math.max(sw, sh) : 1;
  scale = Math.min(scale, 4096 / Math.max(w, h), Math.sqrt(16000000 / (w * h)));
  for (let attemptIndex = 0; attemptIndex < 5; attemptIndex++) {
    const width = Math.max(1, Math.round(w * scale));
    const height = Math.max(1, Math.round(h * scale));
    const c = cropImageCanvas(source, crop, width, height);
    const src = c.toDataURL("image/png");
    if (src.startsWith("data:image/png;base64,") && src.length < 40 * 1024 * 1024) {
      return {src, width, height, kind: "png"};
    }
    scale *= .7;
  }
  throw new Error("The edited image is too large to save to My photos.");
}

function saveEditedPhoto(o, mode, edit = "edited") {
  if (!mode || mode === "project") return Promise.resolve(null);
  let body;
  let original;
  try {
    original = assetPool.get(o.asset);
    if (!original) throw new Error("The image is not available.");
    body = {asset: renderEditedPhoto(o), mode, edit, name: o.name || "Image"};
    if (original.attribution) body.attribution = original.attribution;
  } catch (error) {
    toast("Could not save to My photos: " + (error.message || String(error)), true);
    return Promise.resolve(null);
  }
  const run = async () => {
    try {
      if (mode === "replace") {
        const warnings = await syncPhotoLibrary();
        if (warnings.length) throw new Error(warnings[0]);
      }
      body.sourceId = await photoLibraryId(original.src);
      if (!body.sourceId) throw new Error("Could not identify the original image.");
      const result = await api("/api/photos/save-edited", body);
      toast(result.mode === "replace"
        ? `Replaced “${result.name}” in My photos.`
        : `Saved “${result.name}” to My photos.`);
      return result;
    } catch (error) {
      toast("The edit is applied to this project, but My photos could not be updated: " +
        (error.message || String(error)), true);
      return null;
    }
  };
  editedPhotoQueue = editedPhotoQueue.then(run, run);
  return editedPhotoQueue;
}

function saveAppliedPhotoEdit(o, choice, edit, changed, previouslyEdited) {
  const mode = choice.mode;
  if (mode === "project") return Promise.resolve(null);
  if (!choice.touched) {
    if (!changed && !hasPhotoEdits(o)) return Promise.resolve(null);
    if (!hasPhotoEdits(o) && (mode !== "replace" || !previouslyEdited)) return Promise.resolve(null);
  }
  return saveEditedPhoto(o, mode, edit);
}

function saveEditedPhotoDialog() {
  const o = requireObject((item) => hasPhotoEdits(item), "Select a cropped image or an image with its background removed.");
  const reference = doc;
  const choice = editedPhotoChoice("edited-photo-save-mode");
  const error = el("p", {class: "dialog-error", role: "alert"});
  const preview = renderEditedPhoto(o);
  const image = el("img", {src: preview.src, alt: "Edited image", class: "design-preview"});
  openDialog("Save edited image to My photos",
    el("div", {class: "design-preview-host"}, image),
    choice.element,
    el("p", {class: "muted"}, "Replacing changes only the copy in My photos. The original file on your computer stays unchanged."),
    error,
    dialogActions("Save to My photos", () => {
      checkTarget(o, reference);
      if (choice.mode === "project") {
        throw new Error("Choose whether to save a new image or replace the imported photo.");
      }
      closeDialog();
      saveEditedPhoto(o, choice.mode, "edited");
    }, error));
  if (choice.mode === "project") {
    choice.select.value = "new";
    choice.ready.then(() => {
      if (choice.mode === "project") choice.select.value = "new";
    });
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const button = el("button", {
    type: "button", id: "save-edited-photo", class: "wide", hidden: true,
    onclick: () => attempt(saveEditedPhotoDialog)
  }, "Save edited image to My photos");
  $("image-fields").append(button);
  $("p-removeWhite").addEventListener("change", () => {
    const o = current();
    if (!o || o.type !== "image" || o.locked) return;
    const mode = (editorSettings && editorSettings.editedPhotos) || "project";
    if (mode === "project" || (!o.removeWhite && mode !== "replace")) return;
    saveEditedPhoto(o, mode, "background");
  });
});
