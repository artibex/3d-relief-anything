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
  return value.toLocaleString(currentLanguage(), { maximumFractionDigits: digits });
}

// The number field and its unit together form the large value.
function valueBox(id, spec) {
  // Exact entry for those who know the number.
  const input = element("input", {
    type: "number", id: `${id}-value`, className: "slider-number", step: "any",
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
 *        shown(value) -> number, fromShown(number) -> value, digits}
 * The range works on the stored value; "shown" turns it into what people read.
 */
export function createSlider(spec) {
  const { id, label } = spec;
  const range = element("input", { type: "range", id });
  const { input, box } = valueBox(id, spec);
  const reset = signButton(`${id}-reset`, "↺", t("reset_one", { name: label }));
  const less = signButton(`${id}-less`, "−", t("decrease", { name: label }));
  const more = signButton(`${id}-more`, "+", t("increase", { name: label }));
  const head = element("div", { className: "slider-head" },
    element("label", { for: id, text: label }), box, spec.aside ?? reset);
  const row = element("div", { className: "slider-row" }, less, range, more);
  const node = element("div", { className: "slider" }, head, row);
  // Bounds may move with the printer or the model.
  const bounds = { min: spec.min, max: spec.max, step: spec.step };
  const shown = (value) => (spec.shown ? spec.shown(value) : value);

  // Copy the stored value into every part of the control.
  function refresh(limits = {}) {
    Object.assign(bounds, limits);
    Object.assign(range, { min: bounds.min, max: bounds.max, step: bounds.step });
    const value = spec.get();
    range.value = String(value);
    const text = formatNumber(shown(value), spec.digits ?? decimals(bounds.step));
    // A field being typed into is left alone.
    if (document.activeElement !== input) {
      input.value = String(Number(shown(value).toFixed(spec.digits ?? decimals(bounds.step))));
    }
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
  less.addEventListener("click", () => step(-1));
  more.addEventListener("click", () => step(1));
  reset.addEventListener("click", () => {
    spec.set(spec.fallback, true);
    refresh();
    // The button is now disabled, so the focus moves to the track.
    range.focus();
  });
  input.addEventListener("change", () => {
    const typed = Number(input.value);
    // An empty or unreadable field shows the old value again.
    if (input.value !== "" && Number.isFinite(typed)) {
      set(spec.fromShown ? spec.fromShown(typed) : typed, true);
    }
    input.value = String(Number(shown(spec.get()).toFixed(spec.digits ?? decimals(bounds.step))));
  });
  input.addEventListener("blur", () => refresh());
  refresh();
  return { node, refresh, range, input };
}
