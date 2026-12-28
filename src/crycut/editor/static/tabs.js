"use strict";

/* ---------- Independent project tabs ---------- */

let projectTabs = [];
let activeProjectTab = null;
let tabsReady = false;
let tabBusy = false;
let tabImports = 0;
let draftQueue = Promise.resolve();
let persistedSession = null;
let draftStorageBlocked = false;
let retainedDraftTabs = [];
let draftRestoreFailures = [];
let objectClipboard = null;

function createProjectTab(name = "Untitled") {
  const next = blank();
  next.name = name;
  const serialized = JSON.stringify(next);
  return {
    id: uid(), doc: next, selected: null, multiSelection: [],
    undoStack: [], redoStack: [], baseline: serialized,
    savedState: serialized, savedName: null, zoom: 1, fit: true
  };
}

function ensureProjectTabs() {
  if (!activeProjectTab) {
    activeProjectTab = createProjectTab();
    projectTabs = [activeProjectTab];
  }
}

function captureProjectTab() {
  ensureProjectTabs();
  Object.assign(activeProjectTab, {
    doc, selected, multiSelection: [...multiSelection],
    undoStack, redoStack, baseline, savedState, savedName, zoom, fit
  });
  return activeProjectTab;
}

function tabDocument(tab) {
  return tab === activeProjectTab ? doc : tab.doc;
}

function tabDirty(tab) {
  return tab === activeProjectTab ? dirty() : JSON.stringify(tab.doc) !== tab.savedState;
}

function anyTabDirty() {
  ensureProjectTabs();
  return projectTabs.some(tabDirty);
}

let renamingProjectTab = null;
let renderingProjectTabs = false;

function renderProjectTabs() {
  const bar = $("project-tabs");
  if (!bar) return;
  ensureProjectTabs();
  const copyButton = $("copy-objects"), pasteButton = $("paste-objects");
  if (copyButton) copyButton.disabled = !selectionObjects().length;
  if (pasteButton) pasteButton.disabled = !objectClipboard;
  const signature = JSON.stringify(projectTabs.map((tab) => [
    tab.id, tabDocument(tab).name, tab === activeProjectTab, tabDirty(tab)
  ]));
  if (bar.dataset.signature === signature) return;
  bar.dataset.signature = signature;
  const focused = document.activeElement;
  const focusId = focused && bar.contains(focused) ? focused.dataset.focus : null;
  const scroll = bar.scrollLeft;
  const renaming = renamingProjectTab;
  const renameFocused = !!renaming && focused === renaming.input;
  const renameSelection = renameFocused ? [renaming.input.selectionStart, renaming.input.selectionEnd] : null;
  renderingProjectTabs = true;
  bar.replaceChildren(...projectTabs.map((tab) => {
    const project = tabDocument(tab);
    const active = tab === activeProjectTab;
    const changedTab = tabDirty(tab);
    const name = project.name || "Untitled";
    const select = el("button", {
      type: "button", class: "project-tab-select", role: "tab",
      "aria-selected": String(active), title: name + (changedTab ? " — unsaved changes" : ""),
      tabIndex: active ? 0 : -1,
      onclick: () => attempt(() => switchProjectTab(tab.id))
    }, name + (changedTab ? " •" : ""));
    select.dataset.focus = tab.id + "-select";
    select.addEventListener("keydown", (e) => {
      const index = projectTabs.indexOf(tab);
      let target = null;
      if (e.key === "ArrowRight") target = projectTabs[(index + 1) % projectTabs.length];
      if (e.key === "ArrowLeft") target = projectTabs[(index - 1 + projectTabs.length) % projectTabs.length];
      if (target) {
        e.preventDefault();
        e.stopPropagation();
        attempt(async () => {
          switchProjectTab(target.id);
          const button = [...bar.querySelectorAll('[role="tab"]')].find(
            (item) => item.dataset.focus === target.id + "-select");
          if (button) button.focus();
        });
      }
    });
    const close = el("button", {
      type: "button", class: "project-tab-close",
      "aria-label": `Close ${name}`, title: `Close ${name}`,
      onclick: () => attempt(() => closeProjectTab(tab.id))
    }, "×");
    return el("div", {
      class: "project-tab" + (active ? " active" : ""),
      "data-tab": tab.id
    }, renaming && renaming.id === tab.id ? renaming.input : select, close);
  }));
  renderingProjectTabs = false;
  if (renaming && renameFocused && renaming.input.isConnected) {
    renaming.input.focus({preventScroll: true});
    renaming.input.setSelectionRange(...renameSelection);
  }
  bar.scrollLeft = scroll;
  if (focusId) {
    const button = [...bar.querySelectorAll("button")].find((item) => item.dataset.focus === focusId);
    if (button) button.focus({preventScroll: true});
  }
  const copy = $("copy-objects"), paste = $("paste-objects");
  if (copy) copy.disabled = !selectionObjects().length;
  if (paste) paste.disabled = !objectClipboard;
}

