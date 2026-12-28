"use strict";

/* ---------- Persistent editor settings ---------- */

const settingsSections = [];
let editorSettings = null;
const pendingSettingsChanges = new Set();

function changeEditorSettings(body) {
  const request = api("/api/settings", body);
  pendingSettingsChanges.add(request);
  const done = () => pendingSettingsChanges.delete(request);
  request.then(done, done);
  return request;
}

async function waitForSettingsChanges() {
  while (pendingSettingsChanges.size) {
    await Promise.allSettled([...pendingSettingsChanges]);
  }
}

function registerSettingsSection(id, title, render) {
  settingsSections.push({id, title, render});
}

const repositoryTypes = {
  bundled: "Included offline collection",
  wikimedia: "Online search",
  met: "Online search",
  folder: "Local folder",
  github: "GitHub repository",
  catalog: "Online image catalog"
};

const editorThemes = [
  {id: "default", name: "Default", bg: "#e2e7e8", header: "#20343b", panel: "#f8f9f9", accent: "#087f78"},
  {id: "dark", name: "Dark", bg: "#15191b", header: "#0e1112", panel: "#2b3437", accent: "#6fd3c7"},
  {id: "blue", name: "Ocean blue", bg: "#e0e9f2", header: "#203047", panel: "#f7faff", accent: "#2864b4"},
  {id: "purple", name: "Lavender", bg: "#eae4f2", header: "#352746", panel: "#fcf9ff", accent: "#7950b0"},
  {id: "rose", name: "Rose", bg: "#f2e4eb", header: "#472637", panel: "#fff8fb", accent: "#ae4278"},
  {id: "warm", name: "Warm sand", bg: "#eee5d6", header: "#46382a", panel: "#fffaf0", accent: "#a65d24"},
  {id: "midnight", name: "Midnight blue", bg: "#111a2a", header: "#0b1220", panel: "#25344b", accent: "#79b0ff"}
];

function applyEditorTheme(theme) {
  const id = editorThemes.some((t) => t.id === theme) ? theme : "default";
  document.documentElement.dataset.theme = id;
}

function applyEditorSettings(value) {
  editorSettings = value;
  applyEditorTheme(value.theme);
  $("snap").checked = !!value.snapToGrid;
  $("show-cuts").checked = !!value.showCutOutlines;
  draw();
}

async function saveEditorSetting(key, value) {
  const result = await changeEditorSettings({action: "set", settings: {[key]: value}});
  applyEditorSettings(result.settings);
  return result.settings;
}

registerSettingsSection("general", "General", (context) => {
  const enabled = !!context.value.keepDraftsOnQuit;
  const input = el("input", {
    type: "checkbox", id: "setting-keepDraftsOnQuit", checked: enabled,
    "aria-describedby": "keep-drafts-description"
  });
  input.addEventListener("change", () =>
    context.change({action: "set", settings: {keepDraftsOnQuit: input.checked}}));
  return el("div", {class: "settings-closing"},
    el("h4", {}, "When closing the app or window"),
    el("label", {class: "check settings-check settings-draft-check"}, input,
      el("strong", {}, "Automatically keep drafts when closing")),
    el("p", {id: "keep-drafts-description"},
      enabled
        ? "On: all open projects are saved as drafts and the editor closes without asking. Your drafts reopen next time."
        : "Off: the editor asks whether to save your projects or keep drafts before closing with unsaved changes."));
});

registerSettingsSection("drafts", "Stored drafts", () => {
  const host = el("div", {id: "stored-drafts"});
  renderStoredDrafts(host);
  return host;
});

registerSettingsSection("edited-photos", "My photos", (context) => {
  const value = context.value.editedPhotos || "project";
  const options = [
    ["project", "Only apply edits to the project", "Keep My photos unchanged unless you choose to save an edited image."],
    ["new", "Automatically save as a new image", "Add each cropped or background-removed image to My photos and keep the imported photo."],
    ["replace", "Automatically replace the imported photo", "Replace the imported photo in My photos when you apply a crop or remove its background."]
  ].map(([id, title, description]) => {
    const input = el("input", {
      type: "radio", name: "edited-photos", id: `setting-editedPhotos-${id}`,
      value: id, checked: value === id
    });
    input.addEventListener("change", () => {
      if (input.checked) context.change({action: "set", settings: {editedPhotos: id}});
    });
    return el("label", {class: "check edited-photo-setting"}, input,
      el("span", {}, el("strong", {}, title), el("small", {class: "muted"}, description)));
  });
  return el("div", {role: "radiogroup", "aria-label": "Saving edited photos"},
    el("h4", {}, "Cropped and background-removed images"),
    ...options,
    el("p", {class: "muted"},
      "This setting is shared by the Mac app and web editor. Replacing changes only the copy in My photos. Original files on your computer and images already in other projects stay unchanged."));
});

