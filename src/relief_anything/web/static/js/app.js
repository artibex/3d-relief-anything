// Entry point: the three steps, the image input and the wiring between modules.
import * as api from "./api.js";
import { announce, byId, choice, clearError, element, showError, showWarnings } from "./dom.js";
import { currentLanguage, onLanguageChange, setLanguage, t, translatePage } from "./i18n.js";
import { getPalette, renderPalette, setPalette } from "./palette.js";
import { clearPreview, requestPreview, translatePreviewState } from "./preview.js";
import { currentJob, renderJob, stopWatching, watchJob } from "./result.js";
import * as settings from "./settings.js";
import { offerViewer, renderViewerChoices, setUpViewerButtons } from "./viewer-panel.js";

const state = {
  upload: null, // {id, name, analysis}
  variant: "swap", // variant of the preview
  config: null,
  beforeUrl: "",
};

function showStep(number) {
  clearError();
  [1, 2, 3].forEach((step) => {
    byId(`step-${step}`).hidden = step !== number;
    const marker = byId(`marker-${step}`);
    if (step === number) marker.setAttribute("aria-current", "step");
    else marker.removeAttribute("aria-current");
  });
  // Screen readers and keyboards continue at the new heading.
  byId(`heading-${number}`).focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

const analysisOptions = () => ({
  max_colours: Number(byId("colour-count").value),
  mode: byId("image-mode").value,
  background: byId("background").value,
});

function reliefRequest() {
  const { mode, background } = analysisOptions();
  return { palette: getPalette(), mode, background, ...settings.readSettings() };
}

function refreshPreview() {
  if (!state.upload) return;
  const request = reliefRequest();
  // The preview shows one variant and one size, whatever is ticked for the build.
  request.variants = [state.variant];
  request.long_sides_mm = [request.long_sides_mm.at(-1) ?? 160];
  requestPreview({ uploadId: state.upload.id, request, variant: state.variant });
}

function renderPreviewChoices() {
  byId("preview-variants").replaceChildren(...settings.VARIANTS.map((variant) => {
    const text = [
      element("strong", { text: settings.variantLabel(variant) }),
      ` – ${t(`variant_${variant}_text`)}`,
    ];
    return choice("radio", "preview", variant, state.variant === variant, text, () => {
      state.variant = variant;
      refreshPreview();
    });
  }));
}

function renderColourCount() {
  const select = byId("colour-count");
  const value = select.value || "0";
  const options = [element("option", { value: "0", text: t("automatic") })];
  for (let count = 2; count <= 8; count += 1) {
    options.push(element("option", { value: String(count), text: String(count) }));
  }
  select.replaceChildren(...options);
  select.value = value;
}

function useAnalysis(analysis) {
  state.upload.analysis = analysis;
  setPalette(analysis.palette, refreshPreview);
  showWarnings(byId("analysis-warnings"), analysis.warnings);
  announce(t("analysed", { count: analysis.palette.length }));
  refreshPreview();
}

async function takeFile(file) {
  if (!file) return;
  clearError();
  const limit = state.config?.max_upload_mb;
  // Refusing here saves uploading a file the server will not take.
  if (limit && file.size > limit * 1024 * 1024) {
    showError({ code: "file_too_large" });
    return;
  }
  byId("busy-upload").hidden = false;
  announce(t("analysing"));
  try {
    const uploaded = await api.uploadImage(file, analysisOptions());
    state.upload = uploaded;
    URL.revokeObjectURL(state.beforeUrl);
    state.beforeUrl = URL.createObjectURL(file);
    byId("image-before").src = state.beforeUrl;
    showStep(2);
    useAnalysis(uploaded.analysis);
  } catch (error) {
    showError(error);
  } finally {
    byId("busy-upload").hidden = true;
  }
}

async function analyseAgain() {
  if (!state.upload) return;
  clearError();
  try {
    const answer = await api.analyseAgain(state.upload.id, analysisOptions());
    useAnalysis(answer.analysis);
  } catch (error) {
    showError(error);
  }
}

async function startBuild() {
  clearError();
  const request = reliefRequest();
  if (!request.variants.length || !request.long_sides_mm.length) {
    showError(t("missing_choice"));
    return;
  }
  byId("start-build").disabled = true;
  try {
    const job = await api.startJob(state.upload.id, request);
    showStep(3);
    watchJob(job, offerViewer);
  } catch (error) {
    showError(error);
  } finally {
    byId("start-build").disabled = false;
  }
}

async function cancelBuild() {
  const job = currentJob();
  if (!job) return;
  try {
    await api.cancelJob(job.job_id);
    stopWatching();
    showStep(2);
    announce(t("build_cancelled"));
  } catch (error) {
    showError(error);
  }
}

function newImage() {
  stopWatching();
  clearPreview();
  state.upload = null;
  byId("file-input").value = "";
  byId("custom-size").value = "";
  showStep(1);
}

function setUpImageInput() {
  const input = byId("file-input");
  const zone = byId("drop-zone");
  byId("choose-file").addEventListener("click", () => input.click());
  input.addEventListener("change", () => takeFile(input.files[0]));
  // The whole page accepts drops, so a near miss does not open the file.
  const drag = (event) => {
    event.preventDefault();
    zone.classList.toggle("over", event.type === "dragover");
  };
  ["dragover", "dragleave"].forEach((type) => document.addEventListener(type, drag));
  document.addEventListener("drop", (event) => {
    drag(event);
    takeFile(event.dataTransfer?.files[0]);
  });
  document.addEventListener("paste", (event) => {
    const file = [...(event.clipboardData?.files ?? [])][0];
    if (file) takeFile(file);
  });
}

function writeLimits() {
  const config = state.config;
  if (!config) return;
  byId("upload-limits").textContent = t("upload_limits", { mb: config.max_upload_mb });
  byId("retention").textContent = t("retention", { hours: config.retention_hours });
}

// Everything built by scripts is rebuilt in the new language.
function retranslate() {
  writeLimits();
  clearError();
  renderColourCount();
  renderPreviewChoices();
  settings.renderSettings();
  translatePreviewState();
  if (state.upload) {
    renderPalette();
    showWarnings(byId("analysis-warnings"), state.upload.analysis.warnings);
  }
  renderJob();
  renderViewerChoices();
}

async function start() {
  translatePage();
  onLanguageChange(retranslate);
  document.querySelectorAll("[data-language]").forEach((button) => {
    button.addEventListener("click", () => setLanguage(button.dataset.language));
  });
  document.documentElement.lang = currentLanguage();
  byId("marker-1").setAttribute("aria-current", "step");
  renderColourCount();
  renderPreviewChoices();
  setUpImageInput();
  setUpViewerButtons();
  ["colour-count", "image-mode", "background"].forEach((id) => {
    byId(id).addEventListener("change", analyseAgain);
  });
  byId("start-build").addEventListener("click", startBuild);
  byId("cancel-build").addEventListener("click", cancelBuild);
  byId("back-to-settings").addEventListener("click", () => {
    stopWatching();
    showStep(2);
  });
  document.querySelectorAll(".new-image").forEach((button) => {
    button.addEventListener("click", newImage);
  });
  try {
    state.config = await api.getConfig();
    writeLimits();
    const { printers } = await api.getPrinters();
    settings.setUpSettings(printers, refreshPreview);
  } catch (error) {
    settings.setUpSettings([], refreshPreview);
    showError(error);
  }
}

start();
