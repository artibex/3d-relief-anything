// 3D view of a finished variant with three.js; turned by keys, buttons or drag.
import * as THREE from "../vendor/three/three.module.min.js";

const MAX_BANDS = 8; // the palette has at most eight colours
const TURN = Math.PI / 12;
const VERTEX_SHADER = `
  varying vec3 place;
  // Model coordinates go to the fragment shader for the height.
  void main() {
    place = position;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  // End of the vertex shader.
  }`;
// The colour follows the height like in the print; light comes from the face normal.
const FRAGMENT_SHADER = `
  uniform float bandFrom[${MAX_BANDS}];
  uniform vec3 bandColour[${MAX_BANDS}];
  // Unused slots of the arrays are ignored.
  uniform int bandCount;
  varying vec3 place;
  void main() {
    // Lowest band.
    vec3 colour = bandColour[0];
    // Later bands override earlier ones.
    for (int i = 1; i < ${MAX_BANDS}; i++) {
      if (i < bandCount && place.z > bandFrom[i] + 0.001) colour = bandColour[i];
    }
    vec3 normal = normalize(cross(dFdx(place), dFdy(place)));
    // Fixed light from the upper left, no scene lights.
    float light = 0.55 + 0.45 * abs(dot(normal, normalize(vec3(-0.4, 0.5, 0.75))));
    // Opaque like the printed plastic.
    gl_FragColor = vec4(colour * light, 1.0);
  }`;

export function hasWebGL() {
  // A canvas that is thrown away.
  const probe = document.createElement("canvas");
  // three.js needs WebGL 2.
  return Boolean(probe.getContext("webgl2"));
}

// Binary layout of the server: "RLF1", header length, JSON, arrays per part.
export function parseModel(buffer) {
  const view = new DataView(buffer);
  const length = view.getUint32(4, true);
  // The header describes the arrays that follow.
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 8, length)));
  let offset = 8 + length;
  const parts = header.parts.map((part) => {
    // Three floats per vertex.
    const vertices = new Float32Array(buffer, offset, part.vertices * 3);
    // Arrays are read in place, without copies.
    offset += vertices.byteLength;
    const faces = new Uint32Array(buffer, offset, part.triangles * 3);
    offset += faces.byteLength;
    // One mesh per part.
    return { colour: part.colour, vertices, faces };
  });
  // Sizes, colours and bands come from the header.
  return { ...header, parts };
}

// Raw sRGB values, because the shader writes them out unchanged.
function rawColour(hex) {
  const value = parseInt(hex.slice(1), 16);
  return new THREE.Vector3((value >> 16) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255);
}

// One shader material per part.
function material(model, part) {
  // Without bands a part has one filament from bottom to top.
  const bands = model.bands.length ? model.bands : [{ from: 0, colour: part.colour }];
  const from = new Array(MAX_BANDS).fill(0);
  const colour = Array.from({ length: MAX_BANDS }, () => new THREE.Vector3());
  // Fill the fixed-size uniform arrays.
  bands.slice(0, MAX_BANDS).forEach((band, index) => {
    from[index] = band.from;
    colour[index] = rawColour(model.colours[band.colour]);
  });
  // Uniforms carry the band table.
  return new THREE.ShaderMaterial({
    // Values of this part for the shared shader.
    uniforms: {
      bandFrom: { value: from },
      bandColour: { value: colour },
      // Number of used slots.
      bandCount: { value: bands.length },
    },
    // Both sides, because the simplified mesh may have gaps.
    vertexShader: VERTEX_SHADER,
    fragmentShader: FRAGMENT_SHADER,
    side: THREE.DoubleSide,
  });
}