function beginProjectTabRename(id) {
  if (renamingProjectTab) renamingProjectTab.finish(true);
  if (!switchProjectTab(id)) return;
  const tab = projectTabs.find((item) => item.id === id);
  if (!tab) return;
  const bar = $("project-tabs");
  const container = [...bar.children].find((item) => item.dataset.tab === id);
  const button = container && container.querySelector(".project-tab-select");
  if (!button) return;
  const input = el("input", {
    type: "text", class: "project-tab-rename", value: tabDocument(tab).name,
    maxLength: 80, "aria-label": "Rename project tab", autocomplete: "off"
  });
  input.style.width = `${Math.max(100, Math.min(205, button.getBoundingClientRect().width))}px`;

  const rename = {
    id, input,
    finish(save, restoreFocus = false) {
      if (renamingProjectTab !== rename) return;
      const value = input.value.trim();
      if (save && /[\x00-\x1f]/.test(value)) {
        toast("Project names cannot contain control characters.", true);
        save = false;
      }
      renamingProjectTab = null;
      if (save && value && projectTabs.includes(tab)) {
        if (tab === activeProjectTab) {
          if (doc.name !== value) {
            doc.name = value;
            $("project-name").value = value;
            commit();
          }
        } else if (tab.doc.name !== value) {
          tab.doc.name = value;
          scheduleDraft();
        }
      }
      delete bar.dataset.signature;
      renderProjectTabs();
      if (restoreFocus) {
        const currentButton = [...bar.children].find((item) => item.dataset.tab === id)
          ?.querySelector(".project-tab-select");
        if (currentButton) currentButton.focus({preventScroll: true});
      }
    }
  };
  renamingProjectTab = rename;
  button.replaceWith(input);
  input.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.isComposing) return;
    if (e.key === "Enter") {
      e.preventDefault();
      rename.finish(true, true);
    } else if (e.key === "Escape") {
      e.preventDefault();
      rename.finish(false, true);
    }
  });
  input.addEventListener("blur", () => {
    if (!renderingProjectTabs) rename.finish(true);
  });
  input.focus({preventScroll: true});
  input.select();
}

$("project-tabs").addEventListener("dblclick", (e) => {
  const button = e.target.closest(".project-tab-select");
  if (!button) return;
  const container = button.closest(".project-tab");
  if (container) {
    e.preventDefault();
    beginProjectTabRename(container.dataset.tab);
  }
});

function canSwitchProjectTabs() {
  if (!tabsReady) {
    toast("Wait for the previous session to finish loading.", true);
    return false;
  }
  if (tabBusy || tabImports || nativeBusy) {
    toast("Wait for the current operation to finish before switching tabs.", true);
    return false;
  }
  if (gesture || marquee || document.body.classList.contains("reordering-layers")) return false;
  return true;
}

function flushProjectInput() {
  const active = document.activeElement;
  if (active && active.matches && active.matches("input, textarea, select") && !dialog.contains(active)) {
    active.blur();
  }
  if (state() !== baseline) commit();
}

