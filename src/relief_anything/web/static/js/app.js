// Entry point: the three steps, the image input and the wiring between modules.
import * as api from "./api.js";
import { announce, byId, choice, clearError, element, showError, showWarnings } from "./dom.js";
import { currentLanguage, onLanguageChange, setLanguage, t, translatePage } from "./i18n.js";
// Modules for colours, preview, result and settings.
import { getPalette, renderPalette, setPalette } from "./palette.js";
import { clearPreview, requestPreview, translatePreviewState } from "./preview.js";
import { currentJob, renderJob, stopWatching, watchJob } from "./result.js";
// Size, printer and shape controls.
import * as settings from "./settings.js";
// The 3D panel of step 3.
import { offerViewer, renderViewerChoices, setUpViewerButtons } from "./viewer-panel.js";

const state = {
  upload: null, // {id, name, analysis}
  variant: "swap", // variant of the preview
  config: null,
  beforeUrl: "",
};

function showStep(number) {
  // An old message would mislead on the next step.
  clearError();
  [1, 2, 3].forEach((step) => {
    byId(`step-${step}`).hidden = step !== number;
    // The step markers mirror the visible section.
    const marker = byId(`marker-${step}`);
    // aria-current names the step for screen readers.
    if (step === number) marker.setAttribute("aria-current", "step");
    else marker.removeAttribute("aria-current");
  });
  // Screen readers and keyboards continue at the new heading.
  byId(`heading-${number}`).focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

const analysisOptions = () => ({
  // Zero means the server chooses the colour count.
  max_colours: Number(byId("colour-count").value),
  mode: byId("image-mode").value,
  background: byId("background").value,
});

// Palette, analysis options and settings together.
function reliefRequest() {
  // Mode and background belong to analysis and build alike.
  const { mode, background } = analysisOptions();
  return { palette: getPalette(), mode, background, ...settings.readSettings() };
}

function refreshPreview() {
  // Nothing to draw before an image is there.
  if (!state.upload) return;
  // Built from the same controls as the build.
  const request = reliefRequest();
  // The preview shows one variant and one size, whatever is ticked for the build.
  request.variants = [state.variant];
  request.long_sides_mm = [request.long_sides_mm.at(-1) ?? 160];
  requestPreview({ uploadId: state.upload.id, request, variant: state.variant });
}

// Radio cards with the one-sentence explanation of each variant.
function renderPreviewChoices() {
  byId("preview-variants").replaceChildren(...settings.VARIANTS.map((variant) => {
    const text = [
      // Bold name, then the sentence.
      element("strong", { text: settings.variantLabel(variant) }),
      // The explanation is part of the label and read with it.
      ` – ${t(`variant_${variant}_text`)}`,
    ];
    return choice("radio", "preview", variant, state.variant === variant, text, () => {
      state.variant = variant;
      // The preview follows the chosen variant.
      refreshPreview();
    });
  }));
}

// Rebuilt on language change, keeping the selection.
function renderColourCount() {
  const select = byId("colour-count");
  const value = select.value || "0";
  // Zero lets the server decide.
  const options = [element("option", { value: "0", text: t("automatic") })];
  // The palette holds two to eight colours.
  for (let count = 2; count <= 8; count += 1) {
    options.push(element("option", { value: String(count), text: String(count) }));
  }
  select.replaceChildren(...options);
  // Keep the user's choice.
  select.value = value;
}

// A fresh analysis replaces palette and warnings.
function useAnalysis(analysis) {
  state.upload.analysis = analysis;
  setPalette(analysis.palette, refreshPreview);
  // Warnings are shown above both columns.
  showWarnings(byId("analysis-warnings"), analysis.warnings);
  // Tells blind users that step 2 is ready.
  announce(t("analysed", { count: analysis.palette.length }));
  refreshPreview();
}

async function takeFile(file) {
  // An empty drop or a cancelled dialog.
  if (!file) return;
  // A new attempt clears the old failure.
  clearError();
  const limit = state.config?.max_upload_mb;
  // Refusing here saves uploading a file the server will not take.
  if (limit && file.size > limit * 1024 * 1024) {
    showError({ code: "file_too_large" });
    return;
  }
  // Analysis takes a few seconds; show that something happens.
  byId("busy-upload").hidden = false;
  announce(t("analysing"));
  try {
    // The server validates type and size again.
    const uploaded = await api.uploadImage(file, analysisOptions());
    // The before picture is the local file; the server never returns it.
    state.upload = uploaded;
    URL.revokeObjectURL(state.beforeUrl);
    state.beforeUrl = URL.createObjectURL(file);
    // Shown next to the calculated preview.
    byId("image-before").src = state.beforeUrl;
    // Focus moves before the content is announced.
    showStep(2);
    useAnalysis(uploaded.analysis);
  } catch (error) {
    // Step 1 stays open with the reason.
    showError(error);
  // Also after a failure the busy note must go.
  } finally {
    byId("busy-upload").hidden = true;
  }
}

async function analyseAgain() {
  // The controls exist before an upload.
  if (!state.upload) return;
  // Keep the current palette if the new analysis fails.
  clearError();
  try {
    const answer = await api.analyseAgain(state.upload.id, analysisOptions());
    // Also redraws the preview.
    useAnalysis(answer.analysis);
  // The code explains why in the chosen language.
  } catch (error) {
    showError(error);
  }
}

async function startBuild() {
  // Hide the message of an earlier attempt.
  clearError();
  // All settings are read at the moment of the click.
  const request = reliefRequest();
  if (!request.variants.length || !request.long_sides_mm.length) {
    showError(t("missing_choice"));
    // Both lists must have an entry.
    return;
  }
  // A second click must not queue a second job.
  byId("start-build").disabled = true;
  try {
    const job = await api.startJob(state.upload.id, request);
    // Progress and downloads live in step 3.
    showStep(3);
    // The 3D choices appear when the job is done.
    watchJob(job, offerViewer);
  } catch (error) {
    showError(error);
  // The button works again in every case.
  } finally {
    // Allow another try after a refusal.
    byId("start-build").disabled = false;
  }
}

async function cancelBuild() {
  const job = currentJob();
  // Nothing runs, nothing to cancel.
  if (!job) return;
  // Returns when the build processes have ended.
  try {
    await api.cancelJob(job.job_id);
    stopWatching();
    // Back to the settings, which are unchanged.
    showStep(2);
    // Spoken because the progress bar just vanished.
    announce(t("build_cancelled"));
  } catch (error) {
    showError(error);
  }
}

// Back to the very beginning.
function newImage() {
  // Stop polling before the data is dropped.
  stopWatching();
  clearPreview();
  state.upload = null;
  // Choosing the same file again must fire the event.
  byId("file-input").value = "";
  // An own size usually belongs to one image.
  byId("custom-size").value = "";
  showStep(1);
}

function setUpImageInput() {
  // The hidden input opens the system dialog.
  const input = byId("file-input");
  // Visual target of drag and drop.
  const zone = byId("drop-zone");
  byId("choose-file").addEventListener("click", () => input.click());
  input.addEventListener("change", () => takeFile(input.files[0]));
  // The whole page accepts drops, so a near miss does not open the file.
  const drag = (event) => {
    event.preventDefault();
    zone.classList.toggle("over", event.type === "dragover");
  };
  // Without preventDefault the browser would not allow a drop.
  ["dragover", "dragleave"].forEach((type) => document.addEventListener(type, drag));
  document.addEventListener("drop", (event) => {
    drag(event);
    // Only the first file of a drop is used.
    takeFile(event.dataTransfer?.files[0]);
  });
  // Ctrl+V with a copied picture or file.
  document.addEventListener("paste", (event) => {
    const file = [...(event.clipboardData?.files ?? [])][0];
    if (file) takeFile(file);
  });
}

// Texts with numbers from the server.
function writeLimits() {
  // Limits are unknown until the server answered.
  const config = state.config;
  if (!config) return;
  byId("upload-limits").textContent = t("upload_limits", { mb: config.max_upload_mb });
  // How long results are kept.
  byId("retention").textContent = t("retention", { hours: config.retention_hours });
}

// Everything built by scripts is rebuilt in the new language.
function retranslate() {
  writeLimits();
  clearError();
  // Controls created by scripts carry texts.
  renderColourCount();
  renderPreviewChoices();
  settings.renderSettings();
  // Current state line of the preview.
  translatePreviewState();
  // Without an upload there is no palette to rebuild.
  if (state.upload) {
    renderPalette();
    showWarnings(byId("analysis-warnings"), state.upload.analysis.warnings);
  }
  // Progress text or file list.
  renderJob();
  // Result buttons of step 3.
  renderViewerChoices();
}

async function start() {
  translatePage();
  // Rebuild generated texts on every switch.
  onLanguageChange(retranslate);
  // Language buttons work before the server answers.
  document.querySelectorAll("[data-language]").forEach((button) => {
    button.addEventListener("click", () => setLanguage(button.dataset.language));
  });
  document.documentElement.lang = currentLanguage();
  // Step 1 is visible from the start.
  byId("marker-1").setAttribute("aria-current", "step");
  // Controls that need no server data.
  renderColourCount();
  renderPreviewChoices();
  setUpImageInput();
  // Rotate and zoom buttons of the 3D view.
  setUpViewerButtons();
  // These three change what the analysis sees.
  ["colour-count", "image-mode", "background"].forEach((id) => {
    byId(id).addEventListener("change", analyseAgain);
  });
  byId("start-build").addEventListener("click", startBuild);
  // Cancel sits next to the progress bar.
  byId("cancel-build").addEventListener("click", cancelBuild);
  // Settings and palette are still in place.
  byId("back-to-settings").addEventListener("click", () => {
    stopWatching();
    showStep(2);
  });
  // Both buttons do the same.
  document.querySelectorAll(".new-image").forEach((button) => {
    // Both steps offer the same way back to the start.
    button.addEventListener("click", newImage);
  });
  try {
    state.config = await api.getConfig();
    // Upload limit and storage time.
    writeLimits();
    // Printers come from the export package.
    const { printers } = await api.getPrinters();
    settings.setUpSettings(printers, refreshPreview);
  } catch (error) {
    // Without the list the other controls still work.
    settings.setUpSettings([], refreshPreview);
    // The page stays usable for a retry after reload.
    showError(error);
  }
}

start();