// Owns renderer, scene and camera of one canvas.
export class ReliefViewer {
  // Transparent canvas, so the theme background shows.
  constructor(canvas) {
    this.canvas = canvas;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
    // Sharp on high-density screens without wasting memory.
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    // Only unlit meshes, so no lights are needed.
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(30, 4 / 3, 1, 10000);
    this.group = new THREE.Group();
    // Meshes are added to this group.
    this.scene.add(this.group);
    // A first distance until a model arrives.
    this.reset(100);
    this.bindInput();
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  // Start slightly from the front, at a distance that shows the whole plate.
  reset(size) {
    this.size = size;
    this.angle = 0;
    // Tilt is measured from the top view.
    this.tilt = 0.6;
    this.distance = size * 2.7;
  }

  show(model) {
    // Geometry and material are not freed automatically.
    this.group.children.forEach((mesh) => {
      // Free the GPU memory of the previous model.
      mesh.geometry.dispose();
      mesh.material.dispose();
    });
    this.group.clear();
    // Grows with every part.
    const box = new THREE.Box3();
    // Parts share one origin.
    model.parts.forEach((part) => {
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position", new THREE.BufferAttribute(part.vertices, 3));
      // Indexed triangles.
      geometry.setIndex(new THREE.BufferAttribute(part.faces, 1));
      // Needed to centre the plate.
      geometry.computeBoundingBox();
      box.union(geometry.boundingBox);
      this.group.add(new THREE.Mesh(geometry, material(model, part)));
    });
    // Middle of all parts.
    const centre = box.getCenter(new THREE.Vector3());
    // Turn around the middle of the plate.
    this.group.position.set(-centre.x, -centre.y, -centre.z);
    this.reset(Math.max(model.size_mm[0], model.size_mm[1]));
    this.draw();
  }

  // Drawing happens only on changes, so an idle page costs nothing.
  draw() {
    const { clientWidth: width, clientHeight: height } = this.canvas;
    if (!width || !height) return;
    // Keep the CSS size; only the drawing buffer follows.
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    // Horizontal distance from the axis.
    const flat = this.distance * Math.sin(this.tilt);
    // The camera orbits the vertical axis.
    this.camera.position.set(flat * Math.sin(this.angle), -flat * Math.cos(this.angle),
      this.distance * Math.cos(this.tilt));
    this.camera.up.set(-Math.sin(this.angle), Math.cos(this.angle), 0);
    // Always look at the middle.
    this.camera.lookAt(0, 0, 0);
    // One frame per change.
    this.renderer.render(this.scene, this.camera);
  }

  turn(direction) {
    if (direction === "left") this.angle -= TURN;
    // Quarter steps of a right angle.
    if (direction === "right") this.angle += TURN;
    // Straight from the top is the limit upwards.
    if (direction === "up") this.tilt = Math.max(0, this.tilt - TURN);
    if (direction === "down") this.tilt = Math.min(1.45, this.tilt + TURN);
    if (direction === "in") this.distance = Math.max(this.size * 0.6, this.distance / 1.2);
    // Zoom stays within useful bounds.
    if (direction === "out") this.distance = Math.min(this.size * 6, this.distance * 1.2);
    // Show the new view.
    this.draw();
  }

  bindInput() {
    const keys = {
      // Same directions as the buttons.
      ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down",
      // Keys for zoom.
      "+": "in", "-": "out",
    };
    this.canvas.addEventListener("keydown", (event) => {
      if (!(event.key in keys)) return;
      // Only for keys that are used here.
      event.preventDefault();
      // Arrow keys must not scroll the page.
      this.turn(keys[event.key]);
    });
    let last = null;
    this.canvas.addEventListener("pointerdown", (event) => {
      // Keep receiving moves outside the canvas.
      this.canvas.setPointerCapture(event.pointerId);
      // Start of a drag.
      last = event;
    });
    this.canvas.addEventListener("pointermove", (event) => {
      if (!last) return;
      // Horizontal drag turns the model.
      this.angle -= (event.clientX - last.clientX) * 0.01;
      // Stay above the plate.
      this.tilt = Math.min(1.45, Math.max(0, this.tilt - (event.clientY - last.clientY) * 0.01));
      last = event;
      this.draw();
    });
    // Releasing stops turning.
    this.canvas.addEventListener("pointerup", () => {
      // End of the drag.
      last = null;
    });
  }
}