function activateProjectTab(tab) {
  activeProjectTab = tab;
  doc = tab.doc;
  selected = tab.selected;
  multiSelection = [...tab.multiSelection];
  undoStack = tab.undoStack;
  redoStack = tab.redoStack;
  baseline = tab.baseline;
  savedState = tab.savedState;
  savedName = tab.savedName;
  zoom = tab.zoom || 1;
  fit = tab.fit !== false;
  $("project-name").value = doc.name;
  revision++;
  sync();
  resizeCanvas();
  schedulePreview();
  scheduleDraft();
  const bar = $("project-tabs");
  const button = [...bar.children].find((item) => item.dataset.tab === tab.id);
  if (button) {
    const outer = bar.getBoundingClientRect(), inner = button.getBoundingClientRect();
    if (inner.left < outer.left) bar.scrollLeft -= outer.left - inner.left;
    else if (inner.right > outer.right) bar.scrollLeft += inner.right - outer.right;
  }
}

function switchProjectTab(id) {
  ensureProjectTabs();
  if (activeProjectTab.id === id) return true;
  if (!canSwitchProjectTabs()) return false;
  const target = projectTabs.find((tab) => tab.id === id);
  if (!target) return false;
  flushProjectInput();
  if (renamingProjectTab) renamingProjectTab.finish(true);
  captureProjectTab();
  activateProjectTab(target);
  return true;
}

function nextProjectName(base = "Untitled") {
  const names = new Set(projectTabs.map((tab) => tabDocument(tab).name));
  if (base !== "Untitled" && !names.has(base)) return base;
  if (!names.has(base)) return base;
  for (let i = 2; ; i++) {
    const suffix = ` ${i}`;
    const name = base.slice(0, 80 - suffix.length) + suffix;
    if (!names.has(name)) return name;
  }
}

function newProjectTab() {
  if (!canSwitchProjectTabs()) return false;
  flushProjectInput();
  captureProjectTab();
  const tab = createProjectTab(nextProjectName());
  projectTabs.push(tab);
  activateProjectTab(tab);
  return true;
}

function pristineProjectTab() {
  return !savedName && !dirty() && !doc.objects.length && !undoStack.length &&
    !redoStack.length && doc.name === "Untitled";
}

async function openProjectTab(project, storedName = null) {
  if (!canSwitchProjectTabs()) return;
  flushProjectInput();
  if (storedName) {
    const existing = projectTabs.find((tab) =>
      (tab === activeProjectTab ? savedName : tab.savedName) === storedName);
    if (existing) {
      switchProjectTab(existing.id);
      return;
    }
  }
  tabBusy = true;
  try {
    const prepared = await prepareProject(project, storedName);
    captureProjectTab();
    if (pristineProjectTab()) {
      projectTabs[projectTabs.indexOf(activeProjectTab)] = prepared;
    } else {
      projectTabs.push(prepared);
    }
    activateProjectTab(prepared);
  } finally {
    tabBusy = false;
  }
}

function closeProjectChoice(name) {
  return new Promise((resolve) => {
    openDialog("Close project tab?",
      el("p", {}, `“${name}” has unsaved changes. Closing this tab will discard its draft. Previously saved projects will remain available.`),
      el("div", {class: "dialog-actions"},
        el("button", {onclick: () => closeDialog("cancel")}, "Cancel"),
        el("button", {class: "danger", id: "tab-discard", onclick: () => closeDialog("discard")}, "Discard and close"),
        el("button", {class: "primary", id: "tab-save", onclick: () => closeDialog("save")}, "Save and close")));
    dialogResolve = resolve;
  });
}

