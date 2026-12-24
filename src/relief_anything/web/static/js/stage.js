// The model side of the workspace: view switch, live model, view buttons.
import * as api from "./api.js";
import { byId, choice, showError } from "./dom.js";
// What the engine changed, shown over the model.
import { setPreviewHints } from "./hints.js";
import { t } from "./i18n.js";
// Binary form and live height estimate.
import { liveTops, parseSurface } from "./mesh.js";
import { formatNumber } from "./slider.js";
import { model, reliefRequest, VARIANTS } from "./state.js";

const BUSY_DELAY_MS = 120; // shorter waits show no busy sign at all
let viewer = null; // stays null without WebGL
let surface = null; // last answer of the server
let used = null; // request values that produced it
let filamentKeys = []; // palette key of every filament of the surface
let timer = 0;
let busyTimer = 0;
let controller = null;
// Object URLs of the two pictures.
let flatUrl = "";
let originalUrl = "";
let listener = () => {};

// Same names everywhere on the page.
export const variantLabel = (variant) => t(`variant_${variant}`);
// Null until the first answer.
export const currentSurface = () => surface;
// Called after every new surface, so height texts and limits can follow.
export const onSurface = (callback) => { listener = callback; };

const layered = () => model.view !== "parts";
const layerHeight = () => (layered() ? "layer_mm" : "parts_layer_mm");

// Flat tops as they look with the current slider positions.
export function shownTops() {
  if (!surface) return null;
  return liveTops(surface.tops_mm, used, model.values, used[layerHeight()]);
}

// Total height in mm, with the shading on top when there is one.
export function totalHeight(scale = model.values.relief_scale) {
  if (!surface) return 0;
  const now = { ...model.values, relief_scale: scale };
  // Estimate for a factor that is not stored yet.
  const tops = liveTops(surface.tops_mm, used, now, used[layerHeight()]);
  const shaded = surface.texture.some((value) => value > 0);
  return tops.at(-1) + (shaded ? model.values.texture_mm : 0);
}

// The factor whose height comes closest to a wished number of millimetres.
export function scaleForHeight(height) {
  const flat = totalHeight(1);
  const span = flat - (shownTops()?.[0] ?? 0);
  // A plate without bands cannot be stretched.
  if (span <= 0) return 1;
  return 1 + (height - flat) / span;
}

// Hand heights and colours to the viewer; no request, no new geometry.
export function refreshLook() {
  if (!surface) return;
  const colours = surface.filament_hexes.map((hex, index) => {
    // Palette edits win over the colours of the answer.
    const colour = model.palette.find((entry) => entry.key === filamentKeys[index]);
    return colour?.filament_hex ?? hex;
  });
  viewer?.setLook({
    // What the sliders say right now.
    tops: shownTops(), textureMm: model.values.texture_mm,
    // Layer variants colour by height.
    levelFilaments: surface.level_filaments, colours, layered: layered(),
  });
  const [width, depth] = surface.size_mm;
  byId("size-info").textContent = t("size_info", {
    // Width and depth of the plate.
    width: formatNumber(width, 0), depth: formatNumber(depth, 0),
    // Height as printed, with one decimal.
    height: formatNumber(totalHeight(), 1),
  });
}

function setBusy(busy) {
  clearTimeout(busyTimer);
  // Marks the box while an answer is pending.
  const box = byId("canvas-box");
  // Tests and styles can read the state.
  box.dataset.busy = String(busy);
  if (!busy) byId("busy-live").hidden = true;
  // Quick answers must not flash a sign.
  else busyTimer = setTimeout(() => { byId("busy-live").hidden = false; }, BUSY_DELAY_MS);
}

// Which palette entry each filament of the answer belongs to.
function matchFilaments(hexes, palette) {
  const free = [...palette];
  return hexes.map((hex) => {
    // Equal hex codes are taken one after the other.
    const at = free.findIndex((colour) => colour.filament_hex === hex.toUpperCase());
    return at < 0 ? null : free.splice(at, 1)[0].key;
  });
}

// Browsers without 3D get the flat picture of the same settings.
async function loadFlat(uploadId, request, variant, signal) {
  const picture = await api.previewImage(uploadId, request, variant, signal);
  URL.revokeObjectURL(flatUrl);
  // The picture replaces the previous one.
  flatUrl = URL.createObjectURL(picture);
  byId("flat-view").src = flatUrl;
}

