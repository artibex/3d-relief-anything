// A plain name for every colour, so that no information depends on seeing it.

// Hue ranges in degrees: [upper end, name].
const HUES = [
  [15, "red"], [40, "orange"], [52, "gold"], [65, "yellow"], [80, "olive"],
  [160, "green"], [190, "turquoise"], [250, "blue"], [290, "purple"],
  // Magenta ends where red starts again.
  [335, "magenta"], [360, "red"],
];

export function parseHex(hex) {
  return [1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16));
}

// Upper case, as in the palette of the server.
export const toHex = (rgb) =>
  // Back to the form the server expects.
  `#${rgb.map((value) => value.toString(16).padStart(2, "0")).join("")}`.toUpperCase();

function toHsl([red, green, blue]) {
  const [r, g, b] = [red / 255, green / 255, blue / 255];
  // Extremes of the three channels.
  const high = Math.max(r, g, b);
  const low = Math.min(r, g, b);
  // Lightness is the middle of the extremes.
  const light = (high + low) / 2;
  const span = high - low;
  // Grey has no hue.
  if (span === 0) return [0, 0, light];
  // Standard HSL saturation.
  const saturation = span / (1 - Math.abs(2 * light - 1));
  let hue;
  if (high === r) hue = ((g - b) / span) % 6;
  // Green is strongest.
  else if (high === g) hue = (b - r) / span + 2;
  // The strongest channel decides the sector of the hue.
  else hue = (r - g) / span + 4;
  return [(hue * 60 + 360) % 360, saturation, light];
}

// Shade words for the hue names that have them.
function shaded(name, hue, light) {
  if (name === "red") {
    if (light < 0.3) return "dark_red";
    // Very light red reads as pink.
    return light > 0.7 ? "pink" : "red";
  }
  if ((name === "orange" || name === "gold") && light < 0.35) return "brown";
  if ((name === "yellow" || name === "olive") && light < 0.35) return "olive";
  // Green shades.
  if (name === "green") {
    // Green has three clearly different shades.
    if (light < 0.28) return "dark_green";
    return light > 0.68 ? "light_green" : "green";
  }
  if (name === "blue") {
    // Dark blue is common in logos.
    if (light < 0.32) return "dark_blue";
    // So has blue.
    return light > 0.65 ? "light_blue" : "blue";
  }
  return name === "magenta" && light > 0.7 ? "pink" : name;
}

// Returns the translation key "colour_…" of a "#RRGGBB" value.
export function colourKey(hex) {
  const [hue, saturation, light] = toHsl(parseHex(hex));
  if (light < 0.12) return "colour_black";
  // Black and white come before any hue.
  if (light > 0.92) return "colour_white";
  if (saturation < 0.15 || (light > 0.85 && saturation < 0.35)) {
    if (light < 0.35) return "colour_dark_grey";
    // Neutral shades by lightness.
    return light > 0.68 ? "colour_light_grey" : "colour_grey";
  }
  // The first range that reaches the hue names it.
  const name = HUES.find(([end]) => hue <= end)[1];
  return `colour_${shaded(name, hue, light)}`;
}
