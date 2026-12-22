// Size, printer, shape and variant choices of step 2.
import { byId, choice, element } from "./dom.js";
import { t } from "./i18n.js";

export const VARIANTS = ["two", "swap", "parts"];
const SIZES = [80, 120, 160, 200, 250];
const OUTLINES = ["motif", "rectangle", "rounded", "circle"];
const NUMBERS = {
  margin_mm: "margin",
  frame_mm: "frame",
  base_mm: "base-height",
  min_feature_mm: "min-feature",
  first_layer_mm: "first-layer",
  layer_mm: "layer",
  parts_layer_mm: "parts-layer",
};
// The choices survive a change of language, which re-creates the controls.
const chosen = {
  sizes: new Set([160]),
  outline: "motif",
  variants: new Set(VARIANTS),
  printer: "bambu_p2s",
};
let printers = [];
let changed = () => {};

export function variantLabel(variant) {
  return t(`variant_${variant}`);
}

function toggle(set, value, on) {
  if (on) set.add(value);
  else set.delete(value);
  changed();
}

function renderSizes() {
  byId("size-presets").replaceChildren(...SIZES.map((size) =>
    choice("checkbox", "size", size, chosen.sizes.has(size), `${size} mm`,
      (input) => toggle(chosen.sizes, size, input.checked))));
}

function renderOutlines() {
  byId("outlines").replaceChildren(...OUTLINES.map((outline) =>
    choice("radio", "outline", outline, chosen.outline === outline, t(`outline_${outline}`),
      () => {
        chosen.outline = outline;
        changed();
      })));
}

function renderVariants() {
  byId("build-variants").replaceChildren(...VARIANTS.map((variant) =>
    choice("checkbox", "build", variant, chosen.variants.has(variant), variantLabel(variant),
      (input) => toggle(chosen.variants, variant, input.checked))));
}

function renderPrinters() {
  const select = byId("printer");
  const groups = new Map();
  printers.forEach((printer) => {
    const custom = printer.printer_id === "custom";
    const label = custom ? t("printer_custom") : `${printer.vendor} ${printer.name}`;
    const size = custom ? "" : ` (${printer.bed_mm[0]} × ${printer.bed_mm[1]} mm)`;
    const option = element("option", { value: printer.printer_id, text: label + size });
    const vendor = custom ? "" : printer.vendor;
    if (!groups.has(vendor)) groups.set(vendor, []);
    groups.get(vendor).push(option);
  });
  select.replaceChildren(...[...groups].flatMap(([vendor, options]) =>
    vendor ? [element("optgroup", { label: vendor }, ...options)] : options));
  if (printers.some((printer) => printer.printer_id === chosen.printer)) {
    select.value = chosen.printer;
  }
}

// The long sides: ticked presets plus the own value.
export function longSides() {
  const sizes = new Set(chosen.sizes);
  const own = Number(byId("custom-size").value);
  if (own >= 20 && own <= 1000) sizes.add(own);
  return [...sizes].sort((first, second) => first - second);
}

function bedSize() {
  if (chosen.printer === "custom") {
    return [Number(byId("bed-width").value), Number(byId("bed-depth").value)];
  }
  return printers.find((printer) => printer.printer_id === chosen.printer)?.bed_mm;
}

// Only a size beyond the longer bed side certainly does not fit.
export function updateBedHints() {
  byId("custom-bed").hidden = chosen.printer !== "custom";
  const bed = bedSize();
  const largest = Math.max(0, ...longSides());
  const warning = byId("bed-warning");
  warning.hidden = !bed || largest <= Math.max(...bed);
  if (!warning.hidden) {
    warning.textContent = t("bed_warning", { size: largest, width: bed[0], depth: bed[1] });
  }
}

export function renderSettings() {
  renderSizes();
  renderOutlines();
  renderVariants();
  renderPrinters();
  updateBedHints();
}

export function setUpSettings(printerList, onChange) {
  printers = printerList;
  changed = () => {
    updateBedHints();
    onChange();
  };
  byId("printer").addEventListener("change", (event) => {
    chosen.printer = event.target.value;
    changed();
  });
  const inputs = [...Object.values(NUMBERS), "texture", "custom-size", "bed-width", "bed-depth"];
  inputs.forEach((id) => byId(id).addEventListener("change", () => changed()));
  renderSettings();
}

// Everything of the request except palette, mode and background.
export function readSettings() {
  const numbers = Object.fromEntries(Object.entries(NUMBERS).map(([field, id]) => {
    const input = byId(id);
    // An emptied field falls back to its preset.
    return [field, Number(input.value === "" ? input.defaultValue : input.value)];
  }));
  return {
    printer_id: chosen.printer,
    bed_mm: chosen.printer === "custom" ? bedSize() : null,
    variants: VARIANTS.filter((variant) => chosen.variants.has(variant)),
    long_sides_mm: longSides(),
    outline: chosen.outline,
    texture: byId("texture").checked,
    ...numbers,
  };
}
