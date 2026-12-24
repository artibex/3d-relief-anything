// The colour row: large swatches, and the options of the selected colour.
import { colourKey, parseHex, toHex } from "./colours.js";
import { announce, byId, choice, element } from "./dom.js";
import { t } from "./i18n.js";
// Selected colour and palette live in the state.
import { model } from "./state.js";

let selected = null; // key of the colour whose options are open
let changed = () => {}; // called after every edit

export const onPaletteChange = (callback) => { changed = callback; };
export const closeColour = () => { selected = null; };

// Names such as "Blue" get a number when two colours share them.
function colourNames() {
  const plain = model.palette.map((colour) => t(colourKey(colour.filament_hex)));
  return plain.map((name, index) => {
    // Two similar blues become "Blue 1" and "Blue 2".
    const same = plain.filter((other) => other === name).length;
    if (same < 2) return name;
    return `${name} ${plain.slice(0, index + 1).filter((other) => other === name).length}`;
  });
}

// Position in words, not only by place in the row.
function place(index) {
  if (index === 0) return t("layer_base");
  return index === model.palette.length - 1 ? t("layer_top") : t("layer_middle");
}

// Draw again and keep the focus on the control just used.
function update(focusIds) {
  renderPalette();
  const target = focusIds.map(byId).find((node) => node && !node.disabled);
  // The list was rebuilt, so the old node is gone.
  target?.focus();
  changed();
}

function move(index, step) {
  // Taken out and put back elsewhere.
  const [colour] = model.palette.splice(index, 1);
  // Index 0 is the base, so up means a higher index.
  const position = index + step;
  model.palette.splice(position, 0, colour);
  const name = colourNames()[position];
  // Spoken, because the change is visual.
  announce(t("moved_done", { name, number: position + 1, count: model.palette.length }));
  // At an end the used button is disabled; take the other.
  update(step > 0 ? ["colour-up", "colour-down"] : ["colour-down", "colour-up"]);
}

// The target takes over the area and remembers the source's image colours.
function merge(index, targetKey) {
  const names = colourNames();
  const [source] = model.palette.splice(index, 1);
  // Looked up after the removal.
  const position = model.palette.findIndex((colour) => colour.key === targetKey);
  const target = model.palette[position];
  const targetName = names[position >= index ? position + 1 : position];
  // The target stays at its place.
  model.palette[position] = {
    // Colour and side of the target stay.
    ...target,
    area_share: Math.min(1, target.area_share + source.area_share),
    // The server accepts at most 16 merged colours.
    merged_rgbs: [
      ...(target.merged_rgbs ?? []), source.source_rgb, ...(source.merged_rgbs ?? []),
    ].slice(0, 16),
  };
  // Its options stay open.
  selected = target.key;
  announce(t("merged_done", { from: names[index], to: targetName }));
  update([`colour-${target.key}`]);
}

// A new value from the picker or the text field; done = false while picking.
function recolour(index, hex, done) {
  // Only the print colour changes, not the classification.
  model.palette[index] = { ...model.palette[index], filament_hex: hex.toUpperCase() };
  byId(`swatch-${model.palette[index].key}`).style.backgroundColor = hex;
  // The picker stays open while the colour is being chosen.
  if (done) update(["colour-hex"]);
  else changed({ done: false });
}

