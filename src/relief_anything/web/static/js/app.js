// Entry point: the two screens, the image input and what each change sets off.
import * as api from "./api.js";
import { onControlChange, refreshControls, renderControls, setUpControls } from "./controls.js";
import { announce, byId, clearError, MEGABYTE, showError, showWarnings } from "./dom.js";
// Language switch and static texts.
import { currentLanguage, onLanguageChange, setLanguage, t, translatePage } from "./i18n.js";
import { closeColour, onPaletteChange, renderPalette } from "./palette.js";
import { forgetResult, renderResult, setUpResult } from "./result.js";
// The model and its view switch.
import * as stage from "./stage.js";
import { closeSubject, openSubject, setSubjectAvailable, setUpSubject } from "./subject.js";
// Colour row below the preview switch.
import {
  canUndo, currentPrinter, DEFAULT_PRINTER, DEFAULTS, model, rememberPrinter, remember,
  resetHistory, undo, usePalette,
// Values, palette and history.
} from "./state.js";

const PAUSE_MS = 250; // quiet time while dragging before the server is asked
const RELEASE_MS = 40; // a finished choice is sent almost at once
const ANALYSIS_PAUSE_MS = 400; // the colour analysis is the slower request
// These change what the colour analysis sees.
const ANALYSIS_FIELDS = new Set(["colours", "mode", "background"]);
// These only matter when the files are built.
const BUILD_FIELDS = new Set(["extra_sizes", "variants"]);

let config = null; // null until the server has told its limits
let analysisTimer = 0;
// Aborted when a newer colour count is chosen.
let analysisController = null;

const showUndo = () => { byId("undo").disabled = !canUndo(); };

// Keep the state for "undo" and mark older files.
function commit() {
  remember();
  showUndo();
  // The download area learns that its files are old.
  renderResult();
}

// A fresh analysis replaces palette and warnings.
function useAnalysis(analysis) {
  model.upload.analysis = analysis;
  usePalette(analysis.palette);
  // No option panel stays open for a colour that is gone.
  closeColour();
  renderPalette();
  showWarnings(byId("warnings"), analysis.warnings);
}

// Latest-wins: an older analysis is dropped.
async function analyseAgain() {
  // Only the newest colour count matters.
  analysisController?.abort();
  analysisController = new AbortController();
  const { signal } = analysisController;
  // What the analysis needs to know.
  const { colours, mode, background } = model.values;
  // Zero lets the engine choose the count.
  const options = { max_colours: colours, mode, background };
  try {
    const answer = await api.analyseAgain(model.upload.id, options, signal);
    // A newer choice is already on its way.
    if (signal.aborted) return;
    // New colours replace the old list.
    useAnalysis(answer.analysis);
    refreshControls();
    commit();
    // Heights follow the new palette.
    stage.requestSurface(0);
  // A replaced request is no failure.
  } catch (error) {
    if (signal.aborted || error.code === "superseded") return;
    if (error.retryAfter) analysisTimer = setTimeout(analyseAgain, error.retryAfter * 1000);
    // Everything else is shown to the user.
    else showError(error);
  }
}

// Dragging waits longer than a released slider.
function scheduleAnalysis(done) {
  clearTimeout(analysisTimer);
  analysisTimer = setTimeout(analyseAgain, done ? PAUSE_MS : ANALYSIS_PAUSE_MS);
}

// Show a changed value at once and ask the server for what it changes.
function applyChange(field, done, analysis) {
  // Heights and colours are visible at once, the server confirms them.
  stage.refreshLook();
  refreshControls();
  if (analysis) scheduleAnalysis(done);
  // Size, border and shape need a new height field.
  else if (!BUILD_FIELDS.has(field)) stage.requestSurface(done ? RELEASE_MS : PAUSE_MS);
}

// Every control of the page ends up here.
function change(field, value, done) {
  if (!model.upload) return;
  const same = JSON.stringify(model.values[field]) === JSON.stringify(value);
  // The state changes first, everything else follows it.
  model.values[field] = value;
  if (field === "printer_id") rememberPrinter(value);
  const analysis = ANALYSIS_FIELDS.has(field);
  // An unchanged value costs no request.
  if (!same) applyChange(field, done, analysis);
  // A release after dragging repeats the value.
  else if (done && !analysis) stage.flushSurface();
  if (done && !analysis) commit();
}

function paletteChanged({ done = true } = {}) {
  // The model follows a new print colour at once.
  stage.refreshLook();
  stage.requestSurface(done ? RELEASE_MS : PAUSE_MS);
  if (done) commit();
}