registerSettingsSection("appearance", "Appearance", (context) => {
  const currentTheme = context.value.theme || "default";
  const options = el("div", {class: "theme-options", role: "radiogroup", "aria-label": "Color theme"});
  for (const theme of editorThemes) {
    const input = el("input", {
      type: "radio", name: "editor-theme", id: `setting-theme-${theme.id}`,
      value: theme.id, checked: currentTheme === theme.id
    });
    input.addEventListener("change", () => {
      if (input.checked) context.change({action: "set", settings: {theme: theme.id}});
    });
    const preview = el("span", {class: "theme-preview", "aria-hidden": "true"},
      el("span"), el("span", {}, el("i"), el("i")));
    preview.style.setProperty("--preview-bg", theme.bg);
    preview.style.setProperty("--preview-header", theme.header);
    preview.style.setProperty("--preview-panel", theme.panel);
    preview.style.setProperty("--preview-accent", theme.accent);
    options.append(el("label", {class: "theme-option"}, preview,
      el("span", {class: "theme-name"}, input, theme.name)));
  }
  return el("div", {}, options,
    el("p", {class: "muted"}, "The theme changes the editor interface and is shared by the Mac app and web editor. Your sticker sheet keeps its own colors."));
});

registerSettingsSection("image-repositories", "Image repositories", (context) => {
  const list = el("div", {class: "settings-list", id: "repository-list"});
  for (const repo of context.value.imageRepositories) {
    const details = el("div", {class: "settings-details"},
      el("strong", {}, repo.name),
      el("small", {}, repositoryTypes[repo.type] +
        (["folder", "github", "catalog"].includes(repo.type) ? ` · ${repo.location}` : "")));
    const removeButton = el("button", {
      type: "button", class: "repository-remove",
      "aria-label": `Remove ${repo.name}`,
      onclick: () => context.change({action: "remove", id: repo.id})
    }, "Remove");
    list.append(el("div", {class: "settings-row", "data-repository": repo.id}, details, removeButton));
  }
  if (!context.value.imageRepositories.length) {
    list.append(el("p", {class: "muted"}, "No image repositories. Add one below."));
  }

  const type = designSelect([
    ["folder", "Local folder"],
    ["github", "GitHub repository"],
    ["catalog", "Online image catalog"]
  ], "folder", {id: "repository-type"});
  const name = designInput("text", "", {id: "repository-name", maxLength: 100, placeholder: "My images"});
  const location = designInput("text", "", {id: "repository-location", maxLength: 2000});
  const license = designInput("text", "", {id: "repository-license", maxLength: 300, placeholder: "Optional, e.g. CC0-1.0"});
  const creator = designInput("text", "", {id: "repository-creator", maxLength: 300, placeholder: "Optional"});
  const help = el("p", {class: "muted", id: "repository-help"});
  const locationLabel = el("span", {}, "Folder path");

  function updateType() {
    if (type.value === "folder") {
      locationLabel.textContent = "Folder path";
      location.placeholder = "/Users/Shared/Images";
      help.textContent = "PNG, JPEG, and SVG images in this folder and its subfolders.";
    } else if (type.value === "github") {
      locationLabel.textContent = "GitHub address";
      location.placeholder = "https://github.com/owner/repository";
      help.textContent = "A public GitHub repository. To use a subfolder, enter its /tree/branch/folder address.";
    } else {
      locationLabel.textContent = "Catalog address";
      location.placeholder = "https://example.com/images.json";
      help.textContent = 'An HTTPS JSON catalog: {"images": [{"name": "Cat", "url": "cat.png", "license": "CC0-1.0"}]}.';
    }
  }
  type.addEventListener("change", updateType);
  updateType();

  const add = el("button", {id: "repository-add", type: "submit", class: "primary"}, "Add repository");
  const form = el("form", {class: "settings-form", id: "repository-form"},
    el("h4", {}, "Add image repository"),
    el("div", {class: "settings-fields"},
      designField("Type", type),
      designField("Name", name),
      el("label", {class: "settings-wide"}, locationLabel, location),
      designField("License", license),
      designField("Creator", creator)),
    help,
    el("div", {class: "settings-form-actions"}, add));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    context.change({
      action: "add",
      repository: {
        type: type.value, name: name.value, location: location.value,
        license: license.value, creator: creator.value
      }
    });
  });

  const section = el("div", {}, list, form);
  const missing = context.builtins.filter((builtin) =>
    !context.value.imageRepositories.some((repo) => repo.id === builtin.id));
  if (missing.length) {
    const restore = designSelect(missing.map((repo) => [repo.id, repo.name]), missing[0].id,
      {id: "repository-restore-choice", "aria-label": "Removed built-in repository"});
    section.append(el("div", {class: "settings-restore"},
      restore,
      el("button", {
        type: "button", id: "repository-restore",
        onclick: () => context.change({action: "restore", id: restore.value})
      }, "Restore built-in repository")));
  }
  return section;
});

