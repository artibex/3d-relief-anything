// Building: progress in the action bar, then the download area above the controls.
import * as api from "./api.js";
import { announce, byId, clearError, element, fileSize, showError, showWarnings } from "./dom.js";
import { codeText, hasText, t } from "./i18n.js";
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
  const name = hasText(`step_${inner}`) ? t(`step_${inner}`) : inner;
  if (second) return `${variantLabel(first)}: ${name}`;
  return name || t("step_waiting");
}

function showProgress() {
  const percent = Math.round(job.progress * 100);
  byId("progress").value = percent;
  const text = job.state === "queued"
    ? t("queued", { position: job.queue_position })
    : t("progress", { percent, step: stepText(job.step) });
  byId("progress-text").textContent = text;
  // Speaking every second would drown everything else.
  const bucket = job.state === "queued" ? -1 : Math.floor(percent / ANNOUNCE_STEP);
  if (bucket !== announced) {
    announced = bucket;
    announce(text);
  }
}

const kindName = (kind) => (hasText(`kind_${kind}`) ? t(`kind_${kind}`) : t("kind_other"));
// Files are addressed by position, never by name.
const fileUrl = (index) => `api/jobs/${job.job_id}/files/${index}`;

function fileLink(entry, index) {
  const text = t("download_file",
    { kind: kindName(entry.kind), name: entry.name, size: fileSize(entry.size) });
  const link = element("a", { href: fileUrl(index), className: "button", download: "", text });
  return element("li", {}, link);
}

// The one file most people want: their printer and the method on screen.
function recommendedFile() {
  const rank = (kind) => (KIND_ORDER.indexOf(kind) + 1) || KIND_ORDER.length + 1;
  const found = job.files.map((entry, index) => ({ ...entry, index }));
  const ofView = found.filter((entry) => entry.variant === model.view);
  return (ofView.length ? ofView : found).sort((a, b) => rank(a.kind) - rank(b.kind))[0];
}

function renderRecommended() {
  const entry = recommendedFile();
  const link = byId("download-best");
  link.hidden = !entry;
  if (!entry) return;
  const printer = currentPrinter();
  const name = !printer || printer.printer_id === "custom"
    ? t("printer_custom") : `${printer.vendor} ${printer.name}`;
  link.href = fileUrl(entry.index);
  byId("best-title").textContent = t("download_best", { printer: name });
  byId("best-detail").textContent =
    `${variantLabel(entry.variant)} · ${kindName(entry.kind)} · ${fileSize(entry.size)}`;
}

function renderFiles() {
  const groups = VARIANTS.map((variant) => {
    const links = job.files
      .map((entry, index) => (entry.variant === variant ? fileLink(entry, index) : null))
      .filter(Boolean);
    if (!links.length) return null;
    return element("div", {}, element("h4", { text: variantLabel(variant) }),
      element("ul", { className: "file-list" }, ...links));
  });
  byId("file-groups").replaceChildren(...groups.filter(Boolean));
  byId("download-all").href = `api/jobs/${job.job_id}/archive`;
  showWarnings(byId("result-warnings"), job.warnings);
}

// Also marks old files after a change and follows view and language.
export function renderResult() {
  const done = job?.state === "done";
  byId("result").hidden = !done;
  byId("progress-box").hidden = !isRunning();
  byId("start-build").hidden = isRunning();
  const outdated = done && built !== fingerprint();
  byId("result-outdated").hidden = !outdated;
  byId("start-build").textContent = t(outdated ? "start_again" : "start_build");
  if (isRunning()) showProgress();
  if (!done) return;
  renderFiles();
  renderRecommended();
}

function finish() {
  renderResult();
  if (job.state === "done") {
    announce(t("build_done", { count: job.files.length }));
    // Bring the download area into view and to the keyboard.
    byId("result").scrollIntoView({ block: "start" });
    byId("result-heading").focus({ preventScroll: true });
    return;
  }
  if (job.state === "failed") showError(codeText("error", job.error));
  else announce(t("build_cancelled"));
  byId("start-build").focus();
}

// One request at a time; the next is scheduled after the answer.
async function poll() {
  const jobId = job.job_id;
  try {
    const status = await api.jobStatus(jobId);
    // A newer job may have replaced this one while waiting.
    if (job?.job_id !== jobId) return;
    job = status;
  } catch (error) {
    if (job?.job_id !== jobId) return;
    showError(error);
    // Short outages and rate limits pass; a lost job does not come back.
    if (error.code === "not_found") forgetResult();
    else timer = setTimeout(poll, (error.retryAfter || 3) * 1000);
    return;
  }
  if (isRunning()) {
    renderResult();
    timer = setTimeout(poll, POLL_MS);
    return;
  }
  finish();
}

async function startBuild() {
  clearError();
  const request = reliefRequest({ forBuild: true });
  if (!request.variants.length) {
    showError(t("missing_choice"));
    return;
  }
  // A second click must not queue a second job.
  byId("start-build").disabled = true;
  try {
    const started = await api.startJob(model.upload.id, request);
    forgetResult();
    job = started;
    built = fingerprint();
    announced = -2;
    renderResult();
    // The button is gone, so the focus moves to what replaced it.
    byId("cancel-build").focus();
    poll();
  } catch (error) {
    showError(error);
  } finally {
    byId("start-build").disabled = false;
  }
}

async function cancelBuild() {
  if (!isRunning()) return;
  try {
    // Returns when the build processes have ended.
    await api.cancelJob(job.job_id);
    forgetResult();
    announce(t("build_cancelled"));
    byId("start-build").focus();
  } catch (error) {
    showError(error);
  }
}

// Stop polling and hide progress and downloads.
export function forgetResult() {
  clearTimeout(timer);
  job = null;
  renderResult();
}

export function setUpResult() {
  byId("start-build").addEventListener("click", startBuild);
  byId("cancel-build").addEventListener("click", cancelBuild);
}
