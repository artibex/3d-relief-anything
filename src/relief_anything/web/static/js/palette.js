// The colour list of step 2: recolour, reorder, merge and assign to two colours.
import { colourKey, parseHex, toHex } from "./colours.js";
import { announce, byId, choice, element } from "./dom.js";
import { t } from "./i18n.js";

// A relief needs a base and one more colour.
const MIN_COLOURS = 2;
let colours = []; // bottom (base) to top, as the server expects it
let changed = () => {};
let nextKey = 0;

// A stable key keeps the focus on the same colour after a re-render.
export function setPalette(palette, onChange) {
  colours = palette.map((colour) => ({ ...colour, key: nextKey++ }));
  changed = onChange;
  // Show the new list at once.
  renderPalette();
}

export const getPalette = () => colours.map(({ key: _key, ...colour }) => colour);

// Names such as "Blue" get a number when two colours share them.
function colourNames() {
  const plain = colours.map((colour) => t(colourKey(colour.filament_hex)));
  return plain.map((name, index) => {
    // Count how often this name occurs.
    const same = plain.filter((other) => other === name).length;
    if (same < 2) return name;
    return `${name} ${plain.slice(0, index + 1).filter((other) => other === name).length}`;
  });
}

// Position in words, not only by place in the list.
function layerName(index) {
  // Top and bottom have names, the rest numbers.
  if (index === colours.length - 1) return t("layer_top");
  return index === 0 ? t("layer_base") : t("layer_middle", { number: index + 1 });
}

// Re-render and put the focus back, preferring the control just used.
function update(focusIds) {
  renderPalette();
  const target = focusIds.map(byId).find((node) => node && !node.disabled);
  // Keyboard users continue where they were.
  target?.focus();
  changed();
}

function move(index, step) {
  // Take the colour out and put it back one step further.
  const [colour] = colours.splice(index, 1);
  // Index 0 is the base, so up means a higher index.
  const position = index + step;
  colours.splice(position, 0, colour);
  const name = colourNames()[position];
  // Speak the new position.
  announce(t("moved_done", { name, number: position + 1, count: colours.length }));
  // At an end the used button is disabled; take the other.
  const [used, other] = step > 0 ? ["up", "down"] : ["down", "up"];
  update([`colour-${colour.key}-${used}`, `colour-${colour.key}-${other}`]);
}

// The target takes over the area and remembers the source's image colours.
function merge(index, targetKey) {
  const names = colourNames();
  const [source] = colours.splice(index, 1);
  // The index of the target shifts when the source was below it.
  const position = colours.findIndex((colour) => colour.key === targetKey);
  const target = colours[position];
  const targetName = names[position >= index ? position + 1 : position];
  // Area and image colours add up.
  colours[position] = {
    // Colour and side of the target stay.
    ...target,
    area_share: Math.min(1, target.area_share + source.area_share),
    merged_rgbs: [
      // Former merges travel along.
      ...(target.merged_rgbs ?? []), source.source_rgb, ...(source.merged_rgbs ?? []),
    // The server accepts at most 16 merged colours.
    ].slice(0, 16),
  };
  announce(t("merged_done", { from: names[index], to: targetName }));
  update([`colour-${target.key}-colour`]);
}

// A new value from the picker or the text field.
function recolour(index, hex) {
  // Only the print colour changes, not the classification.
  colours[index] = { ...colours[index], filament_hex: hex.toUpperCase() };
  update([`colour-${colours[index].key}-hex`]);
}

