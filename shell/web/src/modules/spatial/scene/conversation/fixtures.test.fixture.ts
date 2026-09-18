import * as THREE from "three";
import { expect } from "vitest";
import { DomAnchorProvider } from "../geometry/domAnchorProvider";
import { SpatialConversation } from "./spatialConversation";
import type { SpatialConversationCallbacks } from "./contracts";

interface MountedConversation {
  readonly camera: THREE.PerspectiveCamera;
  readonly controlsElement: HTMLDivElement;
  readonly conversation: SpatialConversation;
  readonly items: readonly {
    readonly id: string;
    readonly role: "user" | "assistant";
    readonly element: HTMLElement;
    readonly cardElement: HTMLButtonElement;
  }[];
}

export function mountConversation(
  count: number,
  width: number,
  height: number,
  callbacks: Omit<SpatialConversationCallbacks, "onInvalidate"> = {},
): MountedConversation {
  const camera = new THREE.PerspectiveCamera(48, width / height, 0.1, 1_600);
  camera.position.set(0, 0, 4);
  camera.lookAt(0, 0, -9);
  camera.updateProjectionMatrix();
  camera.updateMatrixWorld();
  const controlsElement = document.createElement("div");
  const host = document.createElement("div");
  const canvas = document.createElement("canvas");
  const reader = document.createElement("main");
  document.body.append(controlsElement, host, canvas, reader);
  for (const element of [controlsElement, host, canvas, reader]) {
    mockRect(element, rect(0, 0, width, height));
  }
  Object.defineProperties(controlsElement, {
    clientWidth: { configurable: true, value: width },
    clientHeight: { configurable: true, value: height },
    setPointerCapture: { configurable: true, value: () => undefined },
    releasePointerCapture: { configurable: true, value: () => undefined },
  });
  const coordinates = new DomAnchorProvider(camera, canvas);
  const conversation = new SpatialConversation(
    host,
    camera,
    controlsElement,
    coordinates,
    { onInvalidate() {}, ...callbacks },
  );
  const items = Array.from({ length: count }, (_, index) => {
    const id = `message-${index}`;
    const element = document.createElement("article");
    const cardElement = document.createElement("button");
    reader.append(element, cardElement);
    mockRect(
      element,
      rect(width * 0.52, 48 + index * 104, Math.min(280, width * 0.36), 88),
    );
    mockRect(
      cardElement,
      rect(width * 0.4, height * 0.4, Math.min(270, width * 0.31), 112),
    );
    Object.defineProperties(cardElement, {
      offsetWidth: { configurable: true, value: Math.min(270, width * 0.31) },
      offsetHeight: { configurable: true, value: 112 },
    });
    return {
      id,
      role: index % 2 === 0 ? "user" as const : "assistant" as const,
      element,
      cardElement,
    };
  });
  conversation.sync(items, coordinates.createSeeds(items, reader));
  conversation.resize(width, height);
  conversation.setMode("helix");
  conversation.update(1 / 60, true);
  return { camera, controlsElement, conversation, items };
}

export function dragPointer(
  element: HTMLElement,
  button: number,
  from: readonly [number, number],
  to: readonly [number, number],
): void {
  element.dispatchEvent(pointerEvent("pointerdown", button, from));
  document.dispatchEvent(pointerEvent("pointermove", button, to));
  document.dispatchEvent(pointerEvent("pointerup", button, to));
}

export function pointerEvent(
  type: string,
  button: number,
  point: readonly [number, number],
): PointerEvent {
  const event = new MouseEvent(type, {
    bubbles: true,
    cancelable: true,
    button,
    buttons: type === "pointerup" ? 0 : (1 << button),
    clientX: point[0],
    clientY: point[1],
  });
  Object.defineProperties(event, {
    pointerId: { value: 1 },
    pointerType: { value: "mouse" },
    pageX: { value: point[0] },
    pageY: { value: point[1] },
  });
  return event as PointerEvent;
}

export function drainConversation(conversation: SpatialConversation): number {
  let frames = 0;
  while (conversation.update(1 / 60) && frames < 240) frames += 1;
  return frames;
}

export function expectCentersInsideView(
  objects: readonly THREE.Object3D[],
  camera: THREE.PerspectiveCamera,
): void {
  camera.updateMatrixWorld();
  for (const object of objects) {
    const projected = object.position.clone().project(camera);
    expect(Math.abs(projected.x)).toBeLessThan(0.94);
    expect(Math.abs(projected.y)).toBeLessThan(0.94);
    expect(projected.z).toBeGreaterThan(-1);
    expect(projected.z).toBeLessThan(1);
  }
}

export function expectPointsInsideView(
  points: readonly THREE.Vector3[],
  camera: THREE.PerspectiveCamera,
): void {
  camera.updateMatrixWorld();
  for (const point of points) {
    const projected = point.clone().project(camera);
    expect(Math.abs(projected.x)).toBeLessThan(1);
    expect(Math.abs(projected.y)).toBeLessThan(1);
    expect(projected.z).toBeGreaterThan(-1);
    expect(projected.z).toBeLessThan(1);
  }
}

export function maximumTopologyObjects() {
  return [
    ...Array.from({ length: 64 }, (_, index) => ({
      key: `primary:${index}`,
      id: `message-${index}`,
      kind: "primary" as const,
      sourceId: "conversation:current",
      sourceTitle: "Current conversation",
      sourceKind: "conversation" as const,
      streamOrder: 0,
      rank: index + 1,
    })),
    ...Array.from({ length: 64 }, (_, index) => ({
      key: `satellite:${index}`,
      id: `related-${index}`,
      kind: "satellite" as const,
      sourceId: `conversation:related-${index}`,
      sourceTitle: `Related conversation ${index}`,
      sourceKind: "conversation" as const,
      streamOrder: 1,
      rank: index + 1,
    })),
  ];
}

export function rectanglesOverlap(left: DOMRect, right: DOMRect): boolean {
  return Math.min(left.right, right.right) - Math.max(left.left, right.left) > 0.1 &&
    Math.min(left.bottom, right.bottom) - Math.max(left.top, right.top) > 0.1;
}

export function projectedCardBounds(
  object: THREE.Object3D,
  width: number,
  height: number,
  camera: THREE.PerspectiveCamera,
  viewport: DOMRect,
): DOMRect {
  object.updateMatrixWorld(true);
  camera.updateMatrixWorld();
  const points = [
    [-width * 0.5, -height * 0.5],
    [width * 0.5, -height * 0.5],
    [-width * 0.5, height * 0.5],
    [width * 0.5, height * 0.5],
  ].map(([x, y]) =>
    new THREE.Vector3(x, y, 0).applyMatrix4(object.matrixWorld).project(camera)
  );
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
