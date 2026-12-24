// Turns the height field of a surface into flat tops, vertical walls and a floor.
//
// Every vertex stores x, y, its shading (0..1), its level and its filament. The
// height is worked out in the shader, so sliders change it without new geometry.

export const OUTSIDE = 255; // level id outside the plate
const FLOOR = -1; // level of vertices on the print bed

// Read access to the pixel arrays of one surface.
function grid(surface) {
  const { width, height, levels, texture } = surface;
  const level = (x, y) =>
    // Everything beyond the picture counts as outside.
    x < 0 || y < 0 || x >= width || y >= height ? OUTSIDE : levels[y * width + x];
  // Shading at a grid corner: the mean of the touching pixels of the same level.
  const corner = (cornerX, cornerY, wanted) => {
    let sum = 0;
    let count = 0;
    // Up to four pixels meet at a corner.
    for (let y = cornerY - 1; y <= cornerY; y += 1) {
      for (let x = cornerX - 1; x <= cornerX; x += 1) {
        if (level(x, y) !== wanted) continue;
        // Mean over the pixels that share the corner.
        sum += texture[y * width + x];
        // Only pixels of the same level share a slope.
        count += 1;
      }
    }
    return count ? sum / count / 255 : 0;
  };
  return { width, height, level, corner };
}

// Collects quads and hands them over as typed arrays.
class Quads {
  constructor(surface) {
    this.places = []; // x, y, shading per vertex
    this.facts = []; // level, filament per vertex
    this.indices = [];
    this.filaments = surface.level_filaments;
    this.stepX = surface.size_mm[0] / surface.width;
    // Millimetres per pixel in depth.
    this.stepY = surface.size_mm[1] / surface.height;
    this.halfX = surface.size_mm[0] / 2;
    this.halfY = surface.size_mm[1] / 2;
  }

  // corners: four times [grid x, grid y, shading, level], counted around the quad.
  add(corners, owner) {
    const first = this.places.length / 3;
    for (const [x, y, shade, level] of corners) {
      // Image rows run downwards, the model's y axis upwards.
      this.places.push(x * this.stepX - this.halfX, this.halfY - y * this.stepY, shade);
      this.facts.push(level, this.filaments[owner]);
    }
    this.indices.push(first, first + 1, first + 2, first, first + 2, first + 3);
  }

  // Handed to the GPU without further copies.
  arrays() {
    return {
      places: new Float32Array(this.places),
      // Level and filament travel together.
      facts: new Float32Array(this.facts),
      // Large plates need more than 65535 vertices.
      indices: new Uint32Array(this.indices),
    };
  }
}

// The four corner shadings of one pixel: north-west, north-east, south-east, south-west.
function shades(cells, x, y, level) {
  return [
    cells.corner(x, y, level), cells.corner(x + 1, y, level),
    // Same order as the quad in the mesh.
    cells.corner(x + 1, y + 1, level), cells.corner(x, y + 1, level),
  ];
}

const allEqual = (values) => values.every((value) => value === values[0]);

// The floor spans every stretch of inside pixels; call the result for each pixel of a row.
function floorOfRow(quads, y) {
  let inside = -1; // first pixel of the running floor stretch
  return (x, level) => {
    if (level !== OUTSIDE && inside < 0) inside = x;
    // The stretch ends at the first pixel outside the plate.
    if (level === OUTSIDE && inside >= 0) {
      quads.add([[inside, y, 0, FLOOR], [x, y, 0, FLOOR],
        // The floor faces the print bed.
        [x, y + 1, 0, FLOOR], [inside, y + 1, 0, FLOOR]], 0);
      inside = -1;
    }
  };
}

