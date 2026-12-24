// Hints of the 3D preview, laid over the model so that no control moves.
import { byId, element } from "./dom.js";
import { codeText } from "./i18n.js";

// Lists whose texts the user can read already.
const LISTED = "#warnings li, #result:not([hidden]) #result-warnings li";
let codes = []; // notes of the newest preview
let shown = ""; // texts over the model, so that nothing is announced twice

export function renderPreviewHints() {
  const listed = [...document.querySelectorAll(LISTED)].map((item) => item.textContent);
  // A hint that a list shows already is left out here.
  const texts = codes.map((code) => codeText("warning", code))
    .filter((text) => !listed.includes(text));
  // A screen reader would repeat a rewritten list that did not change.
  if (texts.join("\n") === shown) return;
  shown = texts.join("\n");
  // One paragraph per hint inside the live region.
  byId("preview-notes").replaceChildren(...texts.map((text) => element("p", { text })));
}

// Called with every new model and when the picture is dropped.
export function setPreviewHints(notes) {
  codes = notes;
  renderPreviewHints();
}
