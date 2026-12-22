// Buttons of the 3D view; three.js is only loaded when someone asks for it.
import { viewerModel } from "./api.js";
import { announce, byId, element, showError } from "./dom.js";
import { t } from "./i18n.js";
// Variant names for buttons and state texts.
import { variantLabel } from "./settings.js";

let job = null;
let viewer = null;
// Variant currently on screen.
let shown = "";
// Remembered for a change of language.
let stateKey = "";

function setState(key) {
  stateKey = key;
  // State with the variant name.
  const text = key ? t(key, { name: shown ? variantLabel(shown) : "" }) : "";
  // Visible text and announcement stay the same.
  byId("viewer-state").textContent = text;
  if (text) announce(text);
}

async function show(variant) {
  // Named in the state texts.
  shown = variant;
  // Loading three.js and the model takes a moment.
  setState("viewer_loading");
  try {
    const module = await import("./viewer.js");
    // Without WebGL the preview picture and the downloads remain.
    if (!module.hasWebGL()) {
      setState("viewer_unavailable");
      return;
    }
    // The server sends the compact binary form.
    const model = module.parseModel(await viewerModel(job.job_id, variant));
    byId("viewer-stage").hidden = false;
    viewer ??= new module.ReliefViewer(byId("viewer-canvas"));
    // Replaces the previous model.
    viewer.show(model);
    // Also tells how to turn the model.
    setState("viewer_ready");
  } catch (error) {
    setState("");
    // For example a deleted job.
    showError(error);
  }
}

// Rebuilt on language change.
export function renderViewerChoices() {
  if (!job) return;
  byId("viewer-box").hidden = !job.models.length;
  // Replaced on each render.
  byId("viewer-choices").replaceChildren(...job.models.map((variant) =>
    // One button per variant that has a model.
    element("button", {
      type: "button",
      text: t("viewer_show", { name: variantLabel(variant) }),
      // Loads on demand.
      onclick: () => show(variant),
    })));
  // Retranslate the current state line.
  if (stateKey) {
    byId("viewer-state").textContent = t(stateKey, { name: variantLabel(shown) });
  }
}

export function offerViewer(finishedJob) {
  // Its models can be shown.
  job = finishedJob;
  // Nothing is shown until a button is pressed.
  shown = "";
  setState("");
  byId("viewer-stage").hidden = true;
  // Buttons for the new job.
  renderViewerChoices();
}

// Turning works without a mouse.
export function setUpViewerButtons() {
  document.querySelectorAll("[data-turn]").forEach((button) => {
    button.addEventListener("click", () => viewer?.turn(button.dataset.turn));
  });
}