// Redraw everything after values or palette were replaced as a whole.
function redraw() {
  rememberPrinter(model.values.printer_id);
  renderPalette();
  // Values changed as a whole, so the controls are rebuilt.
  renderControls();
  stage.requestSurface(0);
  renderResult();
  // The button follows the history.
  showUndo();
}

// Also reachable with Ctrl+Z.
function undoLast() {
  if (!model.upload) return;
  clearTimeout(analysisTimer);
  // Its answer would overwrite the restored state.
  analysisController?.abort();
  // Remembered because the control will be replaced.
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
  // Resetting can itself be undone.
  commit();
  if (colours || mode !== "auto" || background !== "auto") analyseAgain();
  announce(t("reset_done"));
}

// Exactly one of the two sections is visible.
function showScreen(working) {
  // An old message would mislead on the other screen.
  clearError();
  byId("start").hidden = working;
  byId("workspace").hidden = !working;
  // The style switches to the app layout.
  document.body.classList.toggle("working", working);
  // Undo and "new picture" only make sense with a model.
  document.querySelectorAll(".working-only").forEach((node) => { node.hidden = !working; });
  // Screen readers and keyboards continue at the new heading.
  byId(working ? "heading-work" : "heading-start").focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

// Show the workspace of a freshly stored image.
async function openWorkspace(uploaded, file) {
  forgetResult();
  stage.clearStage();
  // From now on the controls have something to change.
  model.upload = uploaded;
  // A run for the previous picture ends; drawings get no button.
  openSubject(uploaded, file);
  showScreen(true);
  await stage.prepareViewer();
  // The before picture is the local file; the server never returns it.
  stage.setOriginal(file);
  useAnalysis(uploaded.analysis);
  renderControls();
  // The fresh state is the first undo point.
  resetHistory();
  showUndo();
  stage.requestSurface(0);
  // Spoken for those who cannot see the model.
  announce(t("analysed", { count: uploaded.analysis.palette.length }));
}

// Common path of dialog, drop, paste and examples.
async function takeFile(file) {
  if (!file) return;
  clearError();
  // Unknown until the server answered.
  const limit = config?.max_upload_mb;
  // Refusing here saves uploading a file the server will not take.
  if (limit && file.size > limit * MEGABYTE) {
    showError({ code: "file_too_large" });
    return;
  }
  // The analysis takes a moment.
  byId("busy-upload").hidden = false;
  announce(t("analysing"));
  // A new image starts with the automatic colour count and its own reading.
  Object.assign(model.values, { colours: 0, mode: "auto", background: "auto" });
  try {
    // A failed start is made up for: the controls need the limits.
    if (!config) await loadServerData();
    await openWorkspace(await api.uploadImage(file, { max_colours: 0 }), file);
  // The start screen stays with the reason.
  } catch (error) {
    showError(error);
  } finally {
    // Also after a failure the note must go.
    byId("busy-upload").hidden = true;
  }
}

// The drawings shipped with the app go the same way as an own file.
async function takeExample(name) {
  clearError();
  try {
    // A relative address works under any sub path.
    const response = await fetch(`static/examples/${name}.svg`);
    if (!response.ok) throw new api.ApiError("network");
    const picture = await response.blob();
    // From here on it is an ordinary upload.
    await takeFile(new File([picture], `${name}.svg`, { type: "image/svg+xml" }));
  // The server went away between page and click.
  } catch {
    showError({ code: "network" });
  }
}

function newImage() {
  // A pending analysis belongs to the old picture.
  clearTimeout(analysisTimer);
  // A running analysis belongs to the old picture.
  analysisController?.abort();
  forgetResult();
  stage.clearStage();
  // A model run for this picture is of no use any more.
  closeSubject();
  // Nothing can change until the next upload.
  model.upload = null;
  // Choosing the same file again must fire the event.
  byId("file-input").value = "";
  showScreen(false);
}

function setUpImageInput() {
  // Hidden input that opens the system dialog.
  const input = byId("file-input");
  const zone = byId("drop-zone");
  byId("choose-file").addEventListener("click", () => input.click());
  // Choosing a file starts at once.
  input.addEventListener("change", () => takeFile(input.files[0]));
  // The whole page accepts drops, so a near miss does not open the file.
  const drag = (event) => {
    event.preventDefault();
    zone.classList.toggle("over", event.type === "dragover");
  };
  // Without preventDefault the browser would refuse the drop.
  ["dragover", "dragleave"].forEach((type) => document.addEventListener(type, drag));
  document.addEventListener("drop", (event) => {
    drag(event);
    // Only the first file of a drop counts.
    takeFile(event.dataTransfer?.files[0]);
  });
  // Ctrl+V with a copied picture or file.
  document.addEventListener("paste", (event) => {
    const file = [...(event.clipboardData?.files ?? [])][0];
    if (file) takeFile(file);
  });
  // One button per shipped drawing.
  document.querySelectorAll("[data-example]").forEach((button) => {
    // One click on a drawing gives a first model.
    button.addEventListener("click", () => takeExample(button.dataset.example));
  });
}

// On narrow screens the model and the action bar stick; a focused control must stay free.
function uncover(target) {
  const stacked = getComputedStyle(byId("panel")).display === "contents";
  const movable = byId("workspace").contains(target)
    // The model and the bar are never "covered".
    && !target.closest("#canvas-box, #action-bar");
  if (!stacked || !movable) return;
  const box = target.getBoundingClientRect();
  // Upper edge of the free area.
  const roof = byId("canvas-box").getBoundingClientRect().bottom;
  // Lower edge of the free area.
  const floor = byId("action-bar").getBoundingClientRect().top;
  if (box.top < roof) window.scrollBy(0, box.top - roof - 8);
  else if (box.bottom > floor) window.scrollBy(0, box.bottom - floor + 8);
}

// Global keys and focus handling.
function setUpKeys() {
  // Undo from anywhere on the page.
  document.addEventListener("keydown", (event) => {
    const undoKey = event.key.toLowerCase() === "z" && (event.ctrlKey || event.metaKey);
    // Text fields keep their own undo.
    const typing = event.target.matches("input[type=text], input[type=number]");
    if (!undoKey || event.shiftKey || typing) return;
    event.preventDefault();
    // Same action as the button.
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
  // "Runs without AI" would not be true where the subject can be cut out.
  const retention = config.photo_ai ? "retention_local_ai" : "retention";
  // Start screen and control column both tell it.
  document.querySelectorAll(".retention").forEach((node) => {
    node.textContent = t(retention, { hours: config.retention_hours });
  });
}

// Everything built by scripts is rebuilt in the new language.
function retranslate() {
  writeLimits();
  clearError();
  // Names of the three variants follow the language.
  stage.renderViews(renderResult);
  if (!model.upload) return;
  renderPalette();
  // Slider names change with the language.
  renderControls();
  // The size text on the model is translated too.
  stage.refreshLook();
  showWarnings(byId("warnings"), model.upload.analysis.warnings);
  renderResult();
}

// Wiring of all modules, once.
function connectModules() {
  // Modules report changes; this file decides what they cause.
  onControlChange(change);
  onPaletteChange(paletteChanged);
  // A new model may change the height texts.
  stage.onSurface(refreshControls);
  stage.renderViews(renderResult);
  stage.setUpStageButtons();
  // Printer, image type and background.
  setUpControls();
  setUpResult();
  setUpImageInput();
  // The cut-out changes the background like the list under "more" does.
  setUpSubject((background) => change("background", background, true));
  // Undo key and covered controls.
  setUpKeys();
  // Back to the start screen.
  byId("new-image").addEventListener("click", newImage);
  byId("undo").addEventListener("click", undoLast);
  byId("reset-all").addEventListener("click", resetAll);
}

// Limits, storage time and printers, without which no control can be built.
async function loadServerData() {
  const answer = await api.getConfig();
  model.limits = answer.limits;
  // Without the model the page shows nothing about it.
  setSubjectAvailable(answer.photo_ai);
  model.printers = (await api.getPrinters()).printers;
  // A remembered printer may be gone after an update.
  if (!currentPrinter()) model.values.printer_id = DEFAULT_PRINTER;
  config = answer;
  // The upload limit is shown before anything is chosen.
  writeLimits();
}

// Order matters: texts, wiring, then server data.
async function start() {
  // Static texts first, so nothing flashes in German.
  translatePage();
  onLanguageChange(retranslate);
  byId("language").addEventListener("click", (event) => {
    // The button names the language it switches to.
    setLanguage(event.currentTarget.dataset.language);
  });
  // Screen readers pick the voice by this.
  document.documentElement.lang = currentLanguage();
  connectModules();
  // Without the server's limits no control can be built.
  try {
    await loadServerData();
  } catch (error) {
    // Choosing an image asks again.
    showError(error);
  }
  document.body.dataset.ready = "true";
}

start();
