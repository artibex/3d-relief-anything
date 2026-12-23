// Entry point: the two screens, the image input and what each change sets off.
import * as api from "./api.js";
import { onControlChange, refreshControls, renderControls, setUpControls } from "./controls.js";
import { announce, byId, clearError, showError, showWarnings } from "./dom.js";
import { currentLanguage, onLanguageChange, setLanguage, t, translatePage } from "./i18n.js";
import { closeColour, onPaletteChange, renderPalette } from "./palette.js";
import { forgetResult, renderResult, setUpResult } from "./result.js";
import * as stage from "./stage.js";
import {
  canUndo, DEFAULTS, model, rememberPrinter, remember, resetHistory, undo, usePalette,
} from "./state.js";

const PAUSE_MS = 250; // quiet time while dragging before the server is asked
const RELEASE_MS = 40; // a finished choice is sent almost at once
const ANALYSIS_PAUSE_MS = 400; // the colour analysis is the slower request
// These change what the colour analysis sees.
const ANALYSIS_FIELDS = new Set(["colours", "mode", "background"]);
// These only matter when the files are built.
const BUILD_FIELDS = new Set(["extra_sizes", "variants"]);

let config = null;
let analysisTimer = 0;
let analysisController = null;

const showUndo = () => { byId("undo").disabled = !canUndo(); };

// Keep the state for "undo" and mark older files.
function commit() {
  remember();
  showUndo();
  renderResult();
}

// A fresh analysis replaces palette and warnings.
function useAnalysis(analysis) {
  model.upload.analysis = analysis;
  usePalette(analysis.palette);
  closeColour();
  renderPalette();
  showWarnings(byId("warnings"), analysis.warnings);
}

async function analyseAgain() {
  analysisController?.abort();
  analysisController = new AbortController();
  const { signal } = analysisController;
  const { colours, mode, background } = model.values;
  const options = { max_colours: colours, mode, background };
  try {
    const answer = await api.analyseAgain(model.upload.id, options, signal);
    if (signal.aborted) return;
    useAnalysis(answer.analysis);
    refreshControls();
    commit();
    stage.requestSurface(0);
  } catch (error) {
    if (signal.aborted || error.code === "superseded") return;
    if (error.retryAfter) analysisTimer = setTimeout(analyseAgain, error.retryAfter * 1000);
    else showError(error);
  }
}

function scheduleAnalysis(done) {
  clearTimeout(analysisTimer);
  analysisTimer = setTimeout(analyseAgain, done ? PAUSE_MS : ANALYSIS_PAUSE_MS);
}

// Every control of the page ends up here.
function change(field, value, done) {
  if (!model.upload) return;
  const same = JSON.stringify(model.values[field]) === JSON.stringify(value);
  model.values[field] = value;
  if (field === "printer_id") rememberPrinter(value);
  const analysis = ANALYSIS_FIELDS.has(field);
  if (!same) {
    // Heights and colours are visible at once, the server confirms them.
    stage.refreshLook();
    refreshControls();
    if (analysis) scheduleAnalysis(done);
    else if (!BUILD_FIELDS.has(field)) stage.requestSurface(done ? RELEASE_MS : PAUSE_MS);
  }
  // A release after dragging repeats the value; only the history needs it.
  if (done && !analysis) commit();
}

function paletteChanged({ done = true } = {}) {
  stage.refreshLook();
  stage.requestSurface(done ? RELEASE_MS : PAUSE_MS);
  if (done) commit();
}

// Redraw everything after values or palette were replaced as a whole.
function redraw() {
  rememberPrinter(model.values.printer_id);
  renderPalette();
  renderControls();
  stage.requestSurface(0);
  renderResult();
  showUndo();
}

function undoLast() {
  if (!model.upload) return;
  clearTimeout(analysisTimer);
  analysisController?.abort();
  const focused = document.activeElement?.id;
  if (!undo()) return;
  redraw();
  // Controls were replaced, so give the focus back.
  byId(focused)?.focus();
  announce(t("undone"));
}

// All settings back to their start values; the printer stays.
function resetAll() {
  const { colours, mode, background } = model.values;
  model.values = { ...DEFAULTS, printer_id: model.values.printer_id };
  // Palette edits go back to the last analysis as well.
  usePalette(model.upload.analysis.palette);
  closeColour();
  redraw();
  commit();
  if (colours || mode !== "auto" || background !== "auto") analyseAgain();
  announce(t("reset_done"));
}

