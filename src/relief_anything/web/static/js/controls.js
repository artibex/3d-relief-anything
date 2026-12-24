// The controls beside the model: sliders, shape, printer and everything under "more".
import { byId, choice, element } from "./dom.js";
import { t } from "./i18n.js";
import { createSlider } from "./slider.js";
// Height in mm comes from the model on screen.
import { currentSurface, scaleForHeight, totalHeight, variantLabel } from "./stage.js";
import { renderSubject } from "./subject.js";
import {
  // Defaults, server limits and the chosen values.
  bedSize, DEFAULTS, model, VARIANTS,
// The same fields that the request carries.
} from "./state.js";

// Shapes of the base plate.
const OUTLINES = ["motif", "rectangle", "rounded", "circle"];
const EXTRA_SIZES = [80, 120, 160, 200, 250];
// field, id and step of the plain millimetre sliders.
const MAIN_SLIDERS = [
  ["margin_mm", "margin", 0.5],
  ["frame_mm", "frame", 0.5],
];
// Settings that few people need.
const MORE_SLIDERS = [
  ["texture_mm", "texture", 0.05],
  ["base_mm", "base-height", 0.1],
  // Printability of thin lines.
  ["min_feature_mm", "min-feature", 0.05],
  // Layer heights as the slicer uses them.
  ["first_layer_mm", "first-layer", 0.02],
  ["layer_mm", "layer", 0.02],
  ["parts_layer_mm", "parts-layer", 0.02],
];
// Only for an own printer.
const BED_SLIDERS = [["bed_width", "bed-width"], ["bed_depth", "bed-depth"]];

let change = () => {}; // (field, value, done)
let sliders = {};

export const onControlChange = (callback) => { change = callback; };

// A slider bound to one field of the values.
function fieldSlider(field, spec) {
  const slider = createSlider({
    label: t(`field_${field}`),
    // Most sliders measure millimetres.
    unit: "mm",
    spokenUnit: t("millimetres"),
    fallback: DEFAULTS[field],
    // The state is the single source.
    get: () => model.values[field],
    // Every slider reports through the same function.
    set: (value, done) => change(field, value, done),
    ...spec,
  });
  sliders[field] = slider;
  // The caller places the element.
  return slider.node;
}

// Range of a setting as the server accepts it.
function bounds(setting) {
  const [min, max] = model.limits[setting];
  return { min, max };
}

// Table rows become sliders.
const plainSliders = (table) =>
  table.map(([field, id, step]) => fieldSlider(field, { id, step, ...bounds(field) }));

// The bed limits the size as well as the server does.
const largestSize = () =>
  Math.min(bounds("long_sides_mm").max, Math.floor(Math.max(...bedSize())));

// Height is stored as a factor but read and typed in millimetres.
function heightSlider() {
  return fieldSlider("relief_scale", {
    id: "height", ...bounds("relief_scale"), step: 0.1, digits: 1,
    // Read as total height, stored as a factor.
    shown: (scale) => totalHeight(scale),
    fromShown: (height) => scaleForHeight(height),
  });
}

// The colour count may also be left to the engine.
function colourSlider() {
  // "Auto" takes the place of the reset button.
  const auto = element("button", {
    type: "button", id: "colour-auto", "aria-pressed": String(!model.values.colours),
    "aria-label": t("colours_auto"), text: t("auto"),
    // Zero means automatic.
    onclick: () => change("colours", 0, true),
  });
  const node = fieldSlider("colours", {
    id: "colour-count", ...bounds("colours"), step: 1,
    // No unit text: the label already says colours.
    unit: "", spokenUnit: t("colours_unit"), fallback: undefined, aside: auto,
    // In automatic mode the slider shows what was found.
    get: () => model.values.colours || model.palette.length,
  });
  node.append(element("p", { id: "colour-note", className: "note", hidden: "" }));
  return node;
}

// Rebuilt when the language changes.
function renderOutlines() {
  // Four exclusive choices.
  byId("outlines").replaceChildren(...OUTLINES.map((outline) =>
    // Name and value are the outline itself.
    choice("radio", "outline", outline, {
      checked: model.values.outline === outline,
      label: t(`outline_${outline}`),
      // A click is a finished choice.
      onChange: () => change("outline", outline, true),
    })));
}

