// Building: progress in the action bar, then the download area above the controls.
import * as api from "./api.js";
import { announce, byId, clearError, element, fileSize, showError, showWarnings } from "./dom.js";
// Hints over the model must know what this file lists.
import { renderPreviewHints } from "./hints.js";
import { codeText, hasText, t } from "./i18n.js";
// Variant names as on the switch.
import { variantLabel } from "./stage.js";
import { currentPrinter, model, reliefRequest, VARIANTS } from "./state.js";

const POLL_MS = 1000;
const ANNOUNCE_STEP = 25; // percent between spoken progress messages
// The best file for a slicer comes first.
const KIND_ORDER = ["bambu_3mf", "prusa_3mf", "generic_3mf", "stl_zip"];
let timer = 0;
let job = null;
let built = ""; // request of the job, to notice later changes
let announced = -1;

const fingerprint = () => JSON.stringify(reliefRequest({ forBuild: true }));
const isRunning = () => job?.state === "queued" || job?.state === "running";

// "swap:classify" reads as "X colours – few changes: assigning colours".
function stepText(step) {
  const [first, second] = step.split(":");
  const inner = second ?? first;
  // Unknown steps are shown by their key.
  const name = hasText(`step_${inner}`) ? t(`step_${inner}`) : inner;
  if (second) return `${variantLabel(first)}: ${name}`;
  return name || t("step_waiting");
}

// Bar and text of a running job.
function showProgress() {
  // The server reports a fraction.
  const percent = Math.round(job.progress * 100);
  byId("progress").value = percent;
  const text = job.state === "queued"
    // A waiting job tells its place.
    ? t("queued", { position: job.queue_position })
    // While running the step tells what happens.
    : t("progress", { percent, step: stepText(job.step) });
  byId("progress-text").textContent = text;
  // Speaking every second would drown everything else.
  const bucket = job.state === "queued" ? -1 : Math.floor(percent / ANNOUNCE_STEP);
  if (bucket !== announced) {
    announced = bucket;
    // Polite, without interrupting.
    announce(text);
  }
}

const kindName = (kind) => (hasText(`kind_${kind}`) ? t(`kind_${kind}`) : t("kind_other"));
// Files are addressed by position, never by name.
const fileUrl = (index) => `api/jobs/${job.job_id}/files/${index}`;

function fileLink(entry, index) {
  const text = t("download_file",
    // Kind, name and size in the link text.
    { kind: kindName(entry.kind), name: entry.name, size: fileSize(entry.size) });
  const link = element("a", { href: fileUrl(index), className: "button", download: "", text });
  return element("li", {}, link);
}

// The one file most people want: their printer and the method on screen.
function recommendedFile() {
  const rank = (kind) => (KIND_ORDER.indexOf(kind) + 1) || KIND_ORDER.length + 1;
  const found = job.files.map((entry, index) => ({ ...entry, index }));
  // Falls back to another variant if this one did not fit.
  const ofView = found.filter((entry) => entry.variant === model.view);
  return (ofView.length ? ofView : found).sort((a, b) => rank(a.kind) - rank(b.kind))[0];
}

function renderRecommended() {
  // Follows view and printer.
  const entry = recommendedFile();
  // The large button of the download area.
  const link = byId("download-best");
  link.hidden = !entry;
  if (!entry) return;
  // Named in the button.
  const printer = currentPrinter();
  // The own bed has no vendor.
  const name = !printer || printer.printer_id === "custom"
    ? t("printer_custom") : `${printer.vendor} ${printer.name}`;
  link.href = fileUrl(entry.index);
  // Printer on the first line, file on the second.
  byId("best-title").textContent = t("download_best", { printer: name });
  // Which file the button delivers.
  byId("best-detail").textContent =
    `${variantLabel(entry.variant)} · ${kindName(entry.kind)} · ${fileSize(entry.size)}`;
}

