// Step 3: progress of the build and the download list.
import { jobStatus } from "./api.js";
import { announce, byId, element, fileSize, showError, showWarnings } from "./dom.js";
import { codeText, hasText, t } from "./i18n.js";
// Order and names of the variants.
import { VARIANTS, variantLabel } from "./settings.js";

const POLL_MS = 1000;
const ANNOUNCE_STEP = 25; // percent between spoken progress messages
let timer = 0;
let job = null;
let announced = -1;
// Called once with the finished job.
let onFinished = () => {};

export const currentJob = () => job;

// "swap:classify" reads as "X colours – few changes: assigning colours".
function stepText(step) {
  const [first, second] = step.split(":");
  const inner = second ?? first;
  // Engine steps without a text are shown as their key.
  const name = hasText(`step_${inner}`) ? t(`step_${inner}`) : inner;
  if (second) return `${variantLabel(first)}: ${name}`;
  return name || t("step_waiting");
}

// Bar, text and spoken message.
function showProgress(status) {
  // The server reports a fraction.
  const percent = Math.round(status.progress * 100);
  byId("progress").value = percent;
  const text = status.state === "queued"
    // A waiting job tells its place.
    ? t("queued", { position: status.queue_position })
    // While running the step tells what happens.
    : t("progress", { percent, step: stepText(status.step) });
  byId("progress-text").textContent = text;
  // Speaking every second would drown everything else.
  const bucket = status.state === "queued" ? -1 : Math.floor(percent / ANNOUNCE_STEP);
  if (bucket !== announced) {
    announced = bucket;
    // Polite live region, no interruption.
    announce(text);
  }
}

function fileLink(entry, index) {
  const kind = hasText(`kind_${entry.kind}`) ? t(`kind_${entry.kind}`) : t("kind_other");
  // Kind, name and size in the link text.
  const text = t("download_file", { kind, name: entry.name, size: fileSize(entry.size) });
  // Files are addressed by position, never by name.
  const link = element("a", { href: `api/jobs/${job.job_id}/files/${index}`,
    className: "button", download: "", text });
  return element("li", {}, link);
}

// Rebuilt on every language change.
function renderFiles() {
  // One group per variant, in the fixed order.
  const groups = VARIANTS.map((variant) => {
    const links = job.files
      .map((entry, index) => (entry.variant === variant ? fileLink(entry, index) : null))
      // Drop the other variants.
      .filter(Boolean);
    // Variants that were not built get no heading.
    if (!links.length) return null;
    return element("div", {}, element("h3", { text: variantLabel(variant) }),
      element("ul", { className: "file-list" }, ...links));
  });
  // Replaces the list of the previous job.
  byId("file-groups").replaceChildren(...groups.filter(Boolean));
  // The archive holds all files.
  byId("download-all").href = `api/jobs/${job.job_id}/archive`;
  showWarnings(byId("result-warnings"), job.warnings);
}

// Also used after a change of language.
export function renderJob() {
  if (!job) return;
  const done = job.state === "done";
  // Downloads exist only for a finished job.
  byId("result-box").hidden = !done;
  byId("progress-box").hidden = done || job.state === "failed" || job.state === "cancelled";
  if (done) renderFiles();
  // Running, waiting or stopped.
  else showProgress(job);
}

// One request at a time; the next is scheduled after the answer.
async function poll() {
  const jobId = job.job_id;
  try {
    // Small JSON record.
    const status = await jobStatus(jobId);
    // A newer job may have replaced this one while waiting.
    if (job?.job_id !== jobId) return;
    job = status;
  } catch (error) {
    // The user may have left this job meanwhile.
    if (job?.job_id !== jobId) return;
    showError(error);
    // Short outages and rate limits pass; a lost job does not come back.
    if (error.code !== "not_found") timer = setTimeout(poll, (error.retryAfter || 3) * 1000);
    return;
  }
  renderJob();
  // Keep asking while the job is alive.
  if (job.state === "queued" || job.state === "running") {
    timer = setTimeout(poll, POLL_MS);
    return;
  }
  // The three ways a job can end.
  if (job.state === "done") {
    // The count helps to judge how much to expect.
    announce(t("build_done", { count: job.files.length }));
    onFinished(job);
  } else if (job.state === "failed") {
    // The code explains the failure.
    showError(codeText("error", job.error));
  // Only a cancelled job remains.
  } else {
    announce(t("build_cancelled"));
  }
}

export function watchJob(started, finished) {
  // No poll of an older job may remain.
  stopWatching();
  // The job record comes from the start request.
  job = started;
  onFinished = finished;
  announced = -2;
  // Show the start state at once.
  renderJob();
  // The first status is fetched at once.
  poll();
}

export function stopWatching() {
  clearTimeout(timer);
  // Forget the job.
  job = null;
}
