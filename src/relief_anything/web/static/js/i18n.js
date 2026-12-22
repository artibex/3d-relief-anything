// Language choice and translation: browser language first, the switch wins.
import de from "./lang/de.js";
import en from "./lang/en.js";

const DICTIONARIES = { de, en };
const STORAGE_KEY = "relief-language";
const listeners = [];

// Private windows may forbid storage; the browser language then applies.
function storedLanguage() {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function preferredLanguage() {
  const stored = storedLanguage();
  if (stored in DICTIONARIES) return stored;
  // German for every German variant, English for everyone else.
  return (navigator.language || "").toLowerCase().startsWith("de") ? "de" : "en";
}

let language = preferredLanguage();

export const currentLanguage = () => language;
export const hasText = (key) => key in DICTIONARIES[language];

// Translate a key and fill {placeholders}.
export function t(key, values = {}) {
  const template = DICTIONARIES[language][key] ?? key;
  return template.replace(/\{(\w+)\}/g, (match, name) => values[name] ?? match);
}

// Codes of the server that have no text yet are shown with a generic sentence.
export function codeText(kind, code, values = {}) {
  const key = `${kind}_${code}`;
  return hasText(key) ? t(key, values) : t(`${kind}_unknown`, { code });
}

// Write the texts into all marked elements below root.
export function translatePage(root = document) {
  document.documentElement.lang = language;
  root.querySelectorAll("[data-i18n]").forEach((element) => {
    element.textContent = t(element.dataset.i18n);
  });
  root.querySelectorAll("[data-i18n-alt]").forEach((element) => {
    element.alt = t(element.dataset.i18nAlt);
  });
  root.querySelectorAll("[data-i18n-label]").forEach((element) => {
    element.setAttribute("aria-label", t(element.dataset.i18nLabel));
  });
  document.querySelectorAll("[data-language]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.language === language));
  });
}

// Scripts that build content register here to rebuild it.
export const onLanguageChange = (listener) => listeners.push(listener);

export function setLanguage(next) {
  if (!(next in DICTIONARIES)) return;
  language = next;
  try {
    localStorage.setItem(STORAGE_KEY, next);
  } catch {
    // Without storage the choice lasts until the page is closed.
  }
  translatePage();
  listeners.forEach((listener) => listener());
}
