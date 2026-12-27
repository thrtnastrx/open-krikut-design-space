"use strict";

$("app-version").addEventListener("click", () => attempt(async () => {
  const info = await api("/api/version");
  const content = info.releases.map((release) => {
    const section = el("section", {class: "changelog-release"},
      el("h3", {}, `Version ${release.version} · ${release.date}`));
    for (const [kind, entries] of Object.entries(release.changes)) {
      section.append(el("h4", {}, kind), el("ul", {}, ...entries.map((entry) => el("li", {}, entry))));
    }
    return section;
  });
  openDialog("Changelog", ...content);
}));
