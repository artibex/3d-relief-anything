// The colour list of step 2: recolour, reorder, merge and assign to two colours.
import { colourKey, parseHex, toHex } from "./colours.js";
import { announce, byId, choice, element } from "./dom.js";
import { t } from "./i18n.js";

const MIN_COLOURS = 2;
let colours = []; // bottom (base) to top, as the server expects it
let changed = () => {};
let nextKey = 0;

// A stable key keeps the focus on the same colour after a re-render.
export function setPalette(palette, onChange) {
  colours = palette.map((colour) => ({ ...colour, key: nextKey++ }));
  changed = onChange;
  renderPalette();
}

export const getPalette = () => colours.map(({ key: _key, ...colour }) => colour);

// Names such as "Blue" get a number when two colours share them.
function colourNames() {
  const plain = colours.map((colour) => t(colourKey(colour.filament_hex)));
  return plain.map((name, index) => {
    const same = plain.filter((other) => other === name).length;
    if (same < 2) return name;
    return `${name} ${plain.slice(0, index + 1).filter((other) => other === name).length}`;
  });
}

function layerName(index) {
  if (index === colours.length - 1) return t("layer_top");
  return index === 0 ? t("layer_base") : t("layer_middle", { number: index + 1 });
}

// Re-render and put the focus back, preferring the control just used.
function update(focusIds) {
  renderPalette();
  const target = focusIds.map(byId).find((node) => node && !node.disabled);
  target?.focus();
  changed();
}

function move(index, step) {
  const [colour] = colours.splice(index, 1);
  const position = index + step;
  colours.splice(position, 0, colour);
  const name = colourNames()[position];
  announce(t("moved_done", { name, number: position + 1, count: colours.length }));
  const [used, other] = step > 0 ? ["up", "down"] : ["down", "up"];
  update([`colour-${colour.key}-${used}`, `colour-${colour.key}-${other}`]);
}

// The target takes over the area and remembers the source's image colours.
function merge(index, targetKey) {
  const names = colourNames();
  const [source] = colours.splice(index, 1);
  const position = colours.findIndex((colour) => colour.key === targetKey);
  const target = colours[position];
  const targetName = names[position >= index ? position + 1 : position];
  colours[position] = {
    ...target,
    area_share: Math.min(1, target.area_share + source.area_share),
    merged_rgbs: [
      ...(target.merged_rgbs ?? []), source.source_rgb, ...(source.merged_rgbs ?? []),
    ].slice(0, 16),
  };
  announce(t("merged_done", { from: names[index], to: targetName }));
  update([`colour-${target.key}-colour`]);
}

function recolour(index, hex) {
  colours[index] = { ...colours[index], filament_hex: hex.toUpperCase() };
  update([`colour-${colours[index].key}-hex`]);
}

function colourInputs(colour, index, name) {
  const picker = element("input", {
    type: "color",
    id: `colour-${colour.key}-colour`,
    value: colour.filament_hex.toLowerCase(),
  });
  picker.addEventListener("change", () => recolour(index, picker.value));
  const code = element("input", {
    type: "text",
    id: `colour-${colour.key}-hex`,
    value: colour.filament_hex,
    maxlength: "7",
    spellcheck: "false",
    "aria-label": t("print_colour_code", { name }),
  });
  code.addEventListener("change", () => {
    const text = code.value.trim().replace(/^#?/, "#");
    // A typo is replaced by the last valid value.
    if (/^#[0-9a-f]{6}$/i.test(text)) recolour(index, toHex(parseHex(text)));
    else code.value = colour.filament_hex;
  });
  const label = element("label", { for: picker.id, text: t("print_colour") });
  return element("div", { className: "colour-row" }, label, picker, code);
}

function moveButtons(colour, index, name) {
  const button = (direction, step, disabled) => {
    const node = element("button", {
      type: "button",
      id: `colour-${colour.key}-${direction}`,
      "aria-label": t(`move_${direction}_label`, { name }),
      text: `${step > 0 ? "▲" : "▼"} ${t(`move_${direction}`)}`,
      onclick: () => move(index, step),
    });
    node.disabled = disabled;
    return node;
  };
  const up = button("up", 1, index === colours.length - 1);
  const down = button("down", -1, index === 0);
  return element("div", { className: "colour-row" }, up, down);
}

function sideChoice(colour, index, name) {
  const radios = ["base", "relief"].map((side) =>
    choice("radio", `side-${colour.key}`, side, colour.two_colour_group === side,
      t(`side_${side}`), () => {
        colours[index] = { ...colours[index], two_colour_group: side };
        changed();
      }));
  const legend = element("legend", { text: t("two_side", { name }) });
  const box = element("div", { className: "choices inline" }, ...radios);
  return element("fieldset", {}, legend, box);
}

function mergeRow(colour, index, names) {
  const select = element("select", {
    id: `colour-${colour.key}-target`,
    "aria-label": t("merge_with", { name: names[index] }),
  });
  colours.forEach((other, position) => {
    if (position === index) return;
    select.append(element("option", { value: other.key, text: names[position] }));
  });
  const button = element("button", {
    type: "button",
    text: t("merge"),
    "aria-label": `${t("merge_with", { name: names[index] })} …`,
    onclick: () => merge(index, Number(select.value)),
  });
  const label = element("span", { "aria-hidden": "true", text: t("merge_into") });
  return element("div", { className: "colour-row" }, label, select, button);
}

function item(colour, index, names) {
  const name = names[index];
  const swatch = element("span", { className: "swatch", "aria-hidden": "true" });
  swatch.style.backgroundColor = colour.filament_hex;
  const facts = `${layerName(index)} · ${t("share", { percent: Math.round(colour.area_share * 100) })}`;
  const head = element("div", { className: "colour-head" }, swatch,
    element("div", {}, element("h4", { text: name }), element("div", { text: facts })));
  const parts = [head, colourInputs(colour, index, name), moveButtons(colour, index, name),
    sideChoice(colour, index, name)];
  // Two colours are the minimum of a relief.
  if (colours.length > MIN_COLOURS) parts.push(mergeRow(colour, index, names));
  if (colour.merged_rgbs?.length) {
    parts.push(element("p", { text: t("merged_count", { count: colour.merged_rgbs.length }) }));
  }
  return element("li", { className: "colour-item" }, ...parts);
}

export function renderPalette() {
  const names = colourNames();
  // The list shows the stack from the top down.
  const items = colours.map((colour, index) => item(colour, index, names)).reverse();
  byId("colour-list").replaceChildren(...items);
}