// Grouped by vendor, the own bed comes without a group.
function renderPrinters() {
  const groups = new Map();
  model.printers.forEach((printer) => {
    // The own bed has its own name.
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
  // Vendors become option groups.
  byId("printer").replaceChildren(...[...groups].flatMap(([vendor, options]) =>
    vendor ? [element("optgroup", { label: vendor }, ...options)] : options));
}

// Image type and background are read by the colour analysis.
function renderImageChoices() {
  const select = (id, field, keys) => {
    const options = keys.map(([value, key]) => element("option", { value, text: t(key) }));
    // Keep the chosen value after rebuilding.
    byId(id).replaceChildren(...options);
    byId(id).value = model.values[field];
  };
  select("image-mode", "mode",
    // Translated option texts.
    [["auto", "automatic"], ["flat", "mode_flat"], ["photo", "mode_photo"]]);
  // Automatic removes a plain border colour.
  select("background", "background",
    [["auto", "automatic"], ["keep", "background_keep"], ["remove", "background_remove"]]);
}

// Tick boxes that only matter for the build.
function renderBuildChoices() {
  const toggled = (list, value, on) =>
    (on ? [...list, value] : list.filter((entry) => entry !== value));
  // Further plates next to the one on screen.
  byId("extra-sizes").replaceChildren(...EXTRA_SIZES.map((size) =>
    choice("checkbox", "size", size, {
      checked: model.values.extra_sizes.includes(size),
      // The value is the long side of the plate.
      label: `${size} mm`,
      // Ticked sizes are built as well.
      onChange: (input) =>
        change("extra_sizes", toggled(model.values.extra_sizes, size, input.checked), true),
    })));
  // All three are ticked at the start.
  byId("build-variants").replaceChildren(...VARIANTS.map((variant) =>
    choice("checkbox", "build", variant, {
      checked: model.values.variants.includes(variant),
      // The same names as on the view switch.
      label: variantLabel(variant),
      // Same handling as the sizes: an unticked variant is not built.
      onChange: (input) =>
        change("variants", toggled(model.values.variants, variant, input.checked), true),
    })));
}

// Create every control again, for a new language or a restored state.
export function renderControls() {
  sliders = {};
  // The bed may end the size slider early.
  const size = { id: "size", ...bounds("long_sides_mm"), max: largestSize(), step: 1 };
  byId("sliders-main").replaceChildren(
    // The main sliders in the order people use them.
    fieldSlider("size_mm", size),
    colourSlider(), heightSlider(), ...plainSliders(MAIN_SLIDERS));
  byId("sliders-more").replaceChildren(...plainSliders(MORE_SLIDERS));
  // Two sliders for width and depth.
  byId("custom-bed").replaceChildren(...BED_SLIDERS.map(([field, id]) =>
    // Only visible for an own printer.
    fieldSlider(field, { id, ...bounds("bed_mm"), step: 1 })));
  renderOutlines();
  renderPrinters();
  // Choices that follow the language.
  renderImageChoices();
  // Sizes and variants of the build.
  renderBuildChoices();
  refreshControls();
}

// Update values and bounds without replacing elements, so dragging goes on.
export function refreshControls() {
  const printer = byId("printer");
  if (model.printers.some((entry) => entry.printer_id === model.values.printer_id)) {
    // The select shows the stored printer.
    printer.value = model.values.printer_id;
  }
  byId("custom-bed").hidden = model.values.printer_id !== "custom";
  Object.entries(sliders).forEach(([field, slider]) => {
    // Only the size limit depends on the printer.
    slider.refresh(field === "size_mm" ? { max: largestSize() } : {});
  });
  // Without a model the height in mm is unknown.
  const height = sliders.relief_scale;
  height?.node.querySelectorAll("input, button").forEach((part) => {
    if (!currentSurface()) part.disabled = true;
    // A reset button keeps its own state.
    else if (!part.id.endsWith("reset")) part.disabled = false;
  });
  byId("colour-auto")?.setAttribute("aria-pressed", String(!model.values.colours));
  const note = byId("colour-note");
  // The image may hold fewer colours than asked for.
  const fewer = model.values.colours > model.palette.length && model.palette.length > 0;
  if (note) {
    note.hidden = !fewer;
    // Says why the slider jumped back.
    note.textContent = fewer ? t("fewer_colours", { count: model.palette.length }) : "";
  }
  byId("size-warning").hidden = model.values.size_mm <= Math.max(...bedSize());
  byId("size-warning").textContent = t("bed_warning", {
    // Names the numbers that do not match.
    size: model.values.size_mm, width: bedSize()[0], depth: bedSize()[1],
  });
  // Button, text and background list follow the chosen background.
  renderSubject();
}

// The controls of the page itself report through the same function.
export function setUpControls() {
  byId("printer").addEventListener("change", (event) => {
    change("printer_id", event.target.value, true);
    // The bed of an own printer is entered under "more".
    if (event.target.value === "custom") byId("more").open = true;
  });
  [["image-mode", "mode"], ["background", "background"]].forEach(([id, field]) => {
    byId(id).addEventListener("change", (event) => change(field, event.target.value, true));
  });
}