function colourInputs(colour, index, name) {
  // The system's colour dialog.
  const picker = element("input", {
    type: "color", id: "colour-picker", value: colour.filament_hex.toLowerCase(),
  });
  // The model follows while the system dialog is open.
  picker.addEventListener("input", () => recolour(index, picker.value, false));
  picker.addEventListener("change", () => recolour(index, picker.value, true));
  // A text field for exact values and for screen readers.
  const code = element("input", {
    type: "text", id: "colour-hex", value: colour.filament_hex, maxlength: "7",
    spellcheck: "false", "aria-label": t("print_colour_code", { name }),
  });
  // Validated on leaving the field or pressing Enter.
  code.addEventListener("change", () => {
    // The # may be left out while typing.
    const text = code.value.trim().replace(/^#?/, "#");
    if (/^#[0-9a-f]{6}$/i.test(text)) recolour(index, toHex(parseHex(text)), true);
    else code.value = colour.filament_hex;
  });
  // Picker and code form one row.
  const label = element("label", { for: picker.id, text: t("print_colour") });
  return element("div", { className: "row" }, label, picker, code);
}

function moveButtons(index, name) {
  // One factory for both directions.
  const button = (direction, step, disabled) => {
    // Buttons instead of dragging, usable by keyboard.
    const node = element("button", {
      type: "button", id: `colour-${direction}`,
      "aria-label": t(`move_${direction}_label`, { name }),
      // Arrow and word, not the arrow alone.
      text: `${step > 0 ? "▲" : "▼"} ${t(`move_${direction}`)}`,
      // Indexes are current because every edit redraws.
      onclick: () => move(index, step),
    });
    node.disabled = disabled;
    return node;
  };
  // The top colour cannot go higher.
  const up = button("up", 1, index === model.palette.length - 1);
  // The base cannot go lower.
  const down = button("down", -1, index === 0);
  return element("div", { className: "row" }, up, down);
}

// Base plate or relief in the two-colour version.
function sideChoice(colour, index, name) {
  const radios = ["base", "relief"].map((side) =>
    // Exactly one of the two sides is picked.
    choice("radio", "side", side, {
      checked: colour.two_colour_group === side,
      // "Base plate" or "relief".
      label: t(`side_${side}`),
      onChange: () => {
        // The two-colour picture changes.
        model.palette[index] = { ...model.palette[index], two_colour_group: side };
        changed();
      },
    }));
  const legend = element("legend", { text: t("two_side", { name }) });
  // One group per colour.
  return element("fieldset", {}, legend, element("div", { className: "row" }, ...radios));
}

// Select the target, then confirm.
function mergeRow(index, names) {
  const select = element("select", {
    id: "colour-target", "aria-label": t("merge_with", { name: names[index] }),
  });
  // Every other colour is a possible target.
  model.palette.forEach((other, position) => {
    // A colour cannot be merged into itself.
    if (position === index) return;
    select.append(element("option", { value: other.key, text: names[position] }));
  });
  const button = element("button", {
    // Merging needs this explicit click.
    type: "button", id: "colour-merge", text: t("merge"),
    "aria-label": `${t("merge_with", { name: names[index] })} …`,
    onclick: () => merge(index, Number(select.value)),
  });
  // Target and button form one row.
  return element("div", { className: "row" }, select, button);
}

// Everything that can be done with the selected colour.
function options(names) {
  const index = model.palette.findIndex((colour) => colour.key === selected);
  if (index < 0) return [];
  // Name, position and share at a glance.
  const colour = model.palette[index];
  const share = t("share", { percent: Math.round(colour.area_share * 100) });
  const title = element("h4", { text: `${names[index]} · ${place(index)} · ${share}` });
  // Controls in the order they are used.
  const parts = [title, colourInputs(colour, index, names[index]),
    // Order and side of the two-colour version.
    moveButtons(index, names[index]), sideChoice(colour, index, names[index])];
  // Two colours are the minimum of a relief.
  if (model.palette.length > model.limits.colours[0]) parts.push(mergeRow(index, names));
  if (colour.merged_rgbs?.length) {
    parts.push(element("p", { text: t("merged_count", { count: colour.merged_rgbs.length }) }));
  }
  // Shown below the row.
  return parts;
}

// One swatch button per colour, from the base on the left to the top on the right.
function swatchButton(colour, index, names) {
  const open = colour.key === selected;
  const swatch = element("span", {
    // The name below carries the same information.
    className: "swatch", id: `swatch-${colour.key}`, "aria-hidden": "true",
  });
  // CSSOM styling is allowed by the content security policy.
  swatch.style.backgroundColor = colour.filament_hex;
  const rank = index === 0 ? t("rank_base") : String(index + 1);
  const button = element("button", {
    // The state tells screen readers which panel is open.
    type: "button", id: `colour-${colour.key}`, className: "colour",
    "aria-expanded": String(open),
    "aria-label": t("colour_button", { name: names[index], number: index + 1,
      // Position in words for screen readers.
      count: model.palette.length, place: place(index) }),
    // A second click closes the panel.
    onclick: () => {
      selected = open ? null : colour.key;
      renderPalette();
      // The button was redrawn.
      byId(`colour-${colour.key}`).focus();
    },
  // Number and name, so colour is not the only sign.
  }, swatch, element("span", { className: "rank", text: rank }),
  element("span", { className: "name", text: names[index] }));
  return element("li", {}, button);
}

// The whole row is redrawn after every change.
export function renderPalette() {
  // Numbered where two colours share a name.
  const names = colourNames();
  byId("colour-list").replaceChildren(
    ...model.palette.map((colour, index) => swatchButton(colour, index, names)));
  // Options of the selected colour only.
  const parts = options(names);
  // No empty frame without a selection.
  byId("colour-options").replaceChildren(...parts);
  byId("colour-options").hidden = !parts.length;
}
