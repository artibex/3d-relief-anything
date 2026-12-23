// The 3D view of the height field with three.js; turned by keys, buttons or drag.
import * as THREE from "../vendor/three/three.module.min.js";
import { buildMesh } from "./mesh.js";

const MAX_LEVELS = 12; // eight colours plus the engraved floor, with room
const MAX_FILAMENTS = 8;
const TURN = Math.PI / 12;
const TILT_START = 0.68; // radians from the top view
const TILT_LIMIT = 1.4; // the bed is never seen from below
const FIELD_OF_VIEW = 26;
const SHADOW_STEPS = 14; // samples towards the light per pixel
const VERTEX_SHADER = `
  attribute vec2 facts; // level and filament of the vertex
  uniform float tops[${MAX_LEVELS}];
  uniform float textureMm;
  varying vec3 place;
  // Filament of the body, used by "parts".
  varying float owner;
  void main() {
    int level = int(floor(facts.x + 0.5));
    // position.z carries the shading; level -1 is the print bed.
    float height = level < 0 ? 0.0 : tops[level] + position.z * textureMm;
    place = vec3(position.xy, height);
    owner = facts.y;
    // Ordinary camera projection.
    gl_Position = projectionMatrix * modelViewMatrix * vec4(place, 1.0);
  }`;
// Layer variants colour by height like the print, "parts" by the body.
const FRAGMENT_SHADER = `
  uniform float tops[${MAX_LEVELS}];
  uniform float levelFilament[${MAX_LEVELS}];
  // Raw sRGB filament colours.
  uniform vec3 colours[${MAX_FILAMENTS}];
  uniform int levelCount;
  uniform bool layered;
  uniform sampler2D heights; // level and shading of every pixel
  uniform vec2 plate;
  uniform float textureMm;
  varying vec3 place;
  // Filament of the body.
  varying float owner;
  // Height of the pixel under a point of the plate.
  float heightAt(vec2 point) {
    vec2 spot = vec2(point.x / plate.x + 0.5, 0.5 - point.y / plate.y);
    if (spot.x < 0.0 || spot.y < 0.0 || spot.x > 1.0 || spot.y > 1.0) return 0.0;
    // Two bytes per pixel: level and shading.
    vec2 cell = texture2D(heights, spot).rg * 255.0;
    int level = int(floor(cell.r + 0.5));
    return level >= ${MAX_LEVELS} ? 0.0 : tops[level] + cell.g / 255.0 * textureMm;
  }
  // Shadow of higher parts, cast towards the lower right like the light.
  float shadow() {
    float reach = max(plate.x, plate.y) / 420.0;
    for (int i = 1; i <= ${SHADOW_STEPS}; i++) {
      // Walk towards the light.
      float along = reach * float(i);
      vec2 point = place.xy + vec2(-0.63, 0.78) * along;
      if (heightAt(point) > place.z + 0.05 + along * 0.55) return 0.68;
    }
    // Nothing higher in the way.
    return 1.0;
  }
  // Start with the base filament.
  void main() {
    float filament = levelFilament[0];
    if (layered) {
      // Layer variants: the highest band below the pixel wins.
      for (int i = 1; i < ${MAX_LEVELS}; i++) {
        // The height decides which filament is printed there.
        if (i < levelCount && place.z > tops[i - 1] + 0.002) filament = levelFilament[i];
      }
    } else if (place.z > tops[0] + 0.002) {
      filament = owner;
    }
    // Look up the filament colour.
    vec3 colour = colours[int(floor(filament + 0.5))];
    // Face normal from neighbouring pixels keeps walls crisp.
    vec3 normal = normalize(cross(dFdx(place), dFdy(place)));
    // One fixed light from the upper left; flat tops show the true colour.
    vec3 sun = normalize(vec3(-0.45, 0.55, 0.70));
    float facing = max(dot(normal, sun), 0.0);
    float shade = 0.46 + 0.54 * facing / sun.z;
    // A small glint keeps the edges of black filament visible.
    float glint = 0.06 * (1.0 - normal.z * normal.z) + 0.05 * facing * facing;
    // Only surfaces that look upwards receive the cast shadow.
    if (normal.z > 0.7) shade *= shadow();
    gl_FragColor = vec4(colour * shade + glint, 1.0);
  }`;

// Checked before three.js creates a renderer.
export function hasWebGL() {
  // A canvas that is thrown away; three.js needs WebGL 2.
  return Boolean(document.createElement("canvas").getContext("webgl2"));
}

// Raw sRGB values, because the shader writes them out unchanged.
function rawColour(hex) {
  const value = parseInt(hex.slice(1), 16);
  return new THREE.Vector3((value >> 16) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255);
}

