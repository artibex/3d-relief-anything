// A plain name for every colour, so that no information depends on seeing it.

// Hue ranges in degrees: [upper end, name].
const HUES = [
  [15, "red"], [40, "orange"], [52, "gold"], [65, "yellow"], [80, "olive"],
  [160, "green"], [190, "turquoise"], [250, "blue"], [290, "purple"],
  [335, "magenta"], [360, "red"],
];

export function parseHex(hex) {
  return [1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16));
}

export const toHex = (rgb) =>
  `#${rgb.map((value) => value.toString(16).padStart(2, "0")).join("")}`.toUpperCase();

function toHsl([red, green, blue]) {
  const [r, g, b] = [red / 255, green / 255, blue / 255];
  const high = Math.max(r, g, b);
  const low = Math.min(r, g, b);
  const light = (high + low) / 2;
  const span = high - low;
  if (span === 0) return [0, 0, light];
  const saturation = span / (1 - Math.abs(2 * light - 1));
  let hue;
  if (high === r) hue = ((g - b) / span) % 6;
  else if (high === g) hue = (b - r) / span + 2;
  else hue = (r - g) / span + 4;
  return [(hue * 60 + 360) % 360, saturation, light];
}

// Shade words for the hue names that have them.
function shaded(name, hue, light) {
  if (name === "red") {
    if (light < 0.3) return "dark_red";
    return light > 0.7 ? "pink" : "red";
  }
  if ((name === "orange" || name === "gold") && light < 0.35) return "brown";
  if ((name === "yellow" || name === "olive") && light < 0.35) return "olive";
  if (name === "green") {
    if (light < 0.28) return "dark_green";
    return light > 0.68 ? "light_green" : "green";
  }
  if (name === "blue") {
    if (light < 0.32) return "dark_blue";
    return light > 0.65 ? "light_blue" : "blue";
  }
  return name === "magenta" && light > 0.7 ? "pink" : name;
}

// Returns the translation key "colour_…" of a "#RRGGBB" value.
export function colourKey(hex) {
  const [hue, saturation, light] = toHsl(parseHex(hex));
  if (light < 0.12) return "colour_black";
  if (light > 0.92) return "colour_white";
  if (saturation < 0.15 || (light > 0.85 && saturation < 0.35)) {
    if (light < 0.35) return "colour_dark_grey";
    return light > 0.68 ? "colour_light_grey" : "colour_grey";
  }
  const name = HUES.find(([end]) => hue <= end)[1];
  return `colour_${shaded(name, hue, light)}`;
}