function showScreen(working) {
  clearError();
  byId("start").hidden = working;
  byId("workspace").hidden = !working;
  document.body.classList.toggle("working", working);
  document.querySelectorAll(".working-only").forEach((node) => { node.hidden = !working; });
  // Screen readers and keyboards continue at the new heading.
  byId(working ? "heading-work" : "heading-start").focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

// Show the workspace of a freshly stored image.
async function openWorkspace(uploaded, file) {
  forgetResult();
  stage.clearStage();
  model.upload = uploaded;
  showScreen(true);
  await stage.prepareViewer();
  // The before picture is the local file; the server never returns it.
  stage.setOriginal(file);
  useAnalysis(uploaded.analysis);
  renderControls();
  resetHistory();
  showUndo();
  stage.requestSurface(0);
  announce(t("analysed", { count: uploaded.analysis.palette.length }));
}

async function takeFile(file) {
  if (!file) return;
  clearError();
  const limit = config?.max_upload_mb;
  // Refusing here saves uploading a file the server will not take.
  if (limit && file.size > limit * 1024 * 1024) {
    showError({ code: "file_too_large" });
    return;
  }
  byId("busy-upload").hidden = false;
  announce(t("analysing"));
  // A new image starts with the automatic colour count and its own reading.
  Object.assign(model.values, { colours: 0, mode: "auto", background: "auto" });
  try {
    await openWorkspace(await api.uploadImage(file, { max_colours: 0 }), file);
  } catch (error) {
    showError(error);
  } finally {
    byId("busy-upload").hidden = true;
  }
}

// The drawings shipped with the app go the same way as an own file.
async function takeExample(name) {
  clearError();
  try {
    const response = await fetch(`static/examples/${name}.svg`);
    if (!response.ok) throw new api.ApiError("network");
    const picture = await response.blob();
    await takeFile(new File([picture], `${name}.svg`, { type: "image/svg+xml" }));
  } catch {
    showError({ code: "network" });
  }
}

function newImage() {
  clearTimeout(analysisTimer);
  analysisController?.abort();
  forgetResult();
  stage.clearStage();
  model.upload = null;
  // Choosing the same file again must fire the event.
  byId("file-input").value = "";
  showScreen(false);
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
  document.querySelectorAll("[data-example]").forEach((button) => {
    button.addEventListener("click", () => takeExample(button.dataset.example));
  });
}

// On narrow screens the model and the action bar stick; a focused control must stay free.
function uncover(target) {
  const stacked = getComputedStyle(byId("panel")).display === "contents";
  const movable = byId("workspace").contains(target)
    && !target.closest("#canvas-box, #action-bar");
  if (!stacked || !movable) return;
  const box = target.getBoundingClientRect();
  const roof = byId("canvas-box").getBoundingClientRect().bottom;
  const floor = byId("action-bar").getBoundingClientRect().top;
  if (box.top < roof) window.scrollBy(0, box.top - roof - 8);
  else if (box.bottom > floor) window.scrollBy(0, box.bottom - floor + 8);
}

function setUpKeys() {
  document.addEventListener("keydown", (event) => {
    const undoKey = event.key.toLowerCase() === "z" && (event.ctrlKey || event.metaKey);
    // Text fields keep their own undo.
    const typing = event.target.matches("input[type=text], input[type=number]");
    if (!undoKey || event.shiftKey || typing) return;
    event.preventDefault();
    undoLast();
  });
  // After the browser's own scrolling.
  document.addEventListener("focusin", (event) => {
    requestAnimationFrame(() => uncover(event.target));
  });
}

// Texts with numbers from the server.
function writeLimits() {
  if (!config) return;
  byId("upload-limits").textContent = t("upload_limits", { mb: config.max_upload_mb });
  document.querySelectorAll(".retention").forEach((node) => {
    node.textContent = t("retention", { hours: config.retention_hours });
  });
}

// Everything built by scripts is rebuilt in the new language.
function retranslate() {
  writeLimits();
  clearError();
  stage.renderViews(renderResult);
  if (!model.upload) return;
  renderPalette();
  renderControls();
  stage.refreshLook();
  showWarnings(byId("warnings"), model.upload.analysis.warnings);
  renderResult();
}

function connectModules() {
  onControlChange(change);
  onPaletteChange(paletteChanged);
  // A new model may change the height texts.
  stage.onSurface(refreshControls);
  stage.renderViews(renderResult);
  stage.setUpStageButtons();
  setUpControls();
  setUpResult();
  setUpImageInput();
  setUpKeys();
  byId("new-image").addEventListener("click", newImage);
  byId("undo").addEventListener("click", undoLast);
  byId("reset-all").addEventListener("click", resetAll);
}

async function start() {
  translatePage();
  onLanguageChange(retranslate);
  document.querySelectorAll("[data-language]").forEach((button) => {
    button.addEventListener("click", () => setLanguage(button.dataset.language));
  });
  document.documentElement.lang = currentLanguage();
  connectModules();
  try {
    config = await api.getConfig();
    writeLimits();
    model.printers = (await api.getPrinters()).printers;
  } catch (error) {
    // The page stays usable for a retry after reload.
    showError(error);
  }
  document.body.dataset.ready = "true";
}

start();