async function closeProjectTab(id) {
  if (!canSwitchProjectTabs()) return;
  if (!switchProjectTab(id)) return;
  flushProjectInput();
  const tab = activeProjectTab;
  if (dirty()) {
    const choice = await closeProjectChoice(doc.name);
    if (choice === "save") {
      await saveProject();
      if (dirty()) return;
    } else if (choice !== "discard") {
      return;
    }
  }
  if (!canSwitchProjectTabs() || activeProjectTab !== tab) return;
  captureProjectTab();
  try {
    const warnings = await syncPhotoLibrary();
    if (warnings.length) throw new Error(warnings[0]);
  } catch (error) {
    toast(error.message || String(error), true);
  }
  if (!canSwitchProjectTabs() || activeProjectTab !== tab) return;
  captureProjectTab();
  const previousTabs = [...projectTabs];
  const index = projectTabs.indexOf(tab);
  projectTabs.splice(index, 1);
  if (!projectTabs.length) projectTabs.push(createProjectTab());
  activateProjectTab(projectTabs[Math.min(index, projectTabs.length - 1)]);
  try {
    await persistDrafts();
  } catch (error) {
    captureProjectTab();
    projectTabs = previousTabs;
    activateProjectTab(tab);
    throw new Error("Could not save drafts, so the tab remains open. " + (error.message || String(error)));
  }
}

/* ---------- Session drafts ---------- */

function serializeTab(tab) {
  if (tab === activeProjectTab) return serializeProject();
  const {assets, masks} = collectAssets(tab.doc.objects);
  const project = {...JSON.parse(JSON.stringify(tab.doc)), assets, curvedTextLayout: 2};
  if (Object.keys(masks).length) project.masks = masks;
  return project;
}

function sessionSignature() {
  ensureProjectTabs();
  return JSON.stringify({
    active: activeProjectTab.id,
    tabs: projectTabs.map((tab) => {
      const active = tab === activeProjectTab;
      return [
        tab.id, JSON.stringify(tabDocument(tab)),
        active ? savedState : tab.savedState,
        active ? savedName : tab.savedName
      ];
    })
  });
}

function sessionDraft() {
  captureProjectTab();
  const tabs = projectTabs.map((tab) => ({
    id: tab.id,
    project: serializeTab(tab),
    dirty: tabDirty(tab),
    savedName: tab.savedName || null
  }));
  const active = tabs.find((tab) => tab.id === activeProjectTab.id);
  return {
    project: active.project,
    dirty: active.dirty,
    savedName: active.savedName,
    sessionVersion: 2,
    activeTab: activeProjectTab.id,
    tabs: [...tabs, ...retainedDraftTabs.map((entry) => {
      const stored = {...entry};
      delete stored.restoreError;
      return stored;
    })]
  };
}

function persistDrafts() {
  clearTimeout(draftTimer);
  const write = async () => {
    if (!tabsReady) throw new Error("The previous session has not finished loading.");
    if (draftStorageBlocked) {
      throw new Error("The previous session could not be read. Its stored draft has been preserved.");
    }
    const signature = sessionSignature();
    const value = sessionDraft();
    try {
      await draftDB("readwrite", value);
      persistedSession = signature;
    } catch (error) {
      persistedSession = null;
      throw error;
    }
  };
  const result = draftQueue.then(write, write);
  draftQueue = result.catch(() => {});
  return result;
}

