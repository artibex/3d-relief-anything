// Small DOM helpers and the messages that screen readers announce.
import { codeText, t } from "./i18n.js";

export const MEGABYTE = 1024 * 1024; // bytes per megabyte
export const byId = (id) => document.getElementById(id);

// Create an element; "text", "className" and "on*" are handled specially.
export function element(tag, properties = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(properties)) {
    // Text is set as text, so names can never inject markup.
    if (name === "text") node.textContent = value;
    else if (name === "className") node.className = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    // Everything else is a plain attribute.
    else node.setAttribute(name, value);
  }
  // Strings become text nodes.
  node.append(...children);
  return node;
}

// A radio button or check box with its label; "state" is how it starts and reports.
export function choice(type, name, value, { checked, label, onChange }) {
  const input = element("input", { type, name, value, id: `${name}-${value}` });
  input.checked = checked;
  // Callers that only read the state later pass no handler.
  if (onChange) input.addEventListener("change", () => onChange(input));
  return element("label", {}, input, element("span", {}, ...[label].flat()));
}

export function announce(message) {
  // Hidden region that screen readers watch.
  const announcer = byId("announcer");
  // Clearing first makes a repeated message audible again.
  announcer.textContent = "";
  requestAnimationFrame(() => {
    announcer.textContent = message;
  });
}

// A wrong field is more helpful than a general refusal.
export function errorText(error) {
  if (error.code === "invalid_request" && error.field) {
    return t("error_invalid_field", { field: error.field });
  }
  // Known code, translated.
  return codeText("error", error.code ?? "internal_error");
}

// Accepts a ready sentence or an error with a code.
export function showError(error) {
  const box = byId("error");
  box.textContent = typeof error === "string" ? error : errorText(error);
  // Unhide the alert region.
  box.hidden = false;
  // The message must be visible for large zoom levels.
  box.scrollIntoView({ block: "nearest" });
}

export const clearError = () => {
  byId("error").hidden = true;
};

// Replaces the list of the previous image.
export function showWarnings(list, codes) {
  // One list entry per translated warning.
  list.replaceChildren(...codes.map((code) => element("li", { text: codeText("warning", code) })));
}

export function fileSize(bytes) {
  if (bytes < MEGABYTE) return `${Math.max(1, Math.round(bytes / 1024))} kB`;
  // One decimal is enough for large files.
  return `${(bytes / MEGABYTE).toFixed(1)} MB`;
}