// Fill a fixed-size uniform array.
const padded = (values, length, filler) =>
  Array.from({ length }, (_, index) => values[index] ?? filler);

// Level and shading as a small picture that the shader can look up.
function heightTexture({ width, height, levels, texture }) {
  const cells = new Uint8Array(width * height * 2);
  for (let index = 0; index < levels.length; index += 1) {
    // Level in the red channel.
    cells[2 * index] = levels[index];
    cells[2 * index + 1] = texture[index];
  }
  const picture = new THREE.DataTexture(cells, width, height, THREE.RGFormat);
  // Rows are tightly packed two-byte pixels.
  picture.unpackAlignment = 1;
  picture.needsUpdate = true;
  return picture;
}

// One material; only its values change later.
function shaderMaterial() {
  return new THREE.ShaderMaterial({
    uniforms: {
      // Heights of the levels in mm.
      tops: { value: new Array(MAX_LEVELS).fill(0) },
      // Set from the slider.
      textureMm: { value: 0 },
      levelFilament: { value: new Array(MAX_LEVELS).fill(0) },
      colours: { value: padded([], MAX_FILAMENTS, new THREE.Vector3()) },
      // Used levels of the array.
      levelCount: { value: 1 },
      // Off for "parts".
      layered: { value: true },
      heights: { value: null },
      plate: { value: new THREE.Vector2(1, 1) },
    },
    // The shaders above.
    vertexShader: VERTEX_SHADER,
    // The colour is decided per pixel.
    fragmentShader: FRAGMENT_SHADER,
    side: THREE.DoubleSide,
  });
}

