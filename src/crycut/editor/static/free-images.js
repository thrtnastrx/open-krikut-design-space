"use strict";

/* ---------- Free image library ---------- */

function imageSourceLink(url, label) {
  if (typeof url === "string" && /^https:\/\//i.test(url)) {
    return el("a", {href: url, target: "_blank", rel: "noopener noreferrer"}, label);
  }
  return el("span", {}, label);
}

async function freeImagesDialog(initialRepository = null) {
  const {settings} = await api("/api/settings");
  const repositories = settings.imageRepositories;
  const bundled = repositories.filter((repo) => repo.type === "bundled");
  const options = [];
  if (bundled.length) options.push(["all", "All included images"]);
  for (const repo of repositories) options.push([repo.id, repo.name]);

  if (!options.length) {
    openDialog("Free images",
      el("p", {}, "No image repositories are configured."),
      el("div", {class: "dialog-actions"},
        el("button", {type: "button", class: "primary", onclick: () => attempt(() => settingsDialog("image-repositories"))}, "Open Settings")));
    return;
  }

  const initial = options.some(([id]) => id === initialRepository) ? initialRepository : options[0][0];
  const source = designSelect(options, initial, {id: "image-source", "aria-label": "Image repository"});
  const search = el("input", {
    id: "image-search", type: "search", placeholder: "Search images",
    "aria-label": "Search images", maxLength: 200, autocomplete: "off"
  });
  const submit = el("button", {type: "submit", id: "image-search-submit", class: "primary"}, "Search");
  const form = el("form", {class: "library-toolbar image-search-form"}, source, search, submit);
  const status = el("p", {class: "muted", id: "image-status", role: "status"});
  const grid = el("div", {class: "library-grid image-grid", id: "image-grid"});
  const details = el("div", {class: "image-details", id: "image-details", hidden: true});
  const previous = el("button", {type: "button", id: "image-previous"}, "Previous");
  const next = el("button", {type: "button", id: "image-next"}, "Next");
  const pageLabel = el("span", {class: "muted"});
  const pagination = el("div", {class: "image-pagination"}, previous, pageLabel, next);
  let sequence = 0;
  let page = 0;
  let timer = null;
  let inserting = false;

  const root = el("div", {class: "free-images"},
    form,
    el("div", {class: "library-toolbar image-secondary"},
      el("button", {type: "button", class: "link", id: "image-manage",
        onclick: () => attempt(() => settingsDialog("image-repositories"))}, "Manage repositories"),
      el("button", {type: "button", class: "link", id: "image-licenses",
        onclick: () => attempt(showLicenses)}, "Licenses")),
    status, details, grid, pagination);

  function active() { return dialog.open && root.isConnected; }
  function online() {
    const repo = repositories.find((item) => item.id === source.value);
    return !!repo && ["wikimedia", "met"].includes(repo.type);
  }

  function showDetails(item) {
    const a = item.attribution || {};
    const add = el("button", {type: "button", class: "primary", id: "image-add"}, "Add to sheet");
    add.addEventListener("click", async () => {
      if (inserting) return;
      inserting = true;
      add.disabled = true;
      add.textContent = "Adding…";
      const reference = doc;
      try {
        if (!canAdd()) return;
        const {asset} = await api("/api/images/get", {repository: item.repository, id: item.id});
        if (!active()) return;
        if (doc !== reference) throw new Error("The project changed. Choose the image again.");
        await addImportedAsset(asset, item.name);
        if (active()) closeDialog();
      } catch (e) {
        status.textContent = e.message || String(e);
      } finally {
        inserting = false;
        add.disabled = false;
        add.textContent = "Add to sheet";
      }
    });
    const info = el("div", {class: "image-details-info"},
      el("strong", {}, item.name),
      el("p", {}, imageSourceLink(a.url, a.source || item.source),
        a.creator ? ` · ${a.creator}` : "",
        " · ", imageSourceLink(a.licenseUrl, a.license || "License not specified")));
    details.replaceChildren(el("img", {src: item.thumbnail, alt: ""}), info, add);
    details.hidden = false;
    for (const card of grid.querySelectorAll(".library-item")) {
      card.setAttribute("aria-pressed", String(card.dataset.image === item.id));
    }
  }

  async function load(targetPage = 0, refresh = false) {
    clearTimeout(timer);
    const request = ++sequence;
    const query = search.value.trim();
    details.hidden = true;
    details.replaceChildren();
    if (online() && !query) {
      grid.replaceChildren();
      pagination.hidden = true;
      status.textContent = "Enter a search term to find public-domain and CC0 images online.";
      return;
    }
    status.textContent = online() ? "Searching online…" : "Loading images…";
    grid.setAttribute("aria-busy", "true");
    previous.disabled = true;
    next.disabled = true;
    try {
      const result = await api("/api/images/browse", {
        repository: source.value, query, page: targetPage, refresh
      });
      if (request !== sequence || !active()) return;
      page = result.page;
      grid.replaceChildren(...result.items.map((item) => {
        const card = el("button", {
          type: "button", class: "library-item", "data-image": item.id,
          "aria-pressed": "false", title: item.name,
          onclick: () => showDetails(item)
        },
          el("img", {src: item.thumbnail, alt: "", loading: "lazy"}),
          el("span", {}, item.name),
          el("small", {}, `${item.source} · ${(item.attribution && item.attribution.license) || "License not specified"}`));
        return card;
      }));
      const count = result.total;
      status.textContent = [
        count ? `${count.toLocaleString()} image${count === 1 ? "" : "s"}` : "No images found.",
        ...(result.warnings || [])
      ].join(" ");
      pagination.hidden = result.pages <= 1;
      previous.disabled = page <= 0;
      next.disabled = page >= result.pages - 1;
      pageLabel.textContent = `Page ${page + 1} of ${result.pages}`;
    } catch (e) {
      if (request !== sequence || !active()) return;
      grid.replaceChildren();
      pagination.hidden = true;
      status.textContent = e.message || String(e);
    } finally {
      if (request === sequence) grid.removeAttribute("aria-busy");
    }
  }

  async function showLicenses() {
    const result = await api("/api/images/licenses");
    const content = result.licenses.map((license) => el("details", {class: "image-license"},
      el("summary", {}, `${license.source} — ${license.license}`),
      el("pre", {}, license.text)));
    const currentSource = source.value;
    openDialog("Image licenses",
      ...(content.length ? content : [el("p", {}, "No included image collections are enabled.")]),
      el("div", {class: "dialog-actions"},
        el("button", {type: "button", onclick: () => attempt(() => freeImagesDialog(currentSource))}, "Back to Free images")));
    dialog.classList.add("library-dialog");
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    load(0);
  });
  source.addEventListener("change", () => {
    search.placeholder = online() ? "Search online images" : "Search images";
    load(0);
  });
  search.addEventListener("input", () => {
    clearTimeout(timer);
    if (!online()) timer = setTimeout(() => { if (active()) load(0); }, 220);
  });
  async function changePage(target) {
    await load(target);
    if (active()) status.scrollIntoView({block: "start"});
  }
  previous.addEventListener("click", () => changePage(page - 1));
  next.addEventListener("click", () => changePage(page + 1));

  openDialog("Free images", root);
  dialog.classList.add("library-dialog");
  await load(0);
}
