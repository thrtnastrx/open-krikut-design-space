"use strict";

/* Render font choices in their own typeface, including on macOS, where native
   select menus may ignore the font of individual options. */

function enhanceFontSelect(select) {
  if (select.dataset.fontPicker) return;
  select.dataset.fontPicker = "true";
  const wrapper = el("div", {class: "font-picker"});
  select.before(wrapper);
  wrapper.append(select);
  select.classList.add("font-picker-native");
  select.tabIndex = -1;
  select.setAttribute("aria-hidden", "true");

  const button = el("button", {
    type: "button", class: "font-picker-button",
    id: select.id + "-button",
    "aria-label": "Font", "aria-haspopup": "listbox", "aria-expanded": "false"
  });
  const label = el("span", {class: "font-picker-label"});
  button.append(label, el("span", {ariaHidden: "true"}, "▾"));
  const popup = el("div", {class: "font-picker-popup", hidden: true});
  const search = el("input", {
    type: "search", placeholder: "Search fonts", "aria-label": "Search fonts",
    autocomplete: "off"
  });
  const list = el("div", {
    class: "font-picker-list", role: "listbox", "aria-label": "Fonts",
    id: select.id + "-list"
  });
  button.setAttribute("aria-controls", list.id);
  search.setAttribute("aria-controls", list.id);
  popup.append(search, list);
  wrapper.append(button, popup);
  let active = -1;
  let choices = [];

  function refresh() {
    const option = select.selectedOptions[0];
    const value = option ? option.value : select.value;
    label.textContent = option ? option.textContent : value;
    label.style.fontFamily = JSON.stringify(value);
    button.disabled = select.disabled || !!select.closest("fieldset:disabled");
  }

  function position() {
    const r = button.getBoundingClientRect();
    const width = Math.min(Math.max(r.width, 260), window.innerWidth - 16);
    const left = Math.max(8, Math.min(r.left, window.innerWidth - width - 8));
    const below = window.innerHeight - r.bottom - 8;
    const above = r.top - 8;
    const height = Math.min(340, Math.max(below, above));
    popup.style.width = `${width}px`;
    popup.style.left = `${left}px`;
    popup.style.maxHeight = `${height}px`;
    if (below >= 220 || below >= above) {
      popup.style.top = `${r.bottom + 3}px`;
      popup.style.bottom = "auto";
    } else {
      popup.style.top = "auto";
      popup.style.bottom = `${window.innerHeight - r.top + 3}px`;
    }
  }

  function setActive(index, scroll = true) {
    if (choices[active]) choices[active].classList.remove("active");
    active = index;
    if (choices[active]) {
      choices[active].classList.add("active");
      search.setAttribute("aria-activedescendant", choices[active].id);
      if (scroll) choices[active].scrollIntoView({block: "nearest"});
    } else search.removeAttribute("aria-activedescendant");
  }

  function choose(value) {
    select.value = value;
    close();
    select.dispatchEvent(new Event("input", {bubbles: true}));
    select.dispatchEvent(new Event("change", {bubbles: true}));
    refresh();
    button.focus({preventScroll: true});
  }

  function render() {
    const query = search.value.trim().toLocaleLowerCase();
    const options = [...select.options].filter((o) =>
      o.textContent.toLocaleLowerCase().includes(query));
    choices = options.map((option, i) => {
      const item = el("div", {
        id: `${select.id}-font-${i}`, role: "option", class: "font-picker-option",
        "aria-selected": String(option.value === select.value)
      }, option.textContent);
      item.style.fontFamily = JSON.stringify(option.value);
      item.addEventListener("mousedown", (e) => e.preventDefault());
      item.addEventListener("click", () => choose(option.value));
      return item;
    });
    list.replaceChildren(...choices);
    if (!choices.length) list.append(el("p", {class: "muted font-picker-empty"}, "No matching fonts."));
    active = -1;
    const selectedIndex = options.findIndex((o) => o.value === select.value);
    setActive(selectedIndex >= 0 ? selectedIndex : choices.length ? 0 : -1);
  }

  function outside(e) {
    if (!wrapper.contains(e.target)) close(false);
  }
  function reposition(e) {
    if (e.type === "scroll" && popup.contains(e.target)) return;
    if (!popup.hidden) position();
  }
  function close(focus = true) {
    if (popup.hidden) return;
    popup.hidden = true;
    button.setAttribute("aria-expanded", "false");
    document.removeEventListener("pointerdown", outside, true);
    window.removeEventListener("resize", reposition);
    document.removeEventListener("scroll", reposition, true);
    if (focus) button.focus({preventScroll: true});
  }
  function open() {
    refresh();
    if (button.disabled) return;
    popup.hidden = false;
    button.setAttribute("aria-expanded", "true");
    search.value = "";
    position();
    render();
    search.focus({preventScroll: true});
    document.addEventListener("pointerdown", outside, true);
    window.addEventListener("resize", reposition);
    document.addEventListener("scroll", reposition, true);
  }

  button.addEventListener("click", (e) => {
    e.preventDefault();
    if (popup.hidden) open(); else close();
  });
  button.addEventListener("keydown", (e) => {
    if (["ArrowDown", "ArrowUp"].includes(e.key)) {
      e.preventDefault(); open();
    }
  });
  search.addEventListener("input", render);
  search.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (choices.length) setActive(Math.max(0, Math.min(choices.length - 1, active + (e.key === "ArrowDown" ? 1 : -1))));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (choices[active]) {
        const query = search.value.trim().toLocaleLowerCase();
        const options = [...select.options].filter((o) => o.textContent.toLocaleLowerCase().includes(query));
        choose(options[active].value);
      }
    } else if (e.key === "Escape") {
      e.preventDefault(); close();
    } else if (e.key === "Tab") {
      close(false);
    }
  });
  select.addEventListener("change", refresh);
  const observer = new MutationObserver(refresh);
  observer.observe(select, {childList: true, subtree: true, attributes: true});
  const fieldset = select.closest("fieldset");
  if (fieldset) observer.observe(fieldset, {attributes: true, attributeFilter: ["disabled", "hidden"]});
  select.fontPickerRefresh = refresh;
  refresh();
}

function refreshFontPickers() {
  document.querySelectorAll("select[data-font-picker]").forEach((select) => select.fontPickerRefresh());
}

enhanceFontSelect($("p-font"));
