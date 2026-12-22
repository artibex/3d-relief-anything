// Size, printer, shape and variant choices of step 2.
import { byId, choice, element } from "./dom.js";
import { t } from "./i18n.js";

export const VARIANTS = ["two", "swap", "parts"];
// Common long sides in mm.
const SIZES = [80, 120, 160, 200, 250];
const OUTLINES = ["motif", "rectangle", "rounded", "circle"];
const NUMBERS = {
  // Border and rim.
  margin_mm: "margin",
  // Field of the request and id of its input.
  frame_mm: "frame",
  base_mm: "base-height",
  min_feature_mm: "min-feature",
  // First layer of both methods.
  first_layer_mm: "first-layer",
  // Layer heights of the two print methods.
  layer_mm: "layer",
  parts_layer_mm: "parts-layer",
};
// The choices survive a change of language, which re-creates the controls.
const chosen = {
  sizes: new Set([160]),
  outline: "motif",
  // All variants are built unless unticked.
  variants: new Set(VARIANTS),
  printer: "bambu_p2s",
};
let printers = [];
// Set by setUpSettings.
let changed = () => {};

// Same names everywhere on the page.
export function variantLabel(variant) {
  return t(`variant_${variant}`);
}

function toggle(set, value, on) {
  // Tick adds, untick removes.
  if (on) set.add(value);
  // Unticking removes the choice.
  else set.delete(value);
  changed();
}

function renderSizes() {
  // Replaced on each render.
  byId("size-presets").replaceChildren(...SIZES.map((size) =>
    // One check box per preset size.
    choice("checkbox", "size", size, chosen.sizes.has(size), `${size} mm`,
      (input) => toggle(chosen.sizes, size, input.checked))));
}

function renderOutlines() {
  // Four shapes.
  byId("outlines").replaceChildren(...OUTLINES.map((outline) =>
    // Outlines exclude each other.
    choice("radio", "outline", outline, chosen.outline === outline, t(`outline_${outline}`),
      () => {
        chosen.outline = outline;
        // New outline, new preview.
        changed();
      })));
}

// Which variants the build produces.
function renderVariants() {
  byId("build-variants").replaceChildren(...VARIANTS.map((variant) =>
    choice("checkbox", "build", variant, chosen.variants.has(variant), variantLabel(variant),
      // Tick state lives in the set.
      (input) => toggle(chosen.variants, variant, input.checked))));
}

// Grouped by vendor, the own bed comes without a group.
function renderPrinters() {
  const select = byId("printer");
  const groups = new Map();
  // Collect the options per vendor.
  printers.forEach((printer) => {
    // The own bed has no fixed size to show.
    const custom = printer.printer_id === "custom";
    const label = custom ? t("printer_custom") : `${printer.vendor} ${printer.name}`;
    const size = custom ? "" : ` (${printer.bed_mm[0]} × ${printer.bed_mm[1]} mm)`;
    // Name and bed size in one line.
    const option = element("option", { value: printer.printer_id, text: label + size });
    // An empty vendor marks the custom entry.
    const vendor = custom ? "" : printer.vendor;
    if (!groups.has(vendor)) groups.set(vendor, []);
    groups.get(vendor).push(option);
  });
  // Insert the groups in catalogue order.
  select.replaceChildren(...[...groups].flatMap(([vendor, options]) =>
    // Vendors become option groups.
    vendor ? [element("optgroup", { label: vendor }, ...options)] : options));
  if (printers.some((printer) => printer.printer_id === chosen.printer)) {
    select.value = chosen.printer;
  }
}

// The long sides: ticked presets plus the own value.
export function longSides() {
  const sizes = new Set(chosen.sizes);
  const own = Number(byId("custom-size").value);
  // Out-of-range values are ignored, the field shows its limits.
  if (own >= 20 && own <= 1000) sizes.add(own);
  return [...sizes].sort((first, second) => first - second);
}

function bedSize() {
  // Read from the two number fields.
  if (chosen.printer === "custom") {
    // The entered bed replaces the catalogue size.
    return [Number(byId("bed-width").value), Number(byId("bed-depth").value)];
  }
  return printers.find((printer) => printer.printer_id === chosen.printer)?.bed_mm;
}

// Only a size beyond the longer bed side certainly does not fit.
export function updateBedHints() {
  byId("custom-bed").hidden = chosen.printer !== "custom";
  const bed = bedSize();
  // The largest plate decides.
  const largest = Math.max(0, ...longSides());
  const warning = byId("bed-warning");
  warning.hidden = !bed || largest <= Math.max(...bed);
  // Name the numbers that do not match.
  if (!warning.hidden) {
    // Named numbers help to choose a smaller size.
    warning.textContent = t("bed_warning", { size: largest, width: bed[0], depth: bed[1] });
  }
}

export function renderSettings() {
  renderSizes();
  // Outline names follow the language.
  renderOutlines();
  // Variant names follow the language.
  renderVariants();
  renderPrinters();
  updateBedHints();
}

// Called once with the printers of the server.
export function setUpSettings(printerList, onChange) {
  // The list comes from the server.
  printers = printerList;
  changed = () => {
    updateBedHints();
    // Then the preview.
    onChange();
  };
  // A new printer changes the bed hint.
  byId("printer").addEventListener("change", (event) => {
    chosen.printer = event.target.value;
    changed();
  });
  // All inputs report through one function.
  const inputs = [...Object.values(NUMBERS), "texture", "custom-size", "bed-width", "bed-depth"];
  // Every setting refreshes the preview.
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
    // The server refuses a bed for catalogue printers.
    bed_mm: chosen.printer === "custom" ? bedSize() : null,
    variants: VARIANTS.filter((variant) => chosen.variants.has(variant)),
    long_sides_mm: longSides(),
    // Shape of the plate.
    outline: chosen.outline,
    // Shading inside the top colour.
    texture: byId("texture").checked,
    ...numbers,
  };
}
