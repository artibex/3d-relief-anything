// Buttons of the 3D view; three.js is only loaded when someone asks for it.
import { viewerModel } from "./api.js";
import { announce, byId, element, showError } from "./dom.js";
import { t } from "./i18n.js";
import { variantLabel } from "./settings.js";

let job = null;
let viewer = null;
let shown = "";
let stateKey = "";

function setState(key) {
  stateKey = key;
  const text = key ? t(key, { name: shown ? variantLabel(shown) : "" }) : "";
  byId("viewer-state").textContent = text;
  if (text) announce(text);
}

async function show(variant) {
  shown = variant;
  setState("viewer_loading");
  try {
    const module = await import("./viewer.js");
    // Without WebGL the preview picture and the downloads remain.
    if (!module.hasWebGL()) {
      setState("viewer_unavailable");
      return;
    }
    const model = module.parseModel(await viewerModel(job.job_id, variant));
    byId("viewer-stage").hidden = false;
    viewer ??= new module.ReliefViewer(byId("viewer-canvas"));
    viewer.show(model);
    setState("viewer_ready");
  } catch (error) {
    setState("");
    showError(error);
  }
}

export function renderViewerChoices() {
  if (!job) return;
  byId("viewer-box").hidden = !job.models.length;
  byId("viewer-choices").replaceChildren(...job.models.map((variant) =>
    element("button", {
      type: "button",
      text: t("viewer_show", { name: variantLabel(variant) }),
      onclick: () => show(variant),
    })));
  if (stateKey) {
    byId("viewer-state").textContent = t(stateKey, { name: variantLabel(shown) });
  }
}

export function offerViewer(finishedJob) {
  job = finishedJob;
  shown = "";
  setState("");
  byId("viewer-stage").hidden = true;
  renderViewerChoices();
}

export function setUpViewerButtons() {
  document.querySelectorAll("[data-turn]").forEach((button) => {
    button.addEventListener("click", () => viewer?.turn(button.dataset.turn));
  });
}
