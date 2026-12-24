// One large slider: name, exact value with unit, reset, minus, track and plus.
import { element } from "./dom.js";
import { currentLanguage, t } from "./i18n.js";

// Decimal places that a step needs.
const decimals = (step) => (String(step).split(".")[1] ?? "").length;

// Snap to the step grid and keep the bounds.
function clamp(value, { min, max, step }) {
  const snapped = Math.round((value - min) / step) * step + min;
  return Number(Math.min(max, Math.max(min, snapped)).toFixed(decimals(step) + 2));
}

// Numbers as people of the chosen language write them.
export function formatNumber(value, digits) {
  const format = { maximumFractionDigits: digits, useGrouping: false };
  return value.toLocaleString(currentLanguage(), format);
}

// Both decimal signs are accepted; anything else gives NaN.
function readNumber(text) {
  const plain = text.trim().replace(",", ".");
  return plain ? Number(plain) : NaN;
}

// The number field and its unit together form the large value.
function valueBox(id, spec) {
  // Exact entry for those who know the number.
  const input = element("input", {
    type: "text", inputmode: "decimal", id: `${id}-value`, autocomplete: "off",
    // The label of the range names this field too.
    "aria-label": t("exact_value", { name: spec.label, unit: spec.unit }),
  });
  const unit = element("span", { className: "unit", "aria-hidden": "true", text: spec.unit });
  return { input, box: element("span", { className: "slider-value" }, input, unit) };
}

// Square button with a large sign and a full name for screen readers.
function signButton(id, sign, label) {
  return element("button", {
    type: "button", id, className: "sign", "aria-label": label, text: sign,
  });
}

/**
 * Build one slider.
 * spec: {id, label, unit, spokenUnit, min, max, step, fallback, get(), set(value, done),
 *        shown(value) -> number, fromShown(number) -> value, digits,
 *        aside: element that takes the place of the reset button}
 * The range works on the stored value; "shown" turns it into what people read.
 */
export function createSlider(spec) {
  const { id, label } = spec;
  const range = element("input", { type: "range", id });
  // The value can be read and typed.
  const { input, box } = valueBox(id, spec);
  const reset = signButton(`${id}-reset`, "↺", t("reset_one", { name: label }));
  const less = signButton(`${id}-less`, "−", t("decrease", { name: label }));
  // Plus on the right, minus on the left.
  const more = signButton(`${id}-more`, "+", t("increase", { name: label }));
  // Name and value in one line, track below.
  const head = element("div", { className: "slider-head" },
    element("label", { for: id, text: label }), box, spec.aside ?? reset);
  const row = element("div", { className: "slider-row" }, less, range, more);
  // One block per setting.
  const node = element("div", { className: "slider" }, head, row);
  // Bounds may move with the printer or the model.
  const bounds = { min: spec.min, max: spec.max, step: spec.step };
  const shown = (value) => (spec.shown ? spec.shown(value) : value);
  const written = (value) => formatNumber(shown(value), spec.digits ?? decimals(bounds.step));

  // Copy the stored value into every part of the control.
  function refresh(limits = {}) {
    Object.assign(bounds, limits);
    Object.assign(range, { min: bounds.min, max: bounds.max, step: bounds.step });
    // The stored value drives every part.
    const value = spec.get();
    range.value = String(value);
    const text = written(value);
    // A field being typed into is left alone.
    if (document.activeElement !== input) input.value = text;
    // Spoken with the unit, not as a bare number.
    range.setAttribute("aria-valuetext", `${text} ${spec.spokenUnit ?? spec.unit}`);
    reset.disabled = spec.fallback === undefined || value === spec.fallback;
  }

  // done = false while dragging, true when the choice is final.
  function set(value, done) {
    spec.set(clamp(value, bounds), done);
    refresh();
  }

  // Holding a button or a key repeats; the last state counts.
  const step = (direction) => set(Number(range.value) + direction * bounds.step, true);
  range.addEventListener("input", () => set(Number(range.value), false));
  range.addEventListener("change", () => set(Number(range.value), true));
  // Buttons move by one step.
  less.addEventListener("click", () => step(-1));
  more.addEventListener("click", () => step(1));
  reset.addEventListener("click", () => {
    // Skip clamping: the start value is always valid.
    spec.set(spec.fallback, true);
    // Back to the start value.
    refresh();
    // The button is now disabled, so the focus moves to the track.
    range.focus();
  });
  input.addEventListener("change", () => {
    const typed = readNumber(input.value);
    // An empty or unreadable field shows the old value again.
    if (Number.isFinite(typed)) set(spec.fromShown ? spec.fromShown(typed) : typed, true);
    input.value = written(spec.get());
  });
  input.addEventListener("blur", () => refresh());
  // Show the start value.
  refresh();
  return { node, refresh, range, input };
}
