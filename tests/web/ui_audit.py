"""Page audits of the browser check: contrast, sizes, covering and screenshots.

Usage: imported by ``ui_check.py``; the JavaScript runs inside the page.
"""
from __future__ import annotations

MAX_TABS = 120  # keyboard walk before giving up
GPU = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
# The model is current and more answers than n have arrived.
SETTLED = """n => { const box = document.getElementById('canvas-box');
  return box.dataset.busy === 'false' && Number(box.dataset.surfaces) > n }"""
# Viewport, device scale and colour scheme of every pass.
VIEWS = {
    "desktop-dark": ((1280, 900), 1, "dark"),
    "desktop-light": ((1280, 900), 1, "light"),
    "phone-dark": ((390, 844), 2, "dark"),
    # 200 % browser zoom halves the CSS pixels of a 1280 x 900 window.
    "zoom200-light": ((640, 450), 2, "light"),
}

# Lists every visible text with its contrast and size, and targets that are too small.
AUDIT = """() => {
  const channels = (colour) => (colour.match(/[\\d.]+/g) || []).map(Number);
  const luminance = ([r, g, b]) => [r, g, b].map((v) => v / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const background = (node) => {
    for (; node; node = node.parentElement) {
      const colour = channels(getComputedStyle(node).backgroundColor);
      if (colour.length === 3 || colour[3] > 0) return colour;
    }
    return channels(getComputedStyle(document.body).backgroundColor);
  };
  const problems = [];
  let lowest = 99, smallest = 999;
  for (const node of document.querySelectorAll("body *")) {
    const own = [...node.childNodes]
      .some((c) => c.nodeType === 3 && c.textContent.trim());
    const form = node.matches("select, input[type=text], input[type=number]");
    const box = node.getBoundingClientRect();
    if (!(own || form) || box.width < 2 || box.height < 2) continue;
    const skipped = ".visually-hidden, .skip-link, option, [hidden], noscript";
    if (node.closest(skipped)) continue;
    if (!node.checkVisibility()) continue;
    const style = getComputedStyle(node);
    const pair = [luminance(channels(style.color)), luminance(background(node))].sort();
    const ratio = (pair[1] + 0.05) / (pair[0] + 0.05);
    const size = parseFloat(style.fontSize);
    lowest = Math.min(lowest, ratio); smallest = Math.min(smallest, size);
    const label = node.textContent.trim().slice(0, 30);
    if (ratio < 7 || size < 17.9) problems.push(
      `${node.tagName} "${label}" contrast ${ratio.toFixed(1)} size ${size}`);
  }
  const targets = "button, a.button, select, summary, input[type=range], "
    + "input[type=number], .segments label";
  const small = [...document.querySelectorAll(targets)]
    .filter((n) => n.checkVisibility() && n.getBoundingClientRect().height > 1)
    .filter((n) => n.getBoundingClientRect().height < 43.5
      || n.getBoundingClientRect().width < 43.5)
    .map((n) => `small target ${n.tagName}#${n.id} `
      + n.textContent.trim().slice(0, 30));
  // Horizontal scrolling of the page or of the control column hides content.
  const column = document.querySelector(".panel-scroll");
  const overflow = Math.max(document.documentElement.scrollWidth - window.innerWidth,
    column ? column.scrollWidth - column.clientWidth : 0);
  return { problems, lowest, smallest, small, overflow };
}"""

# Is the focused element free, or does a sticky part or the edge hide its middle?
COVERED = """() => {
  const node = document.activeElement;
  if (!node || node === document.body || node.matches(".skip-link")) return "";
  const box = node.getBoundingClientRect();
  const points = [[0.5, 0.5], [0.2, 0.3], [0.8, 0.7]];
  const free = points.some(([fx, fy]) => {
    const [x, y] = [box.left + box.width * fx, box.top + box.height * fy];
    const hit = document.elementFromPoint(x, y);
    const label = node.closest("label");
    return hit && (node === hit || node.contains(hit) || label?.contains(hit));
  });
  if (free) return "";
  const [top, bottom] = [Math.round(box.top), Math.round(box.bottom)];
  return `covered: ${node.tagName}#${node.id} at ${top}..${bottom}`;
}"""

# Is the main button (or the progress that replaces it) fully inside the window?
MAIN_VISIBLE = """() => {
  const node = [...document.querySelectorAll("#start-build, #cancel-build")]
    .find((n) => n.checkVisibility());
  if (!node) return "main button not shown";
  const box = node.getBoundingClientRect();
  const inside = box.top >= 0 && box.left >= 0
    && box.bottom <= window.innerHeight + 0.5 && box.right <= window.innerWidth + 0.5;
  const [x, y] = [box.left + box.width / 2, box.top + box.height / 2];
  const hit = document.elementFromPoint(x, y);
  if (!inside) return `main button outside the window: ${box.top}..${box.bottom}`;
  return node === hit || node.contains(hit) ? "" : "main button is covered";
}"""

# Height of the page and of the scrolling control column.
HEIGHTS = """() => [document.documentElement.scrollHeight,
  document.querySelector(".panel-scroll")?.scrollHeight ?? 0]"""