registerSettingsSection("editor", "Editor", (context) => {
  const controls = [
    ["snapToGrid", "Snap to grid"],
    ["showCutOutlines", "Show cut outlines"]
  ].map(([key, label]) => {
    const input = el("input", {type: "checkbox", id: `setting-${key}`, checked: !!context.value[key]});
    input.addEventListener("change", () =>
      context.change({action: "set", settings: {[key]: input.checked}}));
    return el("label", {class: "check settings-check"}, input, label);
  });
  return el("div", {}, ...controls);
});

async function settingsDialog(initialSection = null) {
  await waitForSettingsChanges();
  const initial = await api("/api/settings");
  let value = initial.settings;
  let active = settingsSections.some((s) => s.id === initialSection)
    ? initialSection : settingsSections[0].id;
  const nav = el("nav", {class: "settings-nav", "aria-label": "Settings sections"});
  const content = el("div", {class: "settings-content"});
  const error = el("p", {class: "settings-error", role: "alert", id: "settings-error"});
  const status = el("span", {class: "muted", role: "status", id: "settings-status"}, "Changes are saved automatically.");
  const root = el("div", {class: "settings-layout"}, nav,
    el("div", {class: "settings-main"}, error, content));
  let queue = Promise.resolve();

  const context = {
    value,
    builtins: initial.builtins,
    change(body) {
      const next = queue.then(() => this.apply(body));
      queue = next.catch(() => {});
      pendingSettingsChanges.add(next);
      const done = () => pendingSettingsChanges.delete(next);
      next.then(done, done);
      return next;
    },
    async apply(body) {
      error.textContent = "";
      try {
        const result = await changeEditorSettings(body);
        value = result.settings;
        context.value = value;
        applyEditorSettings(value);
        status.textContent = "Settings saved.";
        render();
        if (body.settings && body.settings.theme) {
          const input = $(`setting-theme-${value.theme}`);
          if (input) input.focus({preventScroll: true});
        }
      } catch (e) {
        error.textContent = e.message || String(e);
        for (const key of ["snapToGrid", "showCutOutlines", "keepDraftsOnQuit"]) {
          const input = $(`setting-${key}`);
          if (input) input.checked = !!value[key];
        }
        for (const [id] of editedPhotoOptions) {
          const input = $(`setting-editedPhotos-${id}`);
          if (input) input.checked = (value.editedPhotos || "project") === id;
        }
        for (const theme of editorThemes) {
          const input = $(`setting-theme-${theme.id}`);
          if (input) input.checked = (value.theme || "default") === theme.id;
        }
      }
    }
  };

  function render() {
    nav.replaceChildren(...settingsSections.map((section) => el("button", {
      type: "button",
      class: section.id === active ? "active" : "",
      "aria-current": section.id === active ? "page" : "false",
      onclick: () => { active = section.id; error.textContent = ""; render(); }
    }, section.title)));
    const section = settingsSections.find((s) => s.id === active);
    content.replaceChildren(el("h3", {}, section.title), section.render(context));
  }
  render();
  openDialog("Settings", root,
    el("div", {class: "dialog-actions settings-footer"}, status,
      el("button", {type: "button", class: "primary", onclick: () => closeDialog()}, "Done")));
  dialog.classList.add("library-dialog");
}

$("settings").addEventListener("click", () => attempt(() => settingsDialog()));

for (const [id, key] of [["snap", "snapToGrid"], ["show-cuts", "showCutOutlines"]]) {
  $(id).addEventListener("change", () => attempt(() => saveEditorSetting(key, $(id).checked)));
}

api("/api/settings").then((result) => applyEditorSettings(result.settings))
  .catch((error) => toast(error.message || String(error), true));

let refreshingTheme = false;
async function refreshSharedTheme() {
  if (refreshingTheme || pendingSettingsChanges.size || document.visibilityState === "hidden") return;
  refreshingTheme = true;
  try {
    const result = await api("/api/settings");
    if (pendingSettingsChanges.size) return;
    const theme = result.settings.theme || "default";
    if (document.documentElement.dataset.theme !== theme) {
      applyEditorTheme(theme);
      for (const item of editorThemes) {
        const input = $(`setting-theme-${item.id}`);
        if (input) input.checked = item.id === theme;
      }
    }
    if (editorSettings) {
      editorSettings.theme = theme;
      editorSettings.editedPhotos = result.settings.editedPhotos || "project";
    }
  } catch (error) {
    // Keep the current theme while the local editor is unavailable.
  } finally {
    refreshingTheme = false;
  }
}
window.addEventListener("focus", refreshSharedTheme);
document.addEventListener("visibilitychange", refreshSharedTheme);
setInterval(refreshSharedTheme, 3000);