function colourInputs(colour, index, name) {
  // Shows the current filament colour.
  const picker = element("input", {
    // The native picker of the system.
    type: "color",
    id: `colour-${colour.key}-colour`,
    value: colour.filament_hex.toLowerCase(),
  });
  // Apply when the dialog closes.
  picker.addEventListener("change", () => recolour(index, picker.value));
  // A text field for exact values and for screen readers.
  const code = element("input", {
    type: "text",
    id: `colour-${colour.key}-hex`,
    // Current value of the field.
    value: colour.filament_hex,
    // Seven characters: # and six digits.
    maxlength: "7",
    spellcheck: "false",
    "aria-label": t("print_colour_code", { name }),
  });
  // Validated on leaving the field or pressing Enter.
  code.addEventListener("change", () => {
    // The # may be left out while typing.
    const text = code.value.trim().replace(/^#?/, "#");
    // A typo is replaced by the last valid value.
    if (/^#[0-9a-f]{6}$/i.test(text)) recolour(index, toHex(parseHex(text)));
    else code.value = colour.filament_hex;
  });
  const label = element("label", { for: picker.id, text: t("print_colour") });
  // Label, picker and code form one row.
  return element("div", { className: "colour-row" }, label, picker, code);
}

function moveButtons(colour, index, name) {
  const button = (direction, step, disabled) => {
    // Stable id to restore the focus.
    const node = element("button", {
      // Buttons instead of dragging, so keyboards can reorder.
      type: "button",
      id: `colour-${colour.key}-${direction}`,
      "aria-label": t(`move_${direction}_label`, { name }),
      // Arrow and word, not the arrow alone.
      text: `${step > 0 ? "▲" : "▼"} ${t(`move_${direction}`)}`,
      // The index is current because every change re-renders.
      onclick: () => move(index, step),
    });
    node.disabled = disabled;
    return node;
  };
  // The top colour cannot go higher.
  const up = button("up", 1, index === colours.length - 1);
  // The base cannot go lower.
  const down = button("down", -1, index === 0);
  return element("div", { className: "colour-row" }, up, down);
}

function sideChoice(colour, index, name) {
  // Base plate or relief, per colour.
  const radios = ["base", "relief"].map((side) =>
    // Which of the two filaments takes over this area.
    choice("radio", `side-${colour.key}`, side, colour.two_colour_group === side,
      t(`side_${side}`), () => {
        colours[index] = { ...colours[index], two_colour_group: side };
        // The preview shows the effect.
        changed();
      }));
  // The legend names the colour for each radio group.
  const legend = element("legend", { text: t("two_side", { name }) });
  const box = element("div", { className: "choices inline" }, ...radios);
  return element("fieldset", {}, legend, box);
}

// Select the target, then confirm.
function mergeRow(colour, index, names) {
  // Choose the colour that takes over.
  const select = element("select", {
    id: `colour-${colour.key}-target`,
    "aria-label": t("merge_with", { name: names[index] }),
  });
  // All other colours are targets.
  colours.forEach((other, position) => {
    // A colour cannot be merged into itself.
    if (position === index) return;
    select.append(element("option", { value: other.key, text: names[position] }));
  });
  const button = element("button", {
    // A plain button, no form submit.
    type: "button",
    // Merging needs this explicit click.
    text: t("merge"),
    "aria-label": `${t("merge_with", { name: names[index] })} …`,
    onclick: () => merge(index, Number(select.value)),
  });
  // Screen readers get the full names from the controls.
  const label = element("span", { "aria-hidden": "true", text: t("merge_into") });
  // The visible label is repeated in the accessible names.
  return element("div", { className: "colour-row" }, label, select, button);
}

function item(colour, index, names) {
  const name = names[index];
  // Decorative: the name next to it carries the information.
  const swatch = element("span", { className: "swatch", "aria-hidden": "true" });
  // CSSOM styling is allowed by the content security policy.
  swatch.style.backgroundColor = colour.filament_hex;
  const facts = `${layerName(index)} · ${t("share", { percent: Math.round(colour.area_share * 100) })}`;
  const head = element("div", { className: "colour-head" }, swatch,
    // Name first, then layer and share.
    element("div", {}, element("h4", { text: name }), element("div", { text: facts })));
  // Controls in the order they are usually used.
  const parts = [head, colourInputs(colour, index, name), moveButtons(colour, index, name),
    sideChoice(colour, index, name)];
  // Two colours are the minimum of a relief.
  if (colours.length > MIN_COLOURS) parts.push(mergeRow(colour, index, names));
  if (colour.merged_rgbs?.length) {
    parts.push(element("p", { text: t("merged_count", { count: colour.merged_rgbs.length }) }));
  }
  // One list item per colour.
  return element("li", { className: "colour-item" }, ...parts);
}

export function renderPalette() {
  const names = colourNames();
  // The list shows the stack from the top down.
  const items = colours.map((colour, index) => item(colour, index, names)).reverse();
  byId("colour-list").replaceChildren(...items);
}