// Owns renderer, scene and camera of one canvas.
export class ReliefViewer {
  constructor(canvas) {
    this.canvas = canvas;
    // Transparent, so the theme shows behind the plate.
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
    // Sharp on high-density screens without wasting memory.
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(FIELD_OF_VIEW, 1, 1, 20000);
    // Shared by all meshes.
    this.material = shaderMaterial();
    this.mesh = null;
    this.size = [100, 100];
    // Replaced by the first look.
    this.top = 1;
    // A first camera position.
    this.reset();
    this.bindInput();
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  // Empty picture and a fresh camera for another image.
  clear() {
    if (this.mesh) {
      this.scene.remove(this.mesh);
      // Free the GPU memory.
      this.mesh.geometry.dispose();
      this.mesh = null;
    }
    this.renderer.clear();
    // Default view.
    this.reset();
  }

  // New geometry; the camera stays where the user left it.
  setSurface(surface) {
    const { places, facts, indices } = buildMesh(surface);
    const geometry = new THREE.BufferGeometry();
    // x, y and shading of every vertex.
    geometry.setAttribute("position", new THREE.BufferAttribute(places, 3));
    geometry.setAttribute("facts", new THREE.BufferAttribute(facts, 2));
    geometry.setIndex(new THREE.BufferAttribute(indices, 1));
    // One mesh, rebuilt per surface.
    const mesh = new THREE.Mesh(geometry, this.material);
    // Heights exist only in the shader, so culling by bounds would be wrong.
    mesh.frustumCulled = false;
    if (this.mesh) {
      this.scene.remove(this.mesh);
      // The previous geometry is no longer needed.
      this.mesh.geometry.dispose();
    }
    this.mesh = mesh;
    this.size = surface.size_mm;
    // Free the previous height picture.
    this.material.uniforms.heights.value?.dispose();
    // The shadow needs the new heights.
    this.material.uniforms.heights.value = heightTexture(surface);
    this.material.uniforms.plate.value.set(...surface.size_mm);
    this.scene.add(mesh);
    // Show the new shape at once.
    this.draw();
  }

  // Heights and colours, cheap enough for every step of a slider.
  setLook({ tops, textureMm, levelFilaments, colours, layered }) {
    const uniforms = this.material.uniforms;
    uniforms.tops.value = padded(tops, MAX_LEVELS, tops.at(-1));
    // Shading height in mm.
    uniforms.textureMm.value = textureMm;
    uniforms.levelFilament.value = padded(levelFilaments, MAX_LEVELS, levelFilaments.at(-1));
    uniforms.colours.value = padded(colours.map(rawColour), MAX_FILAMENTS, new THREE.Vector3());
    // Bands above the last level are ignored.
    uniforms.levelCount.value = tops.length;
    // Stripes on the walls or not.
    uniforms.layered.value = layered;
    this.top = tops.at(-1) + textureMm;
    this.draw();
  }

  // Start slightly from the front, showing the whole plate.
  reset(tilt = TILT_START) {
    this.angle = 0;
    this.tilt = tilt;
    // Fit the plate again.
    this.zoom = 1;
    this.draw();
  }

  fromAbove() {
    // Straight down.
    this.reset(0);
  }

  // Unit vectors of the camera: towards it, to its right and upwards.
  axes() {
    const [sine, cosine] = [Math.sin(this.angle), Math.cos(this.angle)];
    const [flat, high] = [Math.sin(this.tilt), Math.cos(this.tilt)];
    // Right and up span the picture plane.
    return {
      back: new THREE.Vector3(flat * sine, -flat * cosine, high),
      right: new THREE.Vector3(cosine, sine, 0),
      // Up is perpendicular to right and back.
      up: new THREE.Vector3(-high * sine, high * cosine, flat),
    };
  }

  // Smallest distance at which all corners of the plate are inside the picture.
  fitDistance({ back, right, up }) {
    const vertical = Math.tan((FIELD_OF_VIEW * Math.PI) / 360);
    const horizontal = vertical * this.camera.aspect;
    // Each corner asks for some distance.
    let distance = 0;
    for (let index = 0; index < 8; index += 1) {
      // The three bits choose the side of the bounding box.
      const corner = new THREE.Vector3(
        (index & 1 ? 0.5 : -0.5) * this.size[0],
        (index & 2 ? 0.5 : -0.5) * this.size[1],
        // Upper or lower face of the box.
        (index & 4 ? 0.5 : -0.5) * this.top);
      const needed = Math.max(
        Math.abs(corner.dot(right)) / horizontal, Math.abs(corner.dot(up)) / vertical);
      // The farthest corner wins.
      distance = Math.max(distance, corner.dot(back) + needed);
    }
    // A small margin around the plate.
    return distance * 1.05;
  }

  // Drawing happens only on changes, at most once per frame.
  draw() {
    this.frame ??= requestAnimationFrame(() => {
      this.frame = undefined;
      // Several changes give one frame.
      this.render();
    });
  }

  render() {
    const { clientWidth: width, clientHeight: height } = this.canvas;
    // Nothing to draw yet.
    if (!width || !height || !this.mesh) return;
    // Keep the CSS size; only the drawing buffer follows.
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    // Camera orientation for this angle.
    const axes = this.axes();
    const middle = new THREE.Vector3(0, 0, this.top / 2);
    const distance = this.fitDistance(axes) * this.zoom;
    // Orbit around the middle of the plate.
    this.camera.position.copy(axes.back).multiplyScalar(distance).add(middle);
    // Keeps the plate upright when turning.
    this.camera.up.copy(axes.up);
    this.camera.lookAt(middle);
    this.renderer.render(this.scene, this.camera);
    // Tells tests which view is on screen.
    this.canvas.dataset.view = [this.angle, this.tilt, this.zoom].map((v) => v.toFixed(2)).join();
  }

  turn(direction) {
    if (direction === "left") this.angle -= TURN;
    // Fifteen degrees per press.
    if (direction === "right") this.angle += TURN;
    // Straight from the top is the limit upwards.
    if (direction === "up") this.tilt = Math.max(0, this.tilt - TURN);
    if (direction === "down") this.tilt = Math.min(TILT_LIMIT, this.tilt + TURN);
    if (direction === "in") this.zoom = Math.max(0.3, this.zoom / 1.2);
    // Zoom stays within useful bounds.
    if (direction === "out") this.zoom = Math.min(2.5, this.zoom * 1.2);
    this.draw();
  }

  bindInput() {
    // Keys as on the view buttons.
    const keys = {
      // Same directions as the buttons.
      ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down",
      "+": "in", "-": "out",
    };
    this.canvas.addEventListener("keydown", (event) => {
      // Other keys keep their meaning.
      if (!(event.key in keys)) return;
      // Arrow keys must not scroll the page.
      event.preventDefault();
      this.turn(keys[event.key]);
    });
    let last = null;
    // Releasing stops turning.
    const end = () => { last = null; };
    this.canvas.addEventListener("pointerdown", (event) => {
      // Keep receiving moves outside the canvas.
      this.canvas.setPointerCapture(event.pointerId);
      last = event;
    });
    this.canvas.addEventListener("pointermove", (event) => {
      // Only while the button is held.
      if (!last) return;
      this.angle -= (event.clientX - last.clientX) * 0.01;
      const tilt = this.tilt - (event.clientY - last.clientY) * 0.01;
      // Stay above the plate.
      this.tilt = Math.min(TILT_LIMIT, Math.max(0, tilt));
      // Next move is measured from here.
      last = event;
      this.draw();
    });
    this.canvas.addEventListener("pointerup", end);
    // Also when the browser takes the pointer away.
    this.canvas.addEventListener("pointercancel", end);
  }
}
