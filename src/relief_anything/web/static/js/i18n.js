// Language choice and translation: browser language first, the switch wins.
import de from "./lang/de.js";
import en from "./lang/en.js";

const DICTIONARIES = { de, en };
// The explicit choice is remembered in this browser.
const STORAGE_KEY = "relief-language";
const listeners = [];

// Private windows may forbid storage; the browser language then applies.
function storedLanguage() {
  try {
    return localStorage.getItem(STORAGE_KEY);
  // Blocked storage is not an error.
  } catch {
    return null;
  }
}

function preferredLanguage() {
  // An earlier click on the switch.
  const stored = storedLanguage();
  // The stored choice beats the browser setting.
  if (stored in DICTIONARIES) return stored;
  // German for every German variant, English for everyone else.
  return (navigator.language || "").toLowerCase().startsWith("de") ? "de" : "en";
}

let language = preferredLanguage();

export const currentLanguage = () => language;
// Lets callers fall back for unknown codes.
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
    // Plain text content of marked elements.
    element.textContent = t(element.dataset.i18n);
  });
  root.querySelectorAll("[data-i18n-title]").forEach((element) => {
    // Sighted mouse users read the name of a sign button here.
    element.title = t(element.dataset.i18nTitle);
  });
  root.querySelectorAll("[data-i18n-alt]").forEach((element) => {
    element.alt = t(element.dataset.i18nAlt);
  });
  // Lists and canvases get their names here.
  root.querySelectorAll("[data-i18n-label]").forEach((element) => {
    // Accessible names are translated as well.
    element.setAttribute("aria-label", t(element.dataset.i18nLabel));
  });
  // The language button offers the other language, in that language's words.
  const other = language === "de" ? ["en", "EN", "English"] : ["de", "DE", "Deutsch"];
  document.querySelectorAll("[data-language]").forEach((button) => {
    const [code, short, name] = other;
    // Pressing it switches to the offered language.
    Object.assign(button.dataset, { language: code });
    button.lang = code;
    button.textContent = short;
    // Short text and full name together.
    button.setAttribute("aria-label", `${short}, ${name}`);
  });
}

// Scripts that build content register here to rebuild it.
export const onLanguageChange = (listener) => listeners.push(listener);

export function setLanguage(next) {
  if (!(next in DICTIONARIES)) return;
  // Only known languages reach this point.
  language = next;
  try {
    localStorage.setItem(STORAGE_KEY, next);
  // Private mode: nothing to remember.
  } catch {
    // Without storage the choice lasts until the page is closed.
  }
  translatePage();
  listeners.forEach((listener) => listener());
}