async function restoreProjectTabs() {
  try {
    const draft = await draftDB("readonly");
    if (draft) {
      let entries;
      if (draft.sessionVersion === 2) {
        if (!Array.isArray(draft.tabs)) {
          throw new Error("The stored session does not contain any project tabs.");
        }
        entries = draft.tabs;
      } else if (draft.project && (draft.dirty || draft.project.objects.length)) {
        entries = [{id: uid(), project: draft.project, dirty: draft.dirty, savedName: draft.savedName}];
      } else {
        entries = [];
      }
      const restored = [];
      const failures = [];
      for (const entry of entries) {
        try {
          const tab = await prepareProject(entry.project, entry.savedName || null);
          if (typeof entry.id === "string" && !restored.some((item) => item.id === entry.id)) tab.id = entry.id;
          if (entry.dirty) tab.savedState = "";
          else tab.savedState = JSON.stringify(tab.doc);
          restored.push(tab);
        } catch (error) {
          entry.restoreError = error.message || String(error);
          retainedDraftTabs.push(entry);
          failures.push(`${entry && entry.project && entry.project.name || "Untitled"}: ${entry.restoreError}`);
        }
      }
      if (restored.length) {
        projectTabs = restored;
        activateProjectTab(restored.find((tab) => tab.id === draft.activeTab) || restored[0]);
      } else if (retainedDraftTabs.length) {
        draftStorageBlocked = true;
      }
      if (failures.length) {
        // Keep the draft and list it under Settings → Stored drafts. A launch
        // toast would repeat until the user deletes or restores that draft.
        draftRestoreFailures = failures;
      }
    }
  } catch (error) {
    draftStorageBlocked = true;
    toast("Could not restore the previous session: " + (error.message || String(error)), true);
  } finally {
    tabsReady = true;
    sync();
  }
}

async function prepareToQuit() {
  const j = await api("/api/job");
  if (j.job && j.job.active) return {active: true};
  if (gesture) endGesture(null);
  if (marquee) finishMarquee();
  flushProjectInput();
  await persistDrafts();
  // Include any edits made while the draft was being written.
  for (let i = 0; persistedSession !== sessionSignature() && i < 3; i++) {
    await persistDrafts();
  }
  if (persistedSession !== sessionSignature()) {
    throw new Error("The projects changed while drafts were being saved. Try quitting again.");
  }
  let automatic = false;
  try {
    await waitForSettingsChanges();
    const result = await api("/api/settings");
    automatic = result.settings.keepDraftsOnQuit === true;
  } catch (error) {
    // If the preference cannot be read, keep the normal confirmation.
  }
  if (persistedSession !== sessionSignature()) {
    await persistDrafts();
    if (persistedSession !== sessionSignature()) {
      throw new Error("The projects changed while drafts were being saved. Try quitting again.");
    }
  }
  if (tabImports || nativeBusy || tabBusy) {
    throw new Error("An import or project operation is still running. Wait for it to finish before quitting.");
  }
  return {active: false, dirty: anyTabDirty(), automatic};
}

async function saveAllProjectTabs() {
  const original = activeProjectTab.id;
  for (const tab of [...projectTabs]) {
    if (!tabDirty(tab)) continue;
    if (!switchProjectTab(tab.id)) return false;
    await saveProject();
    if (dirty()) return false;
  }
  if (projectTabs.some((tab) => tab.id === original)) switchProjectTab(original);
  await persistDrafts();
  return !anyTabDirty();
}

/* ---------- Copy and paste between projects ---------- */

function copySelectedObjects() {
  const chosen = new Set(selectionObjects().map((o) => o.id));
  const objects = doc.objects.filter((o) => chosen.has(o.id));
  if (!objects.length) return false;
  const {assets, masks} = collectAssets(objects);
  objectClipboard = {
    objects: structuredClone(objects),
    assets: structuredClone(assets),
    masks: {...masks},
    sourceTab: activeProjectTab.id,
    token: `Open Krikut Design Space objects ${uid()}`,
    pastes: 0
  };
  renderProjectTabs();
  return true;
}

function cutSelectedObjects() {
  const objects = selectionObjects();
  if (!objects.length) return false;
  if (objects.some((o) => o.locked)) {
    toast("Unlock this layer before cutting it.", true);
    return false;
  }
  if (!copySelectedObjects()) return false;
  remove();
  return true;
}

