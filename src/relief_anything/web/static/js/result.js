// Step 3: progress of the build and the download list.
import { jobStatus } from "./api.js";
import { announce, byId, element, fileSize, showError, showWarnings } from "./dom.js";
import { codeText, hasText, t } from "./i18n.js";
import { VARIANTS, variantLabel } from "./settings.js";

const POLL_MS = 1000;
const ANNOUNCE_STEP = 25; // percent between spoken progress messages
let timer = 0;
let job = null;
let announced = -1;
let onFinished = () => {};

export const currentJob = () => job;

// "swap:classify" reads as "X colours – few changes: assigning colours".
function stepText(step) {
  const [first, second] = step.split(":");
  const inner = second ?? first;
  const name = hasText(`step_${inner}`) ? t(`step_${inner}`) : inner;
  if (second) return `${variantLabel(first)}: ${name}`;
  return name || t("step_waiting");
}

function showProgress(status) {
  const percent = Math.round(status.progress * 100);
  byId("progress").value = percent;
  const text = status.state === "queued"
    ? t("queued", { position: status.queue_position })
    : t("progress", { percent, step: stepText(status.step) });
  byId("progress-text").textContent = text;
  // Speaking every second would drown everything else.
  const bucket = status.state === "queued" ? -1 : Math.floor(percent / ANNOUNCE_STEP);
  if (bucket !== announced) {
    announced = bucket;
    announce(text);
  }
}

function fileLink(entry, index) {
  const kind = hasText(`kind_${entry.kind}`) ? t(`kind_${entry.kind}`) : t("kind_other");
  const text = t("download_file", { kind, name: entry.name, size: fileSize(entry.size) });
  const link = element("a", { href: `api/jobs/${job.job_id}/files/${index}`,
    className: "button", download: "", text });
  return element("li", {}, link);
}

function renderFiles() {
  const groups = VARIANTS.map((variant) => {
    const links = job.files
      .map((entry, index) => (entry.variant === variant ? fileLink(entry, index) : null))
      .filter(Boolean);
    if (!links.length) return null;
    return element("div", {}, element("h3", { text: variantLabel(variant) }),
      element("ul", { className: "file-list" }, ...links));
  });
  byId("file-groups").replaceChildren(...groups.filter(Boolean));
  byId("download-all").href = `api/jobs/${job.job_id}/archive`;
  showWarnings(byId("result-warnings"), job.warnings);
}

// Also used after a change of language.
export function renderJob() {
  if (!job) return;
  const done = job.state === "done";
  byId("result-box").hidden = !done;
  byId("progress-box").hidden = done || job.state === "failed" || job.state === "cancelled";
  if (done) renderFiles();
  else showProgress(job);
}

async function poll() {
  const jobId = job.job_id;
  try {
    const status = await jobStatus(jobId);
    // A newer job may have replaced this one while waiting.
    if (job?.job_id !== jobId) return;
    job = status;
  } catch (error) {
    if (job?.job_id !== jobId) return;
    showError(error);
    // Short outages and rate limits pass; a lost job does not come back.
    if (error.code !== "not_found") timer = setTimeout(poll, (error.retryAfter || 3) * 1000);
    return;
  }
  renderJob();
  if (job.state === "queued" || job.state === "running") {
    timer = setTimeout(poll, POLL_MS);
    return;
  }
  if (job.state === "done") {
    announce(t("build_done", { count: job.files.length }));
    onFinished(job);
  } else if (job.state === "failed") {
    showError(codeText("error", job.error));
  } else {
    announce(t("build_cancelled"));
  }
}

export function watchJob(started, finished) {
  stopWatching();
  job = started;
  onFinished = finished;
  announced = -2;
  renderJob();
  poll();
}

export function stopWatching() {
  clearTimeout(timer);
  job = null;
}
