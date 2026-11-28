import * as THREE from "three";
import { EDGE_ARC_SEGMENTS } from "./semanticRelationEdges";
import {
  vi,
} from "vitest";
import {
  DomAnchorProvider,
  type SpatialMessageAnchor,
} from "../geometry/domAnchorProvider";
import {
  type ResolvedSpatialPalette,
} from "../geometry/spatialPalette";

export function messageAnchor(): SpatialMessageAnchor {
  const bounds = rect(0, 0, 1000, 500);
  return {
    id: "message",
    role: "assistant",
    side: 1,
    visible: true,
    overscanOnly: false,
    screenX: 700,
    screenY: 220,
    rect: rect(450, 180, 250, 80),
    readerRect: bounds,
    world: new THREE.Vector3(2, 0, -5.3),
    leftWorld: new THREE.Vector3(-1, 0, -5.3),
    rightWorld: new THREE.Vector3(2, 0, -5.3),
    centerWorld: new THREE.Vector3(0.5, 0, -5.3),
  };
}

export function cloneAnchor(anchor: SpatialMessageAnchor): SpatialMessageAnchor {
  return {
    ...anchor,
    world: anchor.world.clone(),
    leftWorld: anchor.leftWorld.clone(),
    rightWorld: anchor.rightWorld.clone(),
    centerWorld: anchor.centerWorld.clone(),
  };
}

export function projectedAnchor(
  coordinates: DomAnchorProvider,
  id: string,
  role: SpatialMessageAnchor["role"],
  message: DOMRect,
  reader: DOMRect,
): SpatialMessageAnchor {
  const side: -1 | 1 = role === "user" ? -1 : 1;
  const screenY = message.top + message.height * 0.5;
  const leftWorld = coordinates.screenToWorldAtZ(message.left, screenY, -5.3);
  const rightWorld = coordinates.screenToWorldAtZ(message.right, screenY, -5.3);
  return {
    id,
    role,
    side,
    visible: true,
    overscanOnly: false,
    screenX: side < 0 ? message.left : message.right,
    screenY,
    rect: message,
    readerRect: reader,
    world: (side < 0 ? leftWorld : rightWorld).clone(),
    leftWorld,
    rightWorld,
    centerWorld: coordinates.screenToWorldAtZ(
      message.left + message.width * 0.5,
      screenY,
      -5.3,
    ),
  };
}

export function projectedBounds(
  mesh: THREE.Mesh<THREE.PlaneGeometry>,
  camera: THREE.PerspectiveCamera,
  viewport: DOMRect,
): DOMRect {
  mesh.updateMatrixWorld(true);
  const positions = mesh.geometry.getAttribute("position");
  const points: THREE.Vector3[] = [];
  for (let index = 0; index < positions.count; index += 1) {
    points.push(
      new THREE.Vector3()
        .fromBufferAttribute(positions, index)
        .applyMatrix4(mesh.matrixWorld)
        .project(camera),
    );
  }
  const left = Math.min(
    ...points.map((point) => viewport.left + (point.x + 1) * viewport.width * 0.5),
  );
  const right = Math.max(
    ...points.map((point) => viewport.left + (point.x + 1) * viewport.width * 0.5),
  );
  const top = Math.min(
    ...points.map((point) => viewport.top + (1 - point.y) * viewport.height * 0.5),
  );
  const bottom = Math.max(
    ...points.map((point) => viewport.top + (1 - point.y) * viewport.height * 0.5),
  );
  return rect(left, top, right - left, bottom - top);
}

export function contains(outer: DOMRect, inner: DOMRect): boolean {
  return inner.left >= outer.left - 1e-6 &&
    inner.top >= outer.top - 1e-6 &&
    inner.right <= outer.right + 1e-6 &&
    inner.bottom <= outer.bottom + 1e-6;
}

export function intersects(left: DOMRect, right: DOMRect): boolean {
  return left.left < right.right - 1e-6 &&
    left.right > right.left + 1e-6 &&
    left.top < right.bottom - 1e-6 &&
    left.bottom > right.top + 1e-6;
}

export function overlapRatio(left: DOMRect, right: DOMRect): number {
  const overlapWidth = Math.max(
    0,
    Math.min(left.right, right.right) - Math.max(left.left, right.left),
  );
  const overlapHeight = Math.max(
    0,
    Math.min(left.bottom, right.bottom) - Math.max(left.top, right.top),
  );
  const smallerArea = Math.min(
    left.width * left.height,
    right.width * right.height,
  );
  return smallerArea <= 0 ? 0 : overlapWidth * overlapHeight / smallerArea;
}

export function edgeColorPeak(
  colors: THREE.BufferAttribute | THREE.InterleavedBufferAttribute,
  edgeIndex: number,
): number {
  // The anchor end of an arc: its first vertex.
  const vertexIndex = edgeIndex * EDGE_ARC_SEGMENTS * 2;
  return Math.max(
    colors.getX(vertexIndex),
    colors.getY(vertexIndex),
    colors.getZ(vertexIndex),
  );
}

export function fakeCanvasContext(): Partial<CanvasRenderingContext2D> {
  return {
    beginPath: vi.fn(),
    clip: vi.fn(),
    clearRect: vi.fn(),
    closePath: vi.fn(),
    drawImage: vi.fn(),
    fill: vi.fn(),
    fillText: vi.fn(),
    lineTo: vi.fn(),
    measureText: vi.fn((value: string) => ({ width: value.length * 12 }) as TextMetrics),
    moveTo: vi.fn(),
    quadraticCurveTo: vi.fn(),
    restore: vi.fn(),
    save: vi.fn(),
    stroke: vi.fn(),
  };
}

export function decodedImage(naturalWidth: number, naturalHeight: number): HTMLImageElement {
  const image = document.createElement("img");
  Object.defineProperties(image, {
    naturalWidth: { configurable: true, value: naturalWidth },
    naturalHeight: { configurable: true, value: naturalHeight },
  });
  return image;
}

export function palette(
  overrides: Partial<Omit<ResolvedSpatialPalette, "key">>,
): ResolvedSpatialPalette {
  const values = {
    surface: "#06151c",
    text: "#edf7ff",
    muted: "#9eb3be",
    user: "#78a8ff",
    assistant: "#74dce5",
    neutral: "#a4b5bf",
    emphasis: "#9cf2e7",
    edgeMuted: "#52717b",
    hologram: "#7fe0f2",
    selected: "#ffebcb",
    hover: "#70ddec",
    attention: "#f0c674",
    ...overrides,
  };
  return {
    key: JSON.stringify(Object.values(values)),
    ...values,
  };
}

export function mockRect(element: Element, value: DOMRect): void {
  element.getBoundingClientRect = () => value;
}

export function rect(left: number, top: number, width: number, height: number): DOMRect {
  return {
    x: left,
    y: top,
    left,
    top,
    width,
    height,
    right: left + width,
    bottom: top + height,
    toJSON: () => ({}),
  };
}