async function pasteObjects() {
  if (!objectClipboard) return;
  const clipboard = objectClipboard;
  if (!canAdd(clipboard.objects.length)) return;
  const target = activeProjectTab;
  const assetMap = new Map(), maskMap = new Map();
  const loadedAssets = [], loadedMasks = [];
  for (const [id, asset] of Object.entries(clipboard.assets)) {
    const next = uid();
    await loadImage(next, asset);
    assetMap.set(id, next);
    loadedAssets.push([next, structuredClone(asset)]);
  }
  for (const [id, src] of Object.entries(clipboard.masks)) {
    const next = uid();
    maskMap.set(id, next);
    loadedMasks.push([next, await loadMask(src)]);
  }
  if (activeProjectTab !== target) throw new Error("The project changed. Paste the objects again.");
  if (!canAdd(clipboard.objects.length)) return;

  const same = clipboard.sourceTab === target.id;
  const offset = same ? 4 * (clipboard.pastes + 1) : 0;
  const copies = structuredClone(clipboard.objects);
  const groups = new Map();
  walkObjects(copies, (o) => {
    o.id = uid();
    if (o.groups) {
      o.groups = o.groups.map((group) => {
        if (!groups.has(group)) groups.set(group, uid());
        return groups.get(group);
      });
    }
    if (o.type === "image") {
      o.asset = assetMap.get(o.asset);
      if (o.mask) o.mask = maskMap.get(o.mask);
      if (o.effect) o.effect.asset = assetMap.get(o.effect.asset);
    }
    if (o.fillStyle && o.fillStyle.type === "photo") {
      o.fillStyle.asset = assetMap.get(o.fillStyle.asset);
    }
  });
  for (const o of copies) {
    o.x = clamp(o.x + offset, -500, 500);
    o.y = clamp(o.y + offset, -500, 500);
    o.locked = false;
  }
  for (const [id, asset] of loadedAssets) assetPool.set(id, asset);
  for (const [id, mask] of loadedMasks) maskPool.set(id, mask);
  doc.objects.push(...copies);
  clipboard.pastes++;
  setSelection(copies.map((o) => o.id));
  commit();
}

function clipboardEditing(e) {
  const target = e.target;
  return dialog.open || (target && target.closest &&
    target.closest("input, textarea, select, [contenteditable=true]"));
}

function nativeClipboard(action) {
  const target = document.activeElement;
  if (clipboardEditing({target})) return false;
  if (action === "paste") {
    if (!objectClipboard) return false;
    attempt(pasteObjects);
    return true;
  }
  if (window.getSelection && String(window.getSelection()).length) return false;
  if (action === "copy") return copySelectedObjects();
  if (action === "cut") {
    if (!selectionObjects().length) return false;
    cutSelectedObjects();
    return true;
  }
  return false;
}

document.addEventListener("copy", (e) => {
  if (clipboardEditing(e)) return;
  if (window.getSelection && String(window.getSelection()).length) return;
  if (copySelectedObjects()) {
    e.preventDefault();
    if (e.clipboardData) e.clipboardData.setData("text/plain", objectClipboard.token);
  }
});
document.addEventListener("cut", (e) => {
  if (clipboardEditing(e)) return;
  if (window.getSelection && String(window.getSelection()).length) return;
  if (cutSelectedObjects()) {
    e.preventDefault();
    if (e.clipboardData) e.clipboardData.setData("text/plain", objectClipboard.token);
  }
});
document.addEventListener("paste", (e) => {
  if (clipboardEditing(e)) return;
  const text = e.clipboardData ? e.clipboardData.getData("text/plain") : "";
  if (objectClipboard && (!text || text === objectClipboard.token)) {
    e.preventDefault();
    attempt(pasteObjects);
  }
});

$("new-tab").onclick = () => attempt(newProjectTab);
$("copy-objects").onclick = () => copySelectedObjects();
$("paste-objects").onclick = () => attempt(pasteObjects);

function storedDraftEntries(draft) {
  if (!draft) return [];
  if (draft.sessionVersion === 2 && Array.isArray(draft.tabs)) return draft.tabs;
  if (draft.project) {
    return [{
      id: typeof draft.id === "string" ? draft.id : "legacy-draft",
      project: draft.project,
      dirty: draft.dirty,
      savedName: draft.savedName
    }];
  }
  return [];
}

function formatDraftSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

async function listStoredDrafts() {
  const draft = await draftDB("readonly");
  const openIds = new Set(projectTabs.map((tab) => tab.id));
  const failed = new Map(retainedDraftTabs.map((entry) => [
    entry.id, entry.restoreError || "Could not restore this draft."
  ]));
  return storedDraftEntries(draft).map((entry, index) => {
    const id = typeof entry.id === "string" ? entry.id : `draft-${index}`;
    let status = "Stored";
    if (failed.has(entry.id)) status = "Could not restore";
    else if (openIds.has(entry.id)) status = "Open";
    let bytes = 0;
    try { bytes = JSON.stringify(entry).length; } catch { bytes = 0; }
    return {
      id,
      name: (entry.project && entry.project.name) || "Untitled",
      bytes,
      dirty: !!entry.dirty,
      status,
      error: failed.get(entry.id) || ""
    };
  });
}

async function deleteStoredDraft(id) {
  const target = (await listStoredDrafts()).find((entry) => entry.id === id);
  if (!target) throw new Error("That draft is no longer stored.");
  const confirmed = await confirmAction(
    "Delete draft?",
    `Delete the stored draft “${target.name}”? This cannot be undone. Saved projects and photos will stay.`,
    "Delete draft"
  );
  if (!confirmed) return false;
  retainedDraftTabs = retainedDraftTabs.filter((entry) => entry.id !== id);
  draftRestoreFailures = retainedDraftTabs.map((entry) =>
    `${(entry.project && entry.project.name) || "Untitled"}: ${entry.restoreError || "Could not restore this draft."}`);
  const openIndex = projectTabs.findIndex((tab) => tab.id === id);
  if (openIndex >= 0) {
    captureProjectTab();
    projectTabs.splice(openIndex, 1);
    if (!projectTabs.length) projectTabs.push(createProjectTab());
    activateProjectTab(projectTabs[Math.min(openIndex, projectTabs.length - 1)]);
  }
  draftStorageBlocked = false;
  await persistDrafts();
  return true;
}

function renderStoredDrafts(host) {
  host.replaceChildren(el("p", {class: "muted"}, "Loading stored drafts…"));
  listStoredDrafts().then((drafts) => {
    if (!host.isConnected) return;
    const intro = el("p", {},
      "These are the project drafts kept for the next launch. Deleting a draft does not delete a saved project or photos.");
    if (!drafts.length) {
      host.replaceChildren(intro, el("p", {class: "muted", id: "stored-drafts-empty"}, "No stored drafts."));
      return;
    }
    host.replaceChildren(intro, el("div", {class: "stored-drafts", id: "stored-drafts-list"},
      ...drafts.map((draft) => el("div", {class: "stored-draft", "data-draft-id": draft.id},
        el("div", {},
          el("strong", {}, draft.name),
          el("small", {}, `${draft.status} · ${formatDraftSize(draft.bytes)}${draft.dirty ? " · Unsaved changes" : ""}`),
          draft.error ? el("small", {}, draft.error) : null),
        el("button", {
          type: "button", class: "danger", "data-delete-draft": draft.id,
          onclick: () => attempt(async () => {
            if (await deleteStoredDraft(draft.id)) {
              closeDialog();
              await settingsDialog("drafts");
            }
          })
        }, "Delete draft")))));
  }).catch((error) => {
    if (!host.isConnected) return;
    host.replaceChildren(el("p", {class: "settings-error", role: "alert"},
      "Could not read stored drafts. The draft file was left unchanged. " + (error.message || String(error))));
  });
}

window.addEventListener("pagehide", () => {
  if (tabsReady && !draftStorageBlocked && persistedSession !== sessionSignature()) {
    persistDrafts().catch(() => {});
  }
});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden" && tabsReady && !draftStorageBlocked &&
      persistedSession !== sessionSignature()) {
    persistDrafts().catch(() => {});
  }
});