// Top faces and floor of one pixel row; flat neighbours are joined into one quad.
function addRow(cells, quads, y) {
  let start = 0; // first pixel of the running flat stretch
  let run = null; // {level, shade} of it
  const extendFloor = floorOfRow(quads, y);
  // Ends the flat stretch before the pixel "end".
  const close = (end) => {
    if (!run) return;
    const { level, shade } = run;
    // Flat stretch as one quad.
    quads.add([[start, y, shade, level], [end, y, shade, level],
      [end, y + 1, shade, level], [start, y + 1, shade, level]], level);
    run = null;
  };
  // One past the end closes the last stretch.
  for (let x = 0; x <= cells.width; x += 1) {
    // Walk the row until something changes.
    const level = cells.level(x, y);
    extendFloor(x, level);
    if (level === OUTSIDE) {
      // A different height ends the flat quad.
      close(x);
      // Nothing to draw outside the plate.
      continue;
    }
    const corners = shades(cells, x, y, level);
    const flat = allEqual(corners);
    // The flat stretch simply grows.
    if (flat && run && run.level === level && run.shade === corners[0]) continue;
    // The stretch ends before this pixel.
    close(x);
    if (flat) {
      start = x;
      // Start of a new stretch.
      run = { level, shade: corners[0] };
    // Shaded pixels cannot be joined.
    } else {
      // A shaded pixel keeps its own slope.
      const [nw, ne, se, sw] = corners;
      quads.add([[x, y, nw, level], [x + 1, y, ne, level],
        [x + 1, y + 1, se, level], [x, y + 1, sw, level]], level);
    }
  }
}

// A vertical wall on the edge between two pixels of different levels.
function addWall(cells, quads, ends, first, second) {
  if (first === second) return;
  // The outside counts as lower than every level.
  const rank = (level) => (level === OUTSIDE ? FLOOR : level);
  const [low, high] = rank(first) < rank(second) ? [first, second] : [second, first];
  const top = ([x, y]) => [x, y, cells.corner(x, y, high), high];
  // The lower edge lies on the lower level or the bed.
  const bottom = ([x, y]) =>
    low === OUTSIDE ? [x, y, 0, FLOOR] : [x, y, cells.corner(x, y, low), low];
  quads.add([top(ends[0]), top(ends[1]), bottom(ends[1]), bottom(ends[0])], high);
}

// Build the whole plate: tops, floor, inner walls and the outer side walls.
export function buildMesh(surface) {
  const cells = grid(surface);
  const quads = new Quads(surface);
  // Tops and floor first, walls after them.
  for (let y = 0; y < cells.height; y += 1) addRow(cells, quads, y);
  for (let y = 0; y < cells.height; y += 1) {
    // Edges between left and right neighbours, including the image border.
    for (let x = 0; x <= cells.width; x += 1) {
      addWall(cells, quads, [[x, y], [x, y + 1]], cells.level(x - 1, y), cells.level(x, y));
    }
  }
  for (let y = 0; y <= cells.height; y += 1) {
    // Edges between upper and lower neighbours.
    for (let x = 0; x < cells.width; x += 1) {
      addWall(cells, quads, [[x, y], [x + 1, y]], cells.level(x, y - 1), cells.level(x, y));
    }
  }
  return quads.arrays();
}

// Binary layout of the server: "RLS1", header length, JSON, levels, texture.
export function parseSurface(buffer) {
  const view = new DataView(buffer);
  const length = view.getUint32(4, true);
  // The header names sizes, heights and colours.
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 8, length)));
  const pixels = header.width * header.height;
  return {
    // Sizes and colours as the server sent them.
    ...header,
    // Views on the buffer, nothing is copied.
    levels: new Uint8Array(buffer, 8 + length, pixels),
    texture: new Uint8Array(buffer, 8 + length + pixels, pixels),
  };
}

/**
 * Tops after the user moved relief height or base, before the server answered.
 * used and now: {relief_scale, base_mm}; layer: layer height of the variant.
 */
export function liveTops(tops, used, now, layer) {
  const ratio = now.relief_scale / used.relief_scale;
  let height = tops[0] + now.base_mm - used.base_mm;
  // Every level rests on the one below.
  return tops.map((top, index) => {
    if (!index) return height;
    const band = (top - tops[index - 1]) * ratio;
    // Bands grow in whole layers, like in the print.
    height += ratio === 1 ? band : Math.ceil(band / layer - 1e-6) * layer;
    return Number(height.toFixed(4));
  });
}
