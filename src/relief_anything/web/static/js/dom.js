// Small DOM helpers and the messages that screen readers announce.
import { codeText, t } from "./i18n.js";

export const byId = (id) => document.getElementById(id);

// Create an element; "text", "className" and "on*" are handled specially.
export function element(tag, properties = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(properties)) {
    if (name === "text") node.textContent = value;
    else if (name === "className") node.className = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value);
  }
  node.append(...children);
  return node;
}

// A radio button or check box with its label.
export function choice(type, name, value, checked, label, onChange) {
  const input = element("input", { type, name, value, id: `${name}-${value}` });
  input.checked = checked;
  if (onChange) input.addEventListener("change", () => onChange(input));
  return element("label", {}, input, element("span", {}, ...[label].flat()));
}

export function announce(message) {
  const announcer = byId("announcer");
  // Clearing first makes a repeated message audible again.
  announcer.textContent = "";
  requestAnimationFrame(() => {
    announcer.textContent = message;
  });
}

export function errorText(error) {
  if (error.code === "invalid_request" && error.field) {
    return t("error_invalid_field", { field: error.field });
  }
  return codeText("error", error.code ?? "internal_error");
}

export function showError(error) {
  const box = byId("error");
  box.textContent = typeof error === "string" ? error : errorText(error);
  box.hidden = false;
  box.scrollIntoView({ block: "nearest" });
}

export const clearError = () => {
  byId("error").hidden = true;
};

export function showWarnings(list, codes) {
  list.replaceChildren(...codes.map((code) => element("li", { text: codeText("warning", code) })));
}

export function fileSize(bytes) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} kB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