async function load() {
  // An older answer must not overwrite a newer one.
  controller?.abort();
  controller = new AbortController();
  const { signal } = controller;
  // Everything is captured before waiting.
  const uploadId = model.upload.id;
  const request = reliefRequest();
  const variant = model.view;
  // A copy, because the user may edit meanwhile.
  const palette = model.palette.map((colour) => ({ ...colour }));
  // The flat picture first, where it is needed.
  try {
    if (!viewer) await loadFlat(uploadId, request, variant, signal);
    const buffer = await api.surface(uploadId, request, variant, signal);
    // A newer request has taken over.
    if (signal.aborted) return;
    // Levels and shading of the plate.
    surface = parseSurface(buffer);
    used = request;
    filamentKeys = matchFilaments(surface.filament_hexes, palette);
    // The camera is not touched.
    viewer?.setSurface(surface);
    // Heights and colours go to the new mesh.
    refreshLook();
    listener(surface);
    // What the engine had to change for these settings.
    setPreviewHints(surface.notes);
    // Counts answers, so tests can wait for the next one.
    byId("canvas-box").dataset.surfaces = String(Number(byId("canvas-box").dataset.surfaces) + 1);
    setBusy(false);
  } catch (error) {
    // Outdated answers are dropped silently.
    if (signal.aborted || error.code === "superseded") return;
    // A busy server is asked again after the time it names.
    if (error.retryAfter) {
      timer = setTimeout(load, error.retryAfter * 1000);
      return;
    }
    // The old model stays with the message.
    setBusy(false);
    showError(error);
  }
}

// Ask the server after a short pause; every further change restarts the pause.
export function requestSurface(delay) {
  if (!model.upload) return;
  clearTimeout(timer);
  // The old model stays visible while waiting.
  setBusy(true);
  timer = setTimeout(() => {
    // The timer has fired: nothing is left to flush.
    timer = 0;
    load();
  }, delay);
}

// The user has let go: a request that is still waiting goes out now.
export function flushSurface() {
  if (timer) requestSurface(0);
}

function showViewText() {
  // One short sentence for the active view.
  byId("view-text").textContent = t(`variant_${model.view}_text`);
}

// The switch between the three print methods.
export function renderViews(onChange) {
  byId("views").replaceChildren(...VARIANTS.map((variant) =>
    // One radio button per print method.
    choice("radio", "view", variant, {
      checked: model.view === variant,
      // The same names as on the build tick boxes.
      label: variantLabel(variant),
      onChange: () => {
        // The request is built from this choice.
        model.view = variant;
        showViewText();
        // Heights differ between the methods, so ask at once.
        requestSurface(0);
        onChange();
      },
    })));
  showViewText();
}

// The picture the user chose, shown on demand over the model.
export function setOriginal(file) {
  URL.revokeObjectURL(originalUrl);
  originalUrl = URL.createObjectURL(file);
  // The same file the server got.
  byId("original-view").src = originalUrl;
  showOriginal(false);
}

function showOriginal(on) {
  // The toggle shows what is on screen.
  byId("original-view").hidden = !on;
  // Pressed state for screen readers.
  byId("show-original").setAttribute("aria-pressed", String(on));
}

export function setUpStageButtons() {
  document.querySelectorAll("[data-turn]").forEach((button) => {
    // Six buttons, one handler.
    button.addEventListener("click", () => viewer?.turn(button.dataset.turn));
  });
  // Fixed views besides free turning.
  byId("view-top").addEventListener("click", () => viewer?.fromAbove());
  byId("view-reset").addEventListener("click", () => viewer?.reset());
  byId("show-original").addEventListener("click", () => {
    // Same button shows and hides.
    showOriginal(byId("original-view").hidden);
  });
}

// three.js is loaded once, when the first image arrives.
export async function prepareViewer() {
  if (viewer) return;
  const module = await import("./viewer.js");
  // WebGL 2 is needed.
  const usable = module.hasWebGL();
  if (usable) viewer = new module.ReliefViewer(byId("viewer-canvas"));
  byId("viewer-canvas").hidden = !usable;
  // Either the canvas or the picture.
  byId("flat-view").hidden = usable;
  // Explains why the picture is flat.
  byId("no-webgl").hidden = usable;
  document.querySelectorAll(".turning").forEach((button) => { button.hidden = !usable; });
}

// Forget the model of the previous image.
export function clearStage() {
  clearTimeout(timer);
  timer = 0;
  // A late answer must not revive the old model.
  controller?.abort();
  setBusy(false);
  surface = null;
  // The model of the previous image must not show up again.
  viewer?.clear();
  byId("size-info").textContent = "";
  setPreviewHints([]);
}
