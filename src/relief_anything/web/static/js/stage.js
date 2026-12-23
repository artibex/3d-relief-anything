// The model side of the workspace: view switch, live model, view buttons.
import * as api from "./api.js";
import { byId, choice, element, showError } from "./dom.js";
import { t } from "./i18n.js";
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
let flatUrl = "";
let originalUrl = "";
let listener = () => {};

export const variantLabel = (variant) => t(`variant_${variant}`);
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
  const tops = liveTops(surface.tops_mm, used, now, used[layerHeight()]);
  const shaded = surface.texture.some((value) => value > 0);
  return tops.at(-1) + (shaded ? model.values.texture_mm : 0);
}

// The factor whose height comes closest to a wished number of millimetres.
export function scaleForHeight(height) {
  const flat = totalHeight(1);
  const span = flat - (shownTops()?.[0] ?? 0);
  if (span <= 0) return 1;
  return 1 + (height - flat) / span;
}

// Hand heights and colours to the viewer; no request, no new geometry.
export function refreshLook() {
  if (!surface) return;
  const colours = surface.filament_hexes.map((hex, index) => {
    const colour = model.palette.find((entry) => entry.key === filamentKeys[index]);
    return colour?.filament_hex ?? hex;
  });
  viewer?.setLook({
    tops: shownTops(), textureMm: model.values.texture_mm,
    levelFilaments: surface.level_filaments, colours, layered: layered(),
  });
  const [width, depth] = surface.size_mm;
  byId("size-info").textContent = t("size_info", {
    width: formatNumber(width, 0), depth: formatNumber(depth, 0),
    height: formatNumber(totalHeight(), 1),
  });
}

function setBusy(busy) {
  clearTimeout(busyTimer);
  const box = byId("canvas-box");
  box.dataset.busy = String(busy);
  if (!busy) byId("busy-live").hidden = true;
  // Quick answers must not flash a sign.
  else busyTimer = setTimeout(() => { byId("busy-live").hidden = false; }, BUSY_DELAY_MS);
}

// Which palette entry each filament of the answer belongs to.
function matchFilaments(hexes, palette) {
  const free = [...palette];
  return hexes.map((hex) => {
    const at = free.findIndex((colour) => colour.filament_hex === hex.toUpperCase());
    return at < 0 ? null : free.splice(at, 1)[0].key;
  });
}

// Browsers without 3D get the flat picture of the same settings.
async function loadFlat(uploadId, request, variant, signal) {
  const picture = await api.previewImage(uploadId, request, variant, signal);
  URL.revokeObjectURL(flatUrl);
  flatUrl = URL.createObjectURL(picture);
  byId("flat-view").src = flatUrl;
}

async function load() {
  // An older answer must not overwrite a newer one.
  controller?.abort();
  controller = new AbortController();
  const { signal } = controller;
  const uploadId = model.upload.id;
  const request = reliefRequest();
  const variant = model.view;
  const palette = model.palette.map((colour) => ({ ...colour }));
  try {
    if (!viewer) await loadFlat(uploadId, request, variant, signal);
    const buffer = await api.surface(uploadId, request, variant, signal);
    if (signal.aborted) return;
    surface = parseSurface(buffer);
    used = request;
    filamentKeys = matchFilaments(surface.filament_hexes, palette);
    viewer?.setSurface(surface);
    refreshLook();
    listener(surface);
    // Counts answers, so tests can wait for the next one.
    byId("canvas-box").dataset.surfaces = String(Number(byId("canvas-box").dataset.surfaces) + 1);
    setBusy(false);
  } catch (error) {
    if (signal.aborted || error.code === "superseded") return;
    // A busy server is asked again after the time it names.
    if (error.retryAfter) {
      timer = setTimeout(load, error.retryAfter * 1000);
      return;
    }
    setBusy(false);
    showError(error);
  }
}

// Ask the server after a short pause; every further change restarts the pause.
export function requestSurface(delay) {
  if (!model.upload) return;
  clearTimeout(timer);
  setBusy(true);
  timer = setTimeout(load, delay);
}

function showViewText() {
  byId("view-text").textContent = t(`variant_${model.view}_text`);
}

// The switch between the three print methods.
export function renderViews(onChange) {
  byId("views").replaceChildren(...VARIANTS.map((variant) =>
    choice("radio", "view", variant, model.view === variant, variantLabel(variant), () => {
      model.view = variant;
      showViewText();
      // Heights differ between the methods, so ask at once.
      requestSurface(0);
      onChange();
    })));
  showViewText();
}

// The picture the user chose, shown on demand over the model.
export function setOriginal(file) {
  URL.revokeObjectURL(originalUrl);
  originalUrl = URL.createObjectURL(file);
  byId("original-view").src = originalUrl;
  showOriginal(false);
}

function showOriginal(on) {
  byId("original-view").hidden = !on;
  byId("show-original").setAttribute("aria-pressed", String(on));
}

export function setUpStageButtons() {
  document.querySelectorAll("[data-turn]").forEach((button) => {
    button.addEventListener("click", () => viewer?.turn(button.dataset.turn));
  });
  byId("view-top").addEventListener("click", () => viewer?.fromAbove());
  byId("view-reset").addEventListener("click", () => viewer?.reset());
  byId("show-original").addEventListener("click", () => {
    showOriginal(byId("original-view").hidden);
  });
}

// three.js is loaded once, when the first image arrives.
export async function prepareViewer() {
  if (viewer) return;
  const module = await import("./viewer.js");
  const usable = module.hasWebGL();
  if (usable) viewer = new module.ReliefViewer(byId("viewer-canvas"));
  byId("viewer-canvas").hidden = !usable;
  byId("flat-view").hidden = usable;
  byId("no-webgl").hidden = usable;
  document.querySelectorAll(".turning").forEach((button) => { button.hidden = !usable; });
}

// Forget the model of the previous image.
export function clearStage() {
  clearTimeout(timer);
  controller?.abort();
  setBusy(false);
  surface = null;
  viewer?.reset();
  byId("size-info").textContent = "";
}
