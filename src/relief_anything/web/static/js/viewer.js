// 3D view of a finished variant with three.js; turned by keys, buttons or drag.
import * as THREE from "../vendor/three/three.module.min.js";

const MAX_BANDS = 8; // the palette has at most eight colours
const TURN = Math.PI / 12;
const VERTEX_SHADER = `
  varying vec3 place;
  void main() {
    place = position;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }`;
// The colour follows the height like in the print; light comes from the face normal.
const FRAGMENT_SHADER = `
  uniform float bandFrom[${MAX_BANDS}];
  uniform vec3 bandColour[${MAX_BANDS}];
  uniform int bandCount;
  varying vec3 place;
  void main() {
    vec3 colour = bandColour[0];
    for (int i = 1; i < ${MAX_BANDS}; i++) {
      if (i < bandCount && place.z > bandFrom[i] + 0.001) colour = bandColour[i];
    }
    vec3 normal = normalize(cross(dFdx(place), dFdy(place)));
    float light = 0.55 + 0.45 * abs(dot(normal, normalize(vec3(-0.4, 0.5, 0.75))));
    gl_FragColor = vec4(colour * light, 1.0);
  }`;

export function hasWebGL() {
  const probe = document.createElement("canvas");
  return Boolean(probe.getContext("webgl2"));
}

// Binary layout of the server: "RLF1", header length, JSON, arrays per part.
export function parseModel(buffer) {
  const view = new DataView(buffer);
  const length = view.getUint32(4, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 8, length)));
  let offset = 8 + length;
  const parts = header.parts.map((part) => {
    const vertices = new Float32Array(buffer, offset, part.vertices * 3);
    offset += vertices.byteLength;
    const faces = new Uint32Array(buffer, offset, part.triangles * 3);
    offset += faces.byteLength;
    return { colour: part.colour, vertices, faces };
  });
  return { ...header, parts };
}

// Raw sRGB values, because the shader writes them out unchanged.
function rawColour(hex) {
  const value = parseInt(hex.slice(1), 16);
  return new THREE.Vector3((value >> 16) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255);
}

function material(model, part) {
  // Without bands a part has one filament from bottom to top.
  const bands = model.bands.length ? model.bands : [{ from: 0, colour: part.colour }];
  const from = new Array(MAX_BANDS).fill(0);
  const colour = Array.from({ length: MAX_BANDS }, () => new THREE.Vector3());
  bands.slice(0, MAX_BANDS).forEach((band, index) => {
    from[index] = band.from;
    colour[index] = rawColour(model.colours[band.colour]);
  });
  return new THREE.ShaderMaterial({
    uniforms: {
      bandFrom: { value: from },
      bandColour: { value: colour },
      bandCount: { value: bands.length },
    },
    vertexShader: VERTEX_SHADER,
    fragmentShader: FRAGMENT_SHADER,
    side: THREE.DoubleSide,
  });
}

export class ReliefViewer {
  constructor(canvas) {
    this.canvas = canvas;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(30, 4 / 3, 1, 10000);
    this.group = new THREE.Group();
    this.scene.add(this.group);
    this.reset(100);
    this.bindInput();
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  // Start slightly from the front, at a distance that shows the whole plate.
  reset(size) {
    this.size = size;
    this.angle = 0;
    this.tilt = 0.6;
    this.distance = size * 2.7;
  }

  show(model) {
    this.group.children.forEach((mesh) => {
      mesh.geometry.dispose();
      mesh.material.dispose();
    });
    this.group.clear();
    const box = new THREE.Box3();
    model.parts.forEach((part) => {
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position", new THREE.BufferAttribute(part.vertices, 3));
      geometry.setIndex(new THREE.BufferAttribute(part.faces, 1));
      geometry.computeBoundingBox();
      box.union(geometry.boundingBox);
      this.group.add(new THREE.Mesh(geometry, material(model, part)));
    });
    const centre = box.getCenter(new THREE.Vector3());
    this.group.position.set(-centre.x, -centre.y, -centre.z);
    this.reset(Math.max(model.size_mm[0], model.size_mm[1]));
    this.draw();
  }

  // Drawing happens only on changes, so an idle page costs nothing.
  draw() {
    const { clientWidth: width, clientHeight: height } = this.canvas;
    if (!width || !height) return;
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    const flat = this.distance * Math.sin(this.tilt);
    this.camera.position.set(flat * Math.sin(this.angle), -flat * Math.cos(this.angle),
      this.distance * Math.cos(this.tilt));
    this.camera.up.set(-Math.sin(this.angle), Math.cos(this.angle), 0);
    this.camera.lookAt(0, 0, 0);
    this.renderer.render(this.scene, this.camera);
  }

  turn(direction) {
    if (direction === "left") this.angle -= TURN;
    if (direction === "right") this.angle += TURN;
    if (direction === "up") this.tilt = Math.max(0, this.tilt - TURN);
    if (direction === "down") this.tilt = Math.min(1.45, this.tilt + TURN);
    if (direction === "in") this.distance = Math.max(this.size * 0.6, this.distance / 1.2);
    if (direction === "out") this.distance = Math.min(this.size * 6, this.distance * 1.2);
    this.draw();
  }

  bindInput() {
    const keys = {
      ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down",
      "+": "in", "-": "out",
    };
    this.canvas.addEventListener("keydown", (event) => {
      if (!(event.key in keys)) return;
      event.preventDefault();
      this.turn(keys[event.key]);
    });
    let last = null;
    this.canvas.addEventListener("pointerdown", (event) => {
      this.canvas.setPointerCapture(event.pointerId);
      last = event;
    });
    this.canvas.addEventListener("pointermove", (event) => {
      if (!last) return;
      this.angle -= (event.clientX - last.clientX) * 0.01;
      this.tilt = Math.min(1.45, Math.max(0, this.tilt - (event.clientY - last.clientY) * 0.01));
      last = event;
      this.draw();
    });
    this.canvas.addEventListener("pointerup", () => {
      last = null;
    });
  }
}