function renderFiles() {
  // Fixed order of the variants.
  const groups = VARIANTS.map((variant) => {
    // Links of one variant.
    const links = job.files
      .map((entry, index) => (entry.variant === variant ? fileLink(entry, index) : null))
      .filter(Boolean);
    // Variants that were not built get no heading.
    if (!links.length) return null;
    // One heading per variant.
    return element("div", {}, element("h4", { text: variantLabel(variant) }),
      element("ul", { className: "file-list" }, ...links));
  });
  byId("file-groups").replaceChildren(...groups.filter(Boolean));
  // The archive holds all files.
  byId("download-all").href = `api/jobs/${job.job_id}/archive`;
  // For example a variant that did not fit.
  showWarnings(byId("result-warnings"), job.warnings);
}

// Also marks old files after a change and follows view and language.
export function renderResult() {
  const done = job?.state === "done";
  byId("result").hidden = !done;
  // The bar takes the button's place.
  byId("progress-box").hidden = !isRunning();
  byId("start-build").hidden = isRunning();
  const outdated = done && built !== fingerprint();
  // Only for finished files.
  byId("result-outdated").hidden = !outdated;
  // The word says that older files exist.
  byId("start-build").textContent = t(outdated ? "start_again" : "start_build");
  if (isRunning()) showProgress();
  if (done) {
    // The list first, then the large button.
    renderFiles();
    // Follows the view switch.
    renderRecommended();
  }
  // What the lists say now is not repeated over the model.
  renderPreviewHints();
}

function finish() {
  renderResult();
  // The three ways a job can end.
  if (job.state === "done") {
    // Spoken once at the end.
    announce(t("build_done", { count: job.files.length }));
    // Bring the download area into view and to the keyboard.
    byId("result").scrollIntoView({ block: "start" });
    byId("result-heading").focus({ preventScroll: true });
    return;
  }
  // The code explains the failure.
  if (job.state === "failed") showError(codeText("error", job.error));
  else announce(t("build_cancelled"));
  byId("start-build").focus();
}

// One request at a time; the next is scheduled after the answer.
async function poll() {
  const jobId = job.job_id;
  try {
    // Small JSON record.
    const status = await api.jobStatus(jobId);
    // A newer job may have replaced this one while waiting.
    if (job?.job_id !== jobId) return;
    job = status;
  } catch (error) {
    // The user left this job while we waited.
    if (job?.job_id !== jobId) return;
    showError(error);
    // Short outages and rate limits pass; a lost job does not come back.
    if (error.code === "not_found") forgetResult();
    else timer = setTimeout(poll, (error.retryAfter || 3) * 1000);
    return;
  }
  // Ask again in a moment.
  if (isRunning()) {
    renderResult();
    timer = setTimeout(poll, POLL_MS);
    // No poll follows until the job is replaced.
    return;
  }
  // Done, failed or cancelled.
  finish();
}

async function startBuild() {
  clearError();
  // All settings are read at the moment of the click.
  const request = reliefRequest({ forBuild: true });
  // The server needs at least one variant.
  if (!request.variants.length) {
    showError(t("missing_choice"));
    return;
  }
  // A second click must not queue a second job.
  byId("start-build").disabled = true;
  try {
    const started = await api.startJob(model.upload.id, request);
    // Old downloads disappear.
    forgetResult();
    job = started;
    built = fingerprint();
    // Speak the first progress message.
    announced = -2;
    // Progress appears at once.
    renderResult();
    // The button is gone, so the focus moves to what replaced it.
    byId("cancel-build").focus();
    poll();
  } catch (error) {
    // For example a full queue.
    showError(error);
  } finally {
    byId("start-build").disabled = false;
  }
}

// The button next to the progress bar.
async function cancelBuild() {
  // Nothing to cancel.
  if (!isRunning()) return;
  try {
    // Returns when the build processes have ended.
    await api.cancelJob(job.job_id);
    forgetResult();
    announce(t("build_cancelled"));
    // Back where the build was started.
    byId("start-build").focus();
  } catch (error) {
    showError(error);
  }
}

// Stop polling and hide progress and downloads.
export function forgetResult() {
  clearTimeout(timer);
  job = null;
  // Hides bar and download area.
  renderResult();
}

export function setUpResult() {
  byId("start-build").addEventListener("click", startBuild);
  // Cancel sits where the start button was.
  byId("cancel-build").addEventListener("click", cancelBuild);
}
