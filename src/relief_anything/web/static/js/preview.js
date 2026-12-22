// Preview picture of step 2: fetched after a short pause, older answers dropped.
import { previewImage } from "./api.js";
import { byId, errorText } from "./dom.js";
import { t } from "./i18n.js";

const PAUSE_MS = 500;
let timer = 0;
let controller = null;
let shownUrl = "";
let stateKey = "";

function setState(key, text) {
  stateKey = key;
  byId("preview-state").textContent = text ?? t(key);
}

export function translatePreviewState() {
  if (stateKey) byId("preview-state").textContent = t(stateKey);
}

async function load(job) {
  controller?.abort();
  controller = new AbortController();
  const { signal } = controller;
  try {
    const picture = await previewImage(job.uploadId, job.request, job.variant, signal);
    URL.revokeObjectURL(shownUrl);
    shownUrl = URL.createObjectURL(picture);
    byId("image-after").src = shownUrl;
    setState("preview_ready");
  } catch (error) {
    if (signal.aborted) return;
    // A busy server is asked again after the time it names.
    if (error.retryAfter) {
      timer = setTimeout(() => load(job), error.retryAfter * 1000);
    }
    setState("", errorText(error));
  }
}

// job: {uploadId, request, variant}
export function requestPreview(job) {
  clearTimeout(timer);
  setState("preview_loading");
  timer = setTimeout(() => load(job), PAUSE_MS);
}

export function clearPreview() {
  clearTimeout(timer);
  controller?.abort();
  URL.revokeObjectURL(shownUrl);
  shownUrl = "";
  byId("image-after").removeAttribute("src");
  setState("", "");
}
