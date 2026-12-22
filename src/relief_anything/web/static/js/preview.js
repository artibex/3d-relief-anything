// Preview picture of step 2: fetched after a short pause, older answers dropped.
import { previewImage } from "./api.js";
import { byId, errorText } from "./dom.js";
import { t } from "./i18n.js";

// Typing and clicking settle before a request is sent.
const PAUSE_MS = 500;
let timer = 0;
let controller = null;
// Object URL of the picture on screen.
let shownUrl = "";
// Key of the shown state, for a change of language.
let stateKey = "";

function setState(key, text) {
  stateKey = key;
  // Visible state below the picture.
  byId("preview-state").textContent = text ?? t(key);
}

// Error texts keep their old language until the next request.
export function translatePreviewState() {
  if (stateKey) byId("preview-state").textContent = t(stateKey);
}

async function load(job) {
  // An older answer must not overwrite a newer one.
  controller?.abort();
  // Each request can be dropped on its own.
  controller = new AbortController();
  const { signal } = controller;
  try {
    // The server computes it in its own process.
    const picture = await previewImage(job.uploadId, job.request, job.variant, signal);
    // Free the previous picture.
    URL.revokeObjectURL(shownUrl);
    shownUrl = URL.createObjectURL(picture);
    byId("image-after").src = shownUrl;
    // The picture matches the settings again.
    setState("preview_ready");
  // Includes the abort of an outdated request.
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
  // Restarted by every further change.
  timer = setTimeout(() => load(job), PAUSE_MS);
}

export function clearPreview() {
  clearTimeout(timer);
  // Drop a running request.
  controller?.abort();
  // A new image must not show the old preview.
  URL.revokeObjectURL(shownUrl);
  shownUrl = "";
  byId("image-after").removeAttribute("src");
  // No state line without a picture.
  setState("", "");
}
