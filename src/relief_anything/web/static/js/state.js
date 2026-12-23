// Everything the user chose, the request built from it, and the undo history.

export const VARIANTS = ["two", "swap", "parts"];
// The same bounds as the server (web/schemas.py).
export const MIN_COLOURS = 2;
export const MAX_COLOURS = 8;
const PRINTER_KEY = "relief-printer"; // only the printer id is stored
const HISTORY_LIMIT = 50; // undo steps that are kept

export const DEFAULTS = Object.freeze({
  size_mm: 160,
  colours: 0, // 0 = the engine chooses
  margin_mm: 4,
  frame_mm: 0,
  relief_scale: 1,
  texture_mm: 0.6,
  base_mm: 2,
  min_feature_mm: 0.45,
  first_layer_mm: 0.2,
  layer_mm: 0.12,
  parts_layer_mm: 0.2,
  outline: "motif",
  mode: "auto",
  background: "auto",
  bed_width: 220,
  bed_depth: 220,
  extra_sizes: [],
  variants: VARIANTS,
});

// Private windows may forbid storage; the default printer then applies.
function storedPrinter() {
  try {
    return localStorage.getItem(PRINTER_KEY);
  } catch {
    return null;
  }
}

export const model = {
  upload: null, // {id, name, analysis}
  view: "swap", // variant on screen
  printers: [],
  values: { ...DEFAULTS, printer_id: storedPrinter() || "bambu_p2s" },
  palette: [], // bottom (base) to top; "key" is a local id
};

export function rememberPrinter(printerId) {
  try {
    localStorage.setItem(PRINTER_KEY, printerId);
  } catch {
    // Without storage the choice lasts until the page is closed.
  }
}

let nextKey = 0;
// A stable key follows a colour through moves and merges.
export function usePalette(palette) {
  model.palette = palette.map((colour) => ({ ...colour, key: nextKey++ }));
}

export const currentPrinter = () =>
  model.printers.find((printer) => printer.printer_id === model.values.printer_id);

// Width and depth of the chosen bed.
export function bedSize() {
  const { printer_id: printerId, bed_width: width, bed_depth: depth } = model.values;
  if (printerId === "custom") return [width, depth];
  return currentPrinter()?.bed_mm ?? [256, 256];
}

// Request body of the server for one variant (live view) or for the build.
export function reliefRequest({ forBuild = false } = {}) {
  const { colours: _colours, size_mm: size, extra_sizes: extras, variants,
    bed_width: _width, bed_depth: _depth, ...fields } = model.values;
  // The first size is the one on screen.
  const sizes = forBuild ? [...new Set([size, ...extras])] : [size];
  return {
    ...fields,
    bed_mm: fields.printer_id === "custom" ? bedSize() : null,
    variants: forBuild ? VARIANTS.filter((name) => variants.includes(name)) : [model.view],
    long_sides_mm: sizes,
    palette: model.palette.map(({ key: _key, ...colour }) => colour),
  };
}

const past = [];
let present = "";

const snapshot = () => JSON.stringify({ values: model.values, palette: model.palette });

// Start over with a new image.
export function resetHistory() {
  past.length = 0;
  present = snapshot();
}

// Call after a finished change; identical states are not stored twice.
export function remember() {
  const current = snapshot();
  if (current === present) return;
  past.push(present);
  if (past.length > HISTORY_LIMIT) past.shift();
  present = current;
}

export const canUndo = () => past.length > 0;

// Restore the state before the last change.
export function undo() {
  if (!past.length) return false;
  present = past.pop();
  const { values, palette } = JSON.parse(present);
  model.values = values;
  model.palette = palette;
  return true;
}
