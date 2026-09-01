import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

const rendererState = vi.hoisted(() => ({
  gpuCameras: [] as unknown[],
  cssCameras: [] as unknown[],
  gpuScenes: [] as unknown[],
  cssScenes: [] as unknown[],
  cssObjects: [] as unknown[],
  gpuSizes: [] as Array<readonly [number, number]>,
  cssSizes: [] as Array<readonly [number, number]>,
  orbitControls: [] as Array<{
    autoRotate: boolean;
    autoRotateSpeed: number;
  }>,
  disposeCalls: 0,
}));

vi.mock("three", async (importOriginal) => {
  const actual = await importOriginal<typeof import("three")>();
  class WebGLRenderer {
    readonly domElement: HTMLCanvasElement;

    constructor(options: { canvas: HTMLCanvasElement }) {
      this.domElement = options.canvas;
    }

    setPixelRatio(): void {}
    setSize(width: number, height: number): void {
      rendererState.gpuSizes.push([width, height]);
    }
    render(scene: unknown, camera: unknown): void {
      rendererState.gpuScenes.push(scene);
      rendererState.gpuCameras.push(camera);
    }
    dispose(): void {
      rendererState.disposeCalls += 1;
    }
  }
  return { ...actual, WebGLRenderer };
});

vi.mock("three/addons/renderers/CSS3DRenderer.js", async () => {
  const THREE = await vi.importActual<typeof import("three")>("three");
  class CSS3DObject extends THREE.Object3D {
    constructor(readonly element: HTMLElement) {
      super();
      rendererState.cssObjects.push(this);
    }
  }
  class CSS3DRenderer {
    readonly domElement = document.createElement("div");
    constructor() {
      const viewElement = document.createElement("div");
      const cameraElement = document.createElement("div");
      viewElement.style.pointerEvents = "none";
      viewElement.append(cameraElement);
      this.domElement.append(viewElement);
    }
    setSize(width: number, height: number): void {
      rendererState.cssSizes.push([width, height]);
    }
    render(scene: unknown, camera: unknown): void {
      rendererState.cssScenes.push(scene);
      rendererState.cssCameras.push(camera);
    }
  }
  return { CSS3DObject, CSS3DRenderer };
});

vi.mock("three/addons/controls/OrbitControls.js", async () => {
  const THREE = await vi.importActual<typeof import("three")>("three");
  class OrbitControls extends THREE.EventDispatcher {
    enabled = false;
    enableDamping = false;
    dampingFactor = 0;
    enablePan = false;
    screenSpacePanning = false;
    enableRotate = false;
    enableZoom = false;
    autoRotate = false;
    autoRotateSpeed = 0;
    minDistance = 0;
    maxDistance = Number.POSITIVE_INFINITY;
    minPolarAngle = 0;
    maxPolarAngle = Math.PI;
    readonly target = new THREE.Vector3();
    constructor() {
      super();
      rendererState.orbitControls.push(this);
    }
    update(): boolean {
      return false;
    }
    dispose(): void {}
  }
  return { OrbitControls };
});

import * as THREE from "three";
import { mountThreeSpatialRenderer } from "./threeRenderer";

describe("ThreeSpatialRenderer", () => {
  let frameCallbacks: Map<number, FrameRequestCallback>;
  let nextFrame = 0;

  beforeEach(() => {
    rendererState.gpuCameras.length = 0;
    rendererState.cssCameras.length = 0;
    rendererState.gpuScenes.length = 0;
    rendererState.cssScenes.length = 0;
    rendererState.cssObjects.length = 0;
    rendererState.gpuSizes.length = 0;
    rendererState.cssSizes.length = 0;
    rendererState.orbitControls.length = 0;
    rendererState.disposeCalls = 0;
    frameCallbacks = new Map();
    nextFrame = 0;
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal(
      "requestAnimationFrame",
      vi.fn((callback: FrameRequestCallback) => {
        nextFrame += 1;
        frameCallbacks.set(nextFrame, callback);
        return nextFrame;
      }),
    );
    vi.stubGlobal(
      "cancelAnimationFrame",
      vi.fn((frame: number) => frameCallbacks.delete(frame)),
    );
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      value: vi.fn(() => ({
        matches: false,
        addEventListener: vi.fn(),
      })),
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.spyOn(HTMLCanvasElement.prototype, "getBoundingClientRect").mockImplementation(
      () => rect(0, 0, 1000, 600),
    );
  });

  afterEach(() => {
    document.body.replaceChildren();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  test("shares one camera, renders only supplied semantics, and settles", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1000, 600));
    const reader = document.createElement("main");
    mockRect(reader, rect(100, 60, 800, 480));
    const composer = document.createElement("form");
    mockRect(composer, rect(350, 470, 300, 110));
    const message = document.createElement("article");
    mockRect(message, rect(400, 180, 200, 90));
    const card = document.createElement("button");
    mockRect(card, rect(400, 220, 190, 100));
    container.append(reader, composer, message, card);
    document.body.append(container);
    const onSatelliteSelect = vi.fn();
    const renderer = await mountThreeSpatialRenderer(container, {
      onSatelliteSelect,
    });

    renderer?.syncProjection({
      readerRoot: reader,
      composerRoot: composer,
      primary: [
        {
          id: "message",
          role: "assistant",
          title: "Assistant",
          summary: "One durable turn",
          element: message,
          cardElement: card,
        },
      ],
      satellites: [
        {
          id: "neighbor",
          type: "related session",
          title: "Von Neumann",
          summary: "A supplied cross-session semantic neighbor",
          sessionId: "other-session",
        },
        {
          id: "not-related",
          type: "memory",
          title: "No relation",
          summary: "Must not appear",
        },
      ],
      relations: [
        { anchorId: "message", satelliteId: "neighbor", similarity: 0.91 },
      ],
    });
    let frames = drainFrames(frameCallbacks);
    const readerScene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const readerCard = readerScene.getObjectByName(
      "semantic-satellite:neighbor",
    ) as THREE.Mesh;
    expect(readerCard.visible).toBe(false);
    const readerClientX = 500;
    const readerClientY = 300;
    expect(renderer?.pick(readerClientX, readerClientY)).toBeUndefined();
    const readerClick = new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      clientX: readerClientX,
      clientY: readerClientY,
    });
    expect(container.dispatchEvent(readerClick)).toBe(true);
    expect(readerClick.defaultPrevented).toBe(false);
    expect(onSatelliteSelect).not.toHaveBeenCalled();

    renderer?.setMode("helix");
    while (frameCallbacks.size > 0 && frames < 300) {
      const callbacks = [...frameCallbacks.values()];
      frameCallbacks.clear();
      callbacks.forEach((callback) => callback(frames * 16.67));
      frames += 1;
    }

    expect(renderer).toBeDefined();
    expect(frames).toBeLessThan(300);
    expect(frameCallbacks.size).toBe(0);
    expect(
      container.querySelector<HTMLElement>(".spatial-css3d-host")?.style
        .pointerEvents,
    ).toBe("auto");
    expect(
      container.querySelector<HTMLElement>(".spatial-css3d-layer")?.style
        .pointerEvents,
    ).toBe("auto");
    expect(
      container.querySelector<HTMLElement>(".spatial-css3d-layer > div")
        ?.style.pointerEvents,
    ).toBe("auto");
    expect(
      container.querySelector<HTMLElement>(".spatial-css3d-layer > div > div")
        ?.style.pointerEvents,
    ).toBe("auto");
    expect(rendererState.cssCameras.length).toBeGreaterThan(0);
    const sharedCamera = rendererState.gpuCameras.at(-1);
    expect(rendererState.cssCameras.every((camera) => camera === sharedCamera)).toBe(true);
    expect((sharedCamera as THREE.PerspectiveCamera).far).toBe(1_600);
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const semanticCards: THREE.Mesh[] = [];
    const points: THREE.Points[] = [];
    scene.traverse((object) => {
      if (
        object instanceof THREE.Mesh &&
        object.name.startsWith("semantic-satellite:")
      ) {
        semanticCards.push(object);
      }
      if (object instanceof THREE.Points) points.push(object);
    });
    expect(semanticCards.map((card) => card.userData.satelliteId)).toEqual(["neighbor"]);
    expect(semanticCards[0]?.visible).toBe(true);
    expect(
      (semanticCards[0]?.material as THREE.MeshBasicMaterial).depthTest,
    ).toBe(true);
    const primaryDepth = scene.getObjectByName("spatial-primary-depth:message") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    expect(primaryDepth).toBeDefined();
    expect(primaryDepth.material.colorWrite).toBe(false);
    expect(primaryDepth.material.depthWrite).toBe(true);
    expect(primaryDepth.material.depthTest).toBe(true);
    expect(primaryDepth.material.transparent).toBe(false);
    expect(points).toHaveLength(0);
    expect(card.hidden).toBe(false);

    renderer?.setMode("reader");
    expect(frameCallbacks.size).toBe(0);
    expect(
      container.querySelector<HTMLElement>(".spatial-css3d-host")?.style
        .pointerEvents,
    ).toBe("none");
    expect(
      container.querySelector<HTMLElement>(".spatial-css3d-layer")?.style
        .pointerEvents,
    ).toBe("none");
    expect(
      container.querySelector<HTMLElement>(".spatial-css3d-layer > div")
        ?.style.pointerEvents,
    ).toBe("none");
    expect(
      container.querySelector<HTMLElement>(".spatial-css3d-layer > div > div")
        ?.style.pointerEvents,
    ).toBe("none");
    expect(card.hidden).toBe(true);
    expect(
      (scene.getObjectByName("semantic-relation-edges") as THREE.LineSegments)
        .visible,
    ).toBe(false);
    expect(readerCard.visible).toBe(false);
    expect(renderer?.pick(readerClientX, readerClientY)).toBeUndefined();
    renderer?.dispose();
  });

  test("captures fresh primary and satellite reader rectangles immediately before entry", async () => {
    const viewport = rect(0, 0, 1000.75, 600.5);
    vi.mocked(HTMLCanvasElement.prototype.getBoundingClientRect).mockReturnValue(
      viewport,
    );
    const container = document.createElement("div");
    mockRect(container, viewport);
    const reader = document.createElement("main");
    mockRect(reader, viewport);
    const composer = document.createElement("form");
    mockRect(composer, rect(300, 480, 400, 100));
    const message = document.createElement("article");
    let messageRect = rect(72, 92, 220, 88);
    message.getBoundingClientRect = () => messageRect;
    const card = document.createElement("button");
    Object.defineProperties(card, {
      offsetWidth: { configurable: true, value: 190 },
      offsetHeight: { configurable: true, value: 100 },
    });
    const semanticCard = document.createElement("button");
    let semanticRect = rect(28, 286, 176, 94);
    semanticCard.getBoundingClientRect = () => semanticRect;
    reader.append(message, semanticCard);
    container.append(reader, composer, card);
    document.body.append(container);
    const renderer = await mountThreeSpatialRenderer(container);
    expect(rendererState.gpuSizes.at(-1)).toEqual([
      viewport.width,
      viewport.height,
    ]);
    expect(rendererState.cssSizes.at(-1)).toEqual([
      viewport.width,
      viewport.height,
    ]);

    renderer?.syncProjection({
      readerRoot: reader,
      composerRoot: composer,
      primary: [{
        id: "stable-primary",
        role: "assistant",
        title: "Assistant",
        summary: "Stable primary identity",
        element: message,
        cardElement: card,
      }],
      satellites: [{
        id: "stable-satellite",
        type: "Related response",
        title: "Related answer",
        summary: "Stable satellite identity",
        readerElement: semanticCard,
      }],
      relations: [{
        anchorId: "stable-primary",
        satelliteId: "stable-satellite",
        similarity: 0.92,
      }],
    });

    messageRect = rect(318, 146, 248, 104);
    semanticRect = rect(86, 352, 206, 112);
    renderer?.captureReaderTransition();
    renderer?.resize();
    renderer?.setMode("helix");

    const camera = rendererState.gpuCameras.at(-1) as THREE.PerspectiveCamera;
    const gpuScene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const primary = rendererState.cssObjects.find(
      (object) =>
        (object as THREE.Object3D).name === "spatial-primary:stable-primary",
    ) as THREE.Object3D;
    const satellite = gpuScene.getObjectByName(
      "semantic-satellite:stable-satellite",
    ) as THREE.Object3D;
    expect(screenPoint(primary.position, camera, viewport)).toEqual({
      x: messageRect.left + messageRect.width * 0.5,
      y: messageRect.top + messageRect.height * 0.5,
    });
    expect(screenPoint(satellite.position, camera, viewport)).toEqual({
      x: semanticRect.left + semanticRect.width * 0.5,
      y: semanticRect.top + semanticRect.height * 0.5,
    });
    const primarySeedPosition = primary.position.clone();
    const satelliteSeedPosition = satellite.position.clone();
    const firstFrame = [...frameCallbacks.values()][0];
    expect(firstFrame).toBeDefined();
    frameCallbacks.clear();
    firstFrame?.(1_000);
    expect(primary.position.distanceTo(primarySeedPosition)).toBeLessThan(1e-10);
    expect(satellite.position.distanceTo(satelliteSeedPosition)).toBeLessThan(
      1e-10,
    );

    const secondFrame = [...frameCallbacks.values()][0];
    expect(secondFrame).toBeDefined();
    frameCallbacks.clear();
    secondFrame?.(1_016.67);
    expect(primary.position.distanceTo(primarySeedPosition)).toBeGreaterThan(0);
    expect(satellite.position.distanceTo(satelliteSeedPosition)).toBeGreaterThan(
      0,
    );
    renderer?.dispose();
  });

  test("settles reader artifacts synchronously for reduced motion", async () => {
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      value: vi.fn(() => ({
        matches: true,
        addEventListener: vi.fn(),
      })),
    });
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 420, 640));
    const reader = document.createElement("main");
    mockRect(reader, rect(0, 0, 420, 640));
    const sessionAction = document.createElement("button");
    mockRect(sessionAction, rect(0, 80, 420, 80));
    reader.append(sessionAction);
    const composer = document.createElement("form");
    mockRect(composer, rect(160, 460, 100, 160));
    const message = document.createElement("article");
    mockRect(message, rect(160, 180, 100, 100));
    const card = document.createElement("button");
    container.append(card);
    document.body.append(reader, composer, message, container);
    const renderer = await mountThreeSpatialRenderer(container);

    renderer?.syncProjection({
      readerRoot: reader,
      composerRoot: composer,
      primary: [
        {
          id: "message",
          role: "assistant",
          title: "Assistant",
          summary: "One durable turn",
          element: message,
          cardElement: card,
        },
      ],
      satellites: [
        {
          id: "neighbor",
          type: "Related response",
          title: "Visible semantic label",
          summary: "Validated cross-session context",
        },
      ],
      relations: [
        { anchorId: "message", satelliteId: "neighbor", similarity: 0.9 },
      ],
    });

    expect(frameCallbacks.size).toBe(0);
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const semanticCard = scene.getObjectByName(
      "semantic-satellite:neighbor",
    ) as THREE.Mesh<THREE.PlaneGeometry>;
    expect(semanticCard.visible).toBe(false);
    expect(renderer?.pick(210, 120)).toBeUndefined();
    renderer?.dispose();
  });

  test("withholds GPU semantic cards in reader mode while retaining them in full spatial", async () => {
    const viewport = rect(0, 0, 1000, 600);
    const container = document.createElement("div");
    mockRect(container, viewport);
    const reader = document.createElement("main");
    mockRect(reader, viewport);
    const composer = document.createElement("form");
    mockRect(composer, rect(250, 470, 500, 110));
    const message = document.createElement("article");
    mockRect(message, rect(350, 190, 300, 90));
    const card = document.createElement("button");
    container.append(reader, composer, message, card);
    document.body.append(container);
    const renderer = await mountThreeSpatialRenderer(container);

    renderer?.syncProjection({
      readerRoot: reader,
      composerRoot: composer,
      primary: [
        {
          id: "message",
          role: "assistant",
          title: "Assistant",
          summary: "One durable turn",
          element: message,
          cardElement: card,
        },
      ],
      satellites: [
        {
          id: "neighbor",
          type: "Related response",
          title: "Related session",
          summary: "A validated semantic neighbor",
        },
      ],
      relations: [
        { anchorId: "message", satelliteId: "neighbor", similarity: 0.9 },
      ],
    });

    expect(frameCallbacks.size).toBe(0);
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const semanticCard = scene.getObjectByName(
      "semantic-satellite:neighbor",
    ) as THREE.Mesh<THREE.PlaneGeometry>;
    expect(semanticCard.visible).toBe(false);
    renderer?.setMode("helix");
    drainFrames(frameCallbacks);
    expect(semanticCard.visible).toBe(true);
    renderer?.dispose();
  });

  test("rebuilds GPU semantic textures on theme changes and disconnects on disposal", async () => {
    const host = document.createElement("div");
    host.dataset.theme = "dark";
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1000, 600));
    const reader = document.createElement("main");
    mockRect(reader, rect(0, 0, 1000, 600));
    const composer = document.createElement("form");
    mockRect(composer, rect(250, 470, 500, 110));
    const message = document.createElement("article");
    mockRect(message, rect(350, 190, 300, 90));
    const card = document.createElement("button");
    container.append(reader, composer, message, card);
    host.append(container);
    document.body.append(host);
    const palettes = {
      dark: spatialPaletteValues("#06151c", "#edf7ff", "#74dce5"),
      light: spatialPaletteValues("#f9feff", "#183743", "#147c75"),
      windows98: spatialPaletteValues("#c0c0c0", "#000000", "#006060"),
    } as const;
    vi.spyOn(window, "getComputedStyle").mockImplementation(
      () => ({
        getPropertyValue: (name: string) =>
          palettes[host.dataset.theme as keyof typeof palettes]?.[name] ?? "",
      }) as CSSStyleDeclaration,
    );
    const renderer = await mountThreeSpatialRenderer(container);
    renderer?.syncProjection({
      readerRoot: reader,
      composerRoot: composer,
      primary: [{
        id: "message",
        role: "assistant",
        title: "Assistant",
        summary: "One durable turn",
        element: message,
        cardElement: card,
      }],
      satellites: [{
        id: "neighbor",
        type: "Related response",
        title: "Related session",
        summary: "A validated semantic neighbor",
      }],
      relations: [
        { anchorId: "message", satelliteId: "neighbor", similarity: 0.9 },
      ],
    });
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const semanticCard = scene.getObjectByName(
      "semantic-satellite:neighbor",
    ) as THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const darkTexture = semanticCard.material.map;

    host.dataset.theme = "light";
    await flushMutationObserver();
    drainFrames(frameCallbacks);
    expect(semanticCard.material.map).not.toBe(darkTexture);
    expect(semanticCard.material.color.getHexString()).toBe("ffffff");

    const lightTexture = semanticCard.material.map;
    renderer?.dispose();
    host.dataset.theme = "windows98";
    await flushMutationObserver();
    expect(semanticCard.material.map).toBe(lightTexture);
  });

  test("keeps colliding primary/source identities distinct across source interaction", async () => {
    const collidingId = "spatial-source:conversation:a";
    const viewport = rect(0, 0, 1_000, 640);
    const container = document.createElement("div");
    mockRect(container, viewport);
    const reader = document.createElement("main");
    mockRect(reader, viewport);
    const composer = document.createElement("form");
    mockRect(composer, rect(260, 520, 480, 100));
    const firstMessage = document.createElement("article"); const secondMessage = document.createElement("article");
    mockRect(firstMessage, rect(420, 140, 300, 90)); mockRect(secondMessage, rect(420, 260, 300, 90));
    const firstCard = document.createElement("button"); const secondCard = document.createElement("button");
    for (const card of [firstCard, secondCard]) {
      Object.defineProperties(card, {
        offsetWidth: { configurable: true, value: 220 },
        offsetHeight: { configurable: true, value: 100 },
      });
    }
    container.append(reader, composer, firstMessage, secondMessage, firstCard, secondCard);
    document.body.append(container);
    const onPrimaryHover = vi.fn(); const onPrimarySelect = vi.fn();
    const onSatelliteSelect = vi.fn();
    let renderer: Awaited<ReturnType<typeof mountThreeSpatialRenderer>>;
    const onSatelliteHover = vi.fn((satelliteId: string | undefined) => {
      renderer?.setInteraction({ hoveredSatelliteId: satelliteId });
    });
    renderer = await mountThreeSpatialRenderer(container, {
      onPrimaryHover,
      onPrimarySelect,
      onSatelliteHover,
      onSatelliteSelect,
    });

    const projection = {
      readerRoot: reader,
      composerRoot: composer,
      primary: [
        {
          id: collidingId, role: "assistant" as const, title: "A",
          summary: "First source brane", sourceId: "conversation:a",
          sourceTitle: "Conversation A", sourceKind: "conversation" as const,
          element: firstMessage, cardElement: firstCard,
        },
        {
          id: "message-b", role: "assistant" as const, title: "B",
          summary: "Second source brane", sourceId: "conversation:b",
          sourceTitle: "Conversation B", sourceKind: "conversation" as const,
          element: secondMessage, cardElement: secondCard,
        },
      ],
      satellites: [
        {
          id: "neighbor-a", type: "Related response", title: "A related",
          summary: "First source satellite", sourceId: "conversation:a",
          sourceTitle: "Conversation A", sourceKind: "conversation" as const,
        },
        {
          id: "neighbor-b", type: "Related response", title: "B related",
          summary: "Second source satellite", sourceId: "conversation:b",
          sourceTitle: "Conversation B", sourceKind: "conversation" as const,
        },
      ],
      relations: [
        { anchorId: collidingId, satelliteId: "neighbor-a",
          similarity: 0.91, streamOrder: 0, rank: 1 },
        { anchorId: "message-b", satelliteId: "neighbor-b",
          similarity: 0.89, streamOrder: 0, rank: 2 },
      ],
    };
    renderer?.syncProjection(projection);
    renderer?.setMode("sphere");
    drainFrames(frameCallbacks);

    const collidingObjects = rendererState.cssObjects.filter(
      (object) => (object as THREE.Object3D).name === `spatial-primary:${collidingId}`,
    ) as Array<THREE.Object3D & { readonly element: HTMLButtonElement }>;
    expect(collidingObjects).toHaveLength(2);
    const sourceObject = collidingObjects.find(
      ({ element }) => element.classList.contains("spatial-source-card"),
    )!;
    expect(collidingObjects.find(({ element }) => element === firstCard)).toBeDefined();
    const sourceCard = sourceObject.element;
    container.append(sourceCard);
    Object.defineProperties(sourceCard, {
      offsetWidth: { configurable: true, value: 220 },
      offsetHeight: { configurable: true, value: 192 },
    });
    renderer?.syncProjection(projection);
    drainFrames(frameCallbacks);
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const camera = rendererState.gpuCameras.at(-1) as THREE.PerspectiveCamera;
    const projectedSource = sourceObject.position.clone().project(camera);
    const sourceClientX = (projectedSource.x + 1) * 500;
    const sourceClientY = (1 - projectedSource.y) * 300;
    const connector = scene.getObjectByName("spatial-source-connector") as
      THREE.Line<THREE.BufferGeometry, THREE.LineBasicMaterial>;
    expect(connector.material.depthTest).toBe(false);
    expect(connector.geometry.getAttribute("position").count).toBe(2);
    const globe = scene.getObjectByName("spatial-source-globe-wire") as
      THREE.LineSegments;
    expect(globe.visible).toBe(true);
    expect(globe.scale.x).toBeGreaterThanOrEqual(3.2);
    const sourceGuide = scene.getObjectByName(
      "spatial-cluster-guide:conversation:a",
    ) as THREE.LineLoop;
    expect(sourceGuide.visible).toBe(true);
    container.dispatchEvent(new MouseEvent("pointermove", {
      bubbles: true,
      clientX: sourceClientX,
      clientY: sourceClientY,
    }));
    expect(connector.visible).toBe(true);
    container.dispatchEvent(new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      detail: 1,
      clientX: sourceClientX,
      clientY: sourceClientY,
    }));
    drainFrames(frameCallbacks);
    expect(sourceCard.getAttribute("aria-pressed")).toBe("true");
    container.dispatchEvent(new MouseEvent("pointermove", {
      bubbles: true,
      clientX: 20,
      clientY: 20,
    }));
    expect(connector.visible).toBe(false);

    expect(renderer?.clearFocus()).toBe(true);
    expect(sourceCard.querySelectorAll(".spatial-source-card__face")).toHaveLength(2);
    const depth = scene.getObjectByName("spatial-primary-depth-field")!;
    const collidingDepth = depth.children.filter(
      ({ name }) => name === `spatial-primary-depth:${collidingId}`,
    ) as Array<THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>>;
    expect(collidingDepth).toHaveLength(2);
    expect(new Set(collidingDepth.map(({ material }) => material.side)))
      .toEqual(new Set([THREE.FrontSide, THREE.DoubleSide]));

    firstCard.dispatchEvent(new Event("pointerenter"));
    firstCard.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(onPrimaryHover).toHaveBeenCalledWith(collidingId);
    expect(onPrimarySelect).toHaveBeenCalledWith(collidingId);
    firstCard.dispatchEvent(new Event("pointerleave"));
    onPrimaryHover.mockClear();
    onPrimarySelect.mockClear();

    const nativeMatches = sourceCard.matches.bind(sourceCard);
    const pointerFocus = vi.spyOn(sourceCard, "matches").mockImplementation(
      (selector) => selector === ":focus-visible"
        ? false
        : nativeMatches(selector),
    );
    sourceCard.focus();
    sourceCard.dispatchEvent(new Event("pointerenter"));
    sourceCard.dispatchEvent(new Event("pointerleave"));
    expect(connector.visible).toBe(false);
    sourceCard.blur();
    pointerFocus.mockRestore();

    const keyboardFocus = vi.spyOn(sourceCard, "matches").mockImplementation(
      (selector) => selector === ":focus-visible"
        ? true
        : nativeMatches(selector),
    );
    sourceCard.focus();
    sourceCard.dispatchEvent(new Event("pointerenter"));
    sourceCard.dispatchEvent(new Event("pointerleave"));
    drainFrames(frameCallbacks);
    expect(connector.visible).toBe(true);
    expect(Number(secondCard.style.opacity)).toBeLessThan(0.3);
    const neighborA = scene.getObjectByName("semantic-satellite:neighbor-a") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const neighborB = scene.getObjectByName("semantic-satellite:neighbor-b") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    expect(neighborB.material.opacity).toBeLessThan(0.2);
    expect(onPrimaryHover).not.toHaveBeenCalled();
    renderer?.syncProjection(projection);
    drainFrames(frameCallbacks);
    expect(document.activeElement).toBe(sourceCard);
    expect(connector.visible).toBe(true);
    expect(renderer?.clearFocus()).toBe(true);
    renderer?.syncProjection(projection);
    drainFrames(frameCallbacks);
    expect(connector.visible).toBe(false);
    sourceCard.blur();
    keyboardFocus.mockRestore();
    sourceCard.dispatchEvent(new Event("pointerenter"));
    renderer?.syncProjection(projection);
    drainFrames(frameCallbacks);
    const sourceB = rendererState.cssObjects.find((object) =>
      (object as THREE.Object3D).name === "spatial-primary:spatial-source:conversation:b"
    ) as THREE.Object3D & { readonly element: HTMLButtonElement };
    sourceB.element.dispatchEvent(new FocusEvent("blur"));
    expect(connector.visible).toBe(true);
    sourceCard.dispatchEvent(new Event("pointerleave"));
    expect(connector.visible).toBe(false);
    const outward = new THREE.Vector3(0, 0, 1).applyQuaternion(
      sourceObject.quaternion,
    ).normalize();
    const radial = sourceObject.position.clone()
      .sub(new THREE.Vector3(0, 0, -9.5))
      .normalize();
    expect(radial.dot(outward)).toBeGreaterThan(0.99);
    container.dispatchEvent(new MouseEvent("pointerleave", { bubbles: true }));
    const rayPick = vi.spyOn(THREE.Raycaster.prototype, "intersectObjects")
      .mockReturnValueOnce([{ object: neighborA, distance: 1 }] as unknown as
        THREE.Intersection[]).mockReturnValueOnce([]);
    const orbitControls = rendererState.orbitControls.at(-1);
    if (orbitControls === undefined) throw new Error("Missing OrbitControls.");
    orbitControls.autoRotate = true;
    sourceCard.dispatchEvent(new MouseEvent("click", {
      bubbles: true, cancelable: true, detail: 0, clientX: 0, clientY: 0,
    }));
    drainFrames(frameCallbacks);
    expect(rayPick).not.toHaveBeenCalled();
    expect(onSatelliteSelect).not.toHaveBeenCalled();
    expect(sourceCard.classList.contains("spatial-source-card--selected")).toBe(true);
    expect(sourceCard.getAttribute("aria-pressed")).toBe("true");
    expect(connector.visible).toBe(false);
    expect(onPrimarySelect).not.toHaveBeenCalled();
    expect(orbitControls.autoRotate).toBe(false);
    const sourceFocusedScale = neighborA.scale.x;
    let satellitePickEnabled = true;
    rayPick.mockReset().mockImplementation((objects: THREE.Object3D[]) =>
      satellitePickEnabled && objects.includes(neighborA)
        ? [{ object: neighborA, distance: 1 }] as unknown as THREE.Intersection[]
        : []
    );
    container.dispatchEvent(new MouseEvent("pointermove", {
      bubbles: true,
      clientX: 720,
      clientY: 320,
    }));
    drainFrames(frameCallbacks);
    expect(onSatelliteHover).toHaveBeenLastCalledWith("neighbor-a");
    expect(neighborA.scale.x).toBeGreaterThan(sourceFocusedScale);
    expect(container.dataset.spatialPointerTarget).toBe("satellite");

    const hoverCalls = onSatelliteHover.mock.calls.filter(
      ([satelliteId]) => satelliteId === "neighbor-a",
    ).length;
    renderer?.setInteraction({ hoveredSatelliteId: undefined });
    container.dispatchEvent(new MouseEvent("pointermove", {
      bubbles: true,
      clientX: 720,
      clientY: 320,
    }));
    expect(onSatelliteHover.mock.calls.filter(
      ([satelliteId]) => satelliteId === "neighbor-a",
    )).toHaveLength(hoverCalls + 1);

    container.dispatchEvent(new MouseEvent("pointerleave", { bubbles: true }));
    satellitePickEnabled = false;
    container.dispatchEvent(new MouseEvent("pointermove", {
      bubbles: true,
      clientX: 720,
      clientY: 320,
    }));
    const postMoveHoverCalls = onSatelliteHover.mock.calls.filter(
      ([satelliteId]) => satelliteId === "neighbor-a",
    ).length;
    satellitePickEnabled = true;
    renderer?.setTransform(8, 1);
    drainFrames(frameCallbacks);
    expect(onSatelliteHover.mock.calls.filter(
      ([satelliteId]) => satelliteId === "neighbor-a",
    )).toHaveLength(postMoveHoverCalls + 1);

    const onParticlePointerDown = vi.fn();
    container.addEventListener("pointerdown", onParticlePointerDown);
    const particlePointerDown = new MouseEvent("pointerdown", {
      bubbles: true,
      cancelable: true,
      clientX: 720,
      clientY: 320,
    });
    expect(container.dispatchEvent(particlePointerDown)).toBe(false);
    expect(particlePointerDown.defaultPrevented).toBe(true);
    expect(onParticlePointerDown).not.toHaveBeenCalled();

    const particleClick = new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      detail: 1,
      clientX: 720,
      clientY: 320,
    });
    expect(container.dispatchEvent(particleClick)).toBe(false);
    expect(onSatelliteSelect).toHaveBeenCalledWith({
      satelliteId: "neighbor-a",
      anchorId: collidingId,
    });
    expect(sourceCard.getAttribute("aria-pressed")).toBe("false");
    rayPick.mockRestore();
    renderer?.setMode("helix");
    drainFrames(frameCallbacks);
    expect(sourceCard.getAttribute("aria-pressed")).toBe("false");
    expect(connector.visible).toBe(false);

    renderer?.dispose();
    expect(scene.getObjectByName("spatial-source-connector")).toBeUndefined();
    expect(collidingObjects.every(({ parent }) => parent === null)).toBe(true);
    expect(sourceCard.isConnected).toBe(false);
    expect(firstCard.parentNode).toBe(container);
  });

  test("fills a conversation source with descriptive text and six admitted media previews", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1_000, 640));
    const reader = document.createElement("main");
    const composer = document.createElement("form");
    mockRect(reader, rect(0, 0, 1_000, 640));
    mockRect(composer, rect(260, 520, 480, 100));
    container.append(reader, composer);
    document.body.append(container);
    const renderer = await mountThreeSpatialRenderer(container);
    const summaries = [
      "Thanks.",
      "Create and print a concise illustrated brief about John von Neumann's mathematical and computing work.",
      "The finished one-page document explains stored-program computers, game theory, and scientific computing.",
      "The generated PDF was verified before it was sent to the network printer.",
    ];
    const mediaIdentities = [
      ["image-1", "image-2"],
      ["image-1", "image-3"],
      ["image-4", "image-5"],
      ["image-6", "image-7"],
    ] as const;
    const primary = summaries.map((summary, index) => {
      const message = document.createElement("article");
      const card = document.createElement("button");
      mockRect(message, rect(420, 80 + index * 105, 280, 90));
      mockRect(card, rect(420, 80 + index * 105, 220, 100));
      container.append(message, card);
      return {
        id: `message-${index + 1}`,
        role: index % 2 === 0 ? "user" as const : "assistant" as const,
        title: index % 2 === 0 ? "User" : "Assistant",
        summary,
        sourceId: "conversation:von-neumann",
        sourceTitle: "John von Neumann printable brief",
        sourceKind: "conversation" as const,
        media: mediaIdentities[index]!.map((identity, mediaIndex) => ({
          identity,
          displayName: `${identity.replace("image", "figure")}.png`,
          url: index === 1 && mediaIndex === 0
            ? "blob:figure-1-duplicate"
            : `blob:${identity.replace("image", "figure")}`,
        })),
        files: [
          ...mediaIdentities[index]!.map((identity) => ({
            identity,
            displayName: `${identity.replace("image", "figure")}.png`,
            mediaType: "image/png",
          })),
          ...(index === 0
            ? [{
                identity: "file-guide",
                displayName: "print-guide.pdf",
                mediaType: "application/pdf",
              }]
            : []),
        ],
        element: message,
        cardElement: card,
      };
    });
    const sync = (items: typeof primary): void => renderer?.syncProjection({
      readerRoot: reader,
      composerRoot: composer,
      primary: items,
    });

    sync(primary);
    renderer?.setMode("sphere");
    drainFrames(frameCallbacks);

    const sourceObject = rendererState.cssObjects.find(
      (object) =>
        (object as THREE.Object3D).name ===
          "spatial-primary:spatial-source:conversation:von-neumann",
    ) as THREE.Object3D & { readonly element: HTMLButtonElement };
    const sourceCard = sourceObject.element;
    const front = sourceCard.querySelector<HTMLElement>(
      ".spatial-source-card__face--front",
    )!;
    expect(front.querySelector(".spatial-source-card__kind")?.textContent)
      .toBe("Conversation");
    expect(front.querySelector(".spatial-source-card__title")?.textContent)
      .toBe("John von Neumann printable brief");
    expect(front.querySelector(".spatial-source-card__summary")?.textContent)
      .toContain("stored-program computers, game theory");
    expect(front.textContent).not.toContain("4 branes");
    const images = [...front.querySelectorAll<HTMLImageElement>(
      ".spatial-source-card__thumbnail",
    )];
    expect(images).toHaveLength(6);
    expect(images.map((image) => image.src)).toEqual([
      "blob:figure-1",
      "blob:figure-2",
      "blob:figure-3",
      "blob:figure-4",
      "blob:figure-5",
      "blob:figure-6",
    ]);
    expect(images.every((image) =>
      image.alt === "" && image.getAttribute("aria-hidden") === "true"
    )).toBe(true);
    expect(sourceCard.getAttribute("aria-label")).toContain(
      "4 branes and 6 file previews",
    );

    sync(primary.map((item) => ({ ...item, media: [] })));
    drainFrames(frameCallbacks);
    expect(
      sourceCard.querySelector(".spatial-source-card__thumbnail"),
    ).toBeNull();
    const files = [...front.querySelectorAll<HTMLElement>(
      ".spatial-source-card__file",
    )];
    expect(files).toHaveLength(6);
    expect(files.map((file) => file.textContent)).toContain("PDF");
    expect(files.every((file) =>
      file.getAttribute("aria-hidden") === "true"
    )).toBe(true);
    expect(sourceCard.getAttribute("aria-label")).toContain(
      "6 file previews",
    );

    renderer?.dispose();
  });

  test("counts and frames only the satellites admitted by the bounded GPU field", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1_000, 640));
    const reader = document.createElement("main");
    mockRect(reader, rect(0, 0, 1_000, 640));
    const composer = document.createElement("form");
    mockRect(composer, rect(260, 520, 480, 100));
    const message = document.createElement("article");
    const card = document.createElement("button");
    mockRect(message, rect(420, 220, 280, 90));
    mockRect(card, rect(420, 220, 220, 100));
    container.append(reader, composer, message, card);
    document.body.append(container);
    const renderer = await mountThreeSpatialRenderer(container);
    const satellites = Array.from({ length: 70 }, (_, index) => ({
      id: `neighbor-${String(index).padStart(2, "0")}`,
      type: "Related response",
      title: `Neighbor ${index}`,
      summary: "A bounded related brane",
      sourceId: "module:example.records",
      sourceTitle: "Example records",
      sourceKind: "module" as const,
    }));

    renderer?.syncProjection({
      readerRoot: reader,
      composerRoot: composer,
      primary: [{
        id: "bounded-focus",
        role: "assistant",
        title: "Current message",
        summary: "The current-conversation lane remains independent.",
        sourceId: "conversation:current",
        sourceTitle: "Current conversation",
        sourceKind: "conversation",
        element: message,
        cardElement: card,
      }],
      satellites,
      relations: satellites.map((satellite, index) => ({
        anchorId: "bounded-focus",
        satelliteId: satellite.id,
        similarity: 1 - index / 100,
        streamOrder: 0,
        rank: index + 1,
      })),
    });
    renderer?.setMode("sphere");
    drainFrames(frameCallbacks);

    const sourceObject = rendererState.cssObjects.find(
      (object) =>
        (object as THREE.Object3D).name ===
          "spatial-primary:spatial-source:module:example.records",
    ) as (THREE.Object3D & { readonly element: HTMLButtonElement });
    expect(sourceObject.element.textContent).not.toContain("64 branes");
    expect(sourceObject.element.getAttribute("aria-label")).toContain(
      "64 branes",
    );
    expect(
      rendererState.cssObjects.some(
        (object) =>
          (object as THREE.Object3D).name ===
            "spatial-primary:bounded-focus",
      ),
    ).toBe(true);
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    expect(
      scene.children
        .flatMap((child) => child.children)
        .filter((child) => child.name.startsWith("semantic-satellite:")),
    ).toHaveLength(64);

    renderer?.dispose();
  });

  test("returns focus and does not resurrect a removed source when its identity returns", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1_000, 640));
    const reader = document.createElement("main");
    const composer = document.createElement("form");
    mockRect(reader, rect(0, 0, 1_000, 640));
    mockRect(composer, rect(260, 520, 480, 100));
    const messageA = document.createElement("article");
    const messageB = document.createElement("article");
    const cardA = document.createElement("button");
    const cardB = document.createElement("button");
    mockRect(messageA, rect(420, 140, 300, 90));
    mockRect(messageB, rect(420, 260, 300, 90));
    mockRect(cardA, rect(420, 140, 220, 100));
    mockRect(cardB, rect(420, 260, 220, 100));
    const focusFallback = document.createElement("h3");
    focusFallback.tabIndex = -1;
    const onFocusedCardRemoved = vi.fn(() => focusFallback.focus());
    container.append(
      reader,
      composer,
      messageA,
      messageB,
      cardA,
      cardB,
      focusFallback,
    );
    document.body.append(container);
    const renderer = await mountThreeSpatialRenderer(container, {
      onFocusedCardRemoved,
    });
    const primary = [
      {
        id: "message-a",
        role: "assistant" as const,
        title: "A",
        summary: "Source A",
        sourceId: "conversation:a",
        sourceTitle: "Conversation A",
        sourceKind: "conversation" as const,
        element: messageA,
        cardElement: cardA,
      },
      {
        id: "message-b",
        role: "assistant" as const,
        title: "B",
        summary: "Source B",
        sourceId: "conversation:b",
        sourceTitle: "Conversation B",
        sourceKind: "conversation" as const,
        element: messageB,
        cardElement: cardB,
      },
    ];
    const sync = (items: typeof primary): void => renderer?.syncProjection({
      readerRoot: reader,
      composerRoot: composer,
      primary: items,
    });

    sync(primary);
    renderer?.setMode("sphere");
    drainFrames(frameCallbacks);
    const firstSourceA = rendererState.cssObjects.find(
      (object) =>
        (object as THREE.Object3D).name ===
          "spatial-primary:spatial-source:conversation:a",
    ) as (THREE.Object3D & { readonly element: HTMLButtonElement });
    container.append(firstSourceA.element);
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const connector = scene.getObjectByName(
      "spatial-source-connector",
    ) as THREE.Line;
    const nativeMatches = firstSourceA.element.matches.bind(firstSourceA.element);
    const keyboardFocus = vi.spyOn(firstSourceA.element, "matches")
      .mockImplementation(
        (selector) => selector === ":focus-visible"
          ? true
          : nativeMatches(selector),
      );
    firstSourceA.element.focus();
    drainFrames(frameCallbacks);
    expect(document.activeElement).toBe(firstSourceA.element);
    expect(connector.visible).toBe(true);

    sync(primary.slice(1));
    drainFrames(frameCallbacks);
    expect(onFocusedCardRemoved).toHaveBeenCalledOnce();
    expect(document.activeElement).toBe(focusFallback);
    expect(firstSourceA.element.isConnected).toBe(false);
    expect(connector.visible).toBe(false);
    sync(primary);
    drainFrames(frameCallbacks);
    const restoredSourceA = [...rendererState.cssObjects].reverse().find(
      (object) =>
        (object as THREE.Object3D).name ===
          "spatial-primary:spatial-source:conversation:a",
    ) as (THREE.Object3D & { readonly element: HTMLButtonElement });
    expect(restoredSourceA.element.getAttribute("aria-pressed")).toBe("false");
    expect(connector.visible).toBe(false);
    keyboardFocus.mockRestore();

    renderer?.dispose();
  });

  test("restores home camera framing when keyboard focus leaves an unselected source", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1_000, 640));
    const reader = document.createElement("main");
    const composer = document.createElement("form");
    mockRect(reader, rect(0, 0, 1_000, 640));
    mockRect(composer, rect(260, 520, 480, 100));
    const message = document.createElement("article");
    const card = document.createElement("button");
    mockRect(message, rect(420, 220, 280, 90));
    mockRect(card, rect(420, 220, 220, 100));
    container.append(reader, composer, message, card);
    document.body.append(container);
    const renderer = await mountThreeSpatialRenderer(container);

    renderer?.syncProjection({
      readerRoot: reader,
      composerRoot: composer,
      primary: [{
        id: "message-a",
        role: "assistant",
        title: "A",
        summary: "Source A",
        sourceId: "conversation:a",
        sourceTitle: "Conversation A",
        sourceKind: "conversation",
        element: message,
        cardElement: card,
      }],
    });
    renderer?.setMode("sphere");
    drainFrames(frameCallbacks);
    const camera = rendererState.gpuCameras.at(-1) as THREE.PerspectiveCamera;
    const homePosition = camera.position.clone();
    const source = rendererState.cssObjects.find(
      (object) =>
        (object as THREE.Object3D).name ===
          "spatial-primary:spatial-source:conversation:a",
    ) as (THREE.Object3D & { readonly element: HTMLButtonElement });

    const nativeMatches = source.element.matches.bind(source.element);
    const keyboardFocus = vi.spyOn(source.element, "matches").mockImplementation(
      (selector) => selector === ":focus-visible"
        ? true
        : nativeMatches(selector),
    );
    source.element.dispatchEvent(new FocusEvent("focus"));
    drainFrames(frameCallbacks);
    expect(camera.position.distanceTo(homePosition)).toBeGreaterThan(0.1);

    source.element.dispatchEvent(new FocusEvent("blur"));
    drainFrames(frameCallbacks);
    expect(source.element.getAttribute("aria-pressed")).toBe("false");
    expect(camera.position.distanceTo(homePosition)).toBeLessThan(0.001);
    keyboardFocus.mockRestore();

    renderer?.dispose();
  });

  test("returns from a selected source cluster by clicking, but not dragging, the source shell", async () => {
    const viewport = rect(0, 0, 1_000, 640);
    const container = document.createElement("div");
    mockRect(container, viewport);
    const reader = document.createElement("main");
    const composer = document.createElement("form");
    mockRect(reader, viewport);
    mockRect(composer, rect(260, 520, 480, 100));
    const message = document.createElement("article");
    const card = document.createElement("button");
    mockRect(message, rect(420, 220, 280, 90));
    mockRect(card, rect(420, 220, 220, 100));
    container.append(reader, composer, message, card);
    document.body.append(container);
    const onPrimarySelect = vi.fn();
    const onSatelliteSelect = vi.fn();
    const renderer = await mountThreeSpatialRenderer(container, {
      onPrimarySelect,
      onSatelliteSelect,
    });
    const projection = {
      readerRoot: reader,
      composerRoot: composer,
      primary: [{
        id: "message-a",
        role: "assistant" as const,
        title: "A",
        summary: "Source A",
        sourceId: "conversation:a",
        sourceTitle: "Conversation A",
        sourceKind: "conversation" as const,
        element: message,
        cardElement: card,
      }],
    };

    renderer?.syncProjection(projection);
    renderer?.setMode("sphere");
    drainFrames(frameCallbacks);
    const camera = rendererState.gpuCameras.at(-1) as THREE.PerspectiveCamera;
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const source = rendererState.cssObjects.find(
      (object) =>
        (object as THREE.Object3D).name ===
          "spatial-primary:spatial-source:conversation:a",
    ) as (THREE.Object3D & { readonly element: HTMLButtonElement });
    container.append(source.element);
    Object.defineProperties(source.element, {
      offsetWidth: { configurable: true, value: 220 },
      offsetHeight: { configurable: true, value: 192 },
    });
    renderer?.syncProjection(projection);
    drainFrames(frameCallbacks);
    const homePosition = camera.position.clone();

    source.element.dispatchEvent(new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      detail: 1,
    }));
    drainFrames(frameCallbacks);
    expect(source.element.getAttribute("aria-pressed")).toBe("true");
    expect(camera.position.distanceTo(homePosition)).toBeGreaterThan(0.1);

    const globe = scene.getObjectByName("spatial-source-globe-surface") as
      THREE.Mesh;
    const shellPoint = (): { readonly x: number; readonly y: number } => {
      const center = globe.position.clone();
      const radius = globe.scale.x;
      const towardCamera = camera.position.clone().sub(center).normalize();
      const right = new THREE.Vector3(1, 0, 0).applyQuaternion(
        camera.quaternion,
      ).normalize();
      const lateral = radius * 0.55;
      return screenPoint(
        center.addScaledVector(right, lateral).addScaledVector(
          towardCamera,
          Math.sqrt(radius * radius - lateral * lateral),
        ),
        camera,
        viewport,
      );
    };
    let point = shellPoint();
    let emptyDepth = vi.spyOn(THREE.Raycaster.prototype, "intersectObjects")
      .mockReturnValue([]);
    container.dispatchEvent(new MouseEvent("pointerdown", {
      bubbles: true,
      cancelable: true,
      clientX: point.x,
      clientY: point.y,
    }));
    const homeClickAccepted = container.dispatchEvent(new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      detail: 1,
      clientX: point.x,
      clientY: point.y,
    }));
    emptyDepth.mockRestore();
    drainFrames(frameCallbacks);
    expect(homeClickAccepted).toBe(false);
    expect(source.element.getAttribute("aria-pressed")).toBe("false");
    expect(camera.position.distanceTo(homePosition)).toBeLessThan(0.001);
    expect(onPrimarySelect).not.toHaveBeenCalled();
    expect(onSatelliteSelect).not.toHaveBeenCalled();

    source.element.dispatchEvent(new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      detail: 1,
    }));
    drainFrames(frameCallbacks);
    expect(source.element.getAttribute("aria-pressed")).toBe("true");
    point = shellPoint();
    emptyDepth = vi.spyOn(THREE.Raycaster.prototype, "intersectObjects")
      .mockReturnValue([]);
    container.dispatchEvent(new MouseEvent("pointerdown", {
      bubbles: true,
      cancelable: true,
      clientX: point.x,
      clientY: point.y,
    }));
    container.dispatchEvent(new MouseEvent("pointermove", {
      bubbles: true,
      buttons: 1,
      clientX: point.x + 12,
      clientY: point.y,
    }));
    const dragClickAccepted = container.dispatchEvent(new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      detail: 1,
      clientX: point.x,
      clientY: point.y,
    }));
    emptyDepth.mockRestore();
    drainFrames(frameCallbacks);
    expect(dragClickAccepted).toBe(true);
    expect(source.element.getAttribute("aria-pressed")).toBe("true");
    expect(camera.position.distanceTo(homePosition)).toBeGreaterThan(0.1);
    expect(renderer?.clearFocus()).toBe(true);

    renderer?.dispose();
  });

  test("retains a clicked source across refresh without requiring DOM focus", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1_000, 640));
    const reader = document.createElement("main");
    const composer = document.createElement("form");
    mockRect(reader, rect(0, 0, 1_000, 640));
    mockRect(composer, rect(260, 520, 480, 100));
    const message = document.createElement("article");
    const card = document.createElement("button");
    const earlierMessage = document.createElement("article");
    const earlierCard = document.createElement("button");
    mockRect(message, rect(420, 220, 280, 90));
    mockRect(card, rect(420, 220, 220, 100));
    mockRect(earlierMessage, rect(420, 100, 280, 90));
    mockRect(earlierCard, rect(420, 100, 220, 100));
    container.append(
      reader,
      composer,
      earlierMessage,
      earlierCard,
      message,
      card,
    );
    document.body.append(container);
    const renderer = await mountThreeSpatialRenderer(container);
    const projection = {
      readerRoot: reader,
      composerRoot: composer,
      primary: [{
        id: "message-a",
        role: "assistant" as const,
        title: "A",
        summary: "Source A",
        sourceId: "conversation:a",
        sourceTitle: "Conversation A",
        sourceKind: "conversation" as const,
        element: message,
        cardElement: card,
      }],
    };

    renderer?.syncProjection(projection);
    renderer?.setMode("sphere");
    drainFrames(frameCallbacks);
    const source = rendererState.cssObjects.find(
      (object) =>
        (object as THREE.Object3D).name ===
          "spatial-primary:spatial-source:conversation:a",
    ) as (THREE.Object3D & { readonly element: HTMLButtonElement });
    container.append(source.element);
    const scene = rendererState.gpuScenes.at(-1) as THREE.Scene;
    const connector = scene.getObjectByName(
      "spatial-source-connector",
    ) as THREE.Line;

    const onContainerPointerDown = vi.fn();
    container.addEventListener("pointerdown", onContainerPointerDown);
    source.element.dispatchEvent(new Event("pointerdown", {
      bubbles: true,
      cancelable: true,
    }));
    expect(onContainerPointerDown).not.toHaveBeenCalled();

    source.element.dispatchEvent(new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      detail: 1,
    }));
    drainFrames(frameCallbacks);
    expect(document.activeElement).not.toBe(source.element);
    expect(source.element.getAttribute("aria-pressed")).toBe("true");
    expect(connector.visible).toBe(false);

    renderer?.syncProjection(projection);
    drainFrames(frameCallbacks);
    expect(source.element.getAttribute("aria-pressed")).toBe("true");
    expect(connector.visible).toBe(false);

    renderer?.syncProjection({
      ...projection,
      primary: [{
        id: "message-0",
        role: "assistant" as const,
        title: "Earlier",
        summary: "An earlier opaque source changes the topology targets.",
        sourceId: "conversation:0",
        sourceTitle: "Conversation 0",
        sourceKind: "conversation" as const,
        element: earlierMessage,
        cardElement: earlierCard,
      }, ...projection.primary],
    });
    expect(source.element.getAttribute("aria-pressed")).toBe("true");
    expect(connector.visible).toBe(false);
    drainFrames(frameCallbacks);

    renderer?.syncProjection({ ...projection, primary: [] });
    drainFrames(frameCallbacks);
    expect(connector.visible).toBe(false);
    renderer?.syncProjection(projection);
    drainFrames(frameCallbacks);
    const restored = [...rendererState.cssObjects].reverse().find(
      (object) =>
        (object as THREE.Object3D).name ===
          "spatial-primary:spatial-source:conversation:a",
    ) as (THREE.Object3D & { readonly element: HTMLButtonElement });
    expect(restored.element.getAttribute("aria-pressed")).toBe("false");

    renderer?.dispose();
  });

  test("treats WebGL context loss as terminal acceleration loss", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1000, 600));
    document.body.append(container);
    const onAccelerationLost = vi.fn();
    const renderer = await mountThreeSpatialRenderer(container, {
      onAccelerationLost,
    });
    const canvas = container.querySelector<HTMLCanvasElement>(
      ".spatial-three-canvas",
    );
    if (canvas === null) throw new Error("WebGL canvas was not mounted.");

    const loss = new Event("webglcontextlost", { cancelable: true });
    expect(canvas.dispatchEvent(loss)).toBe(false);
    expect(loss.defaultPrevented).toBe(true);
    expect(onAccelerationLost).toHaveBeenCalledOnce();
    expect(rendererState.disposeCalls).toBe(1);
    expect(canvas.isConnected).toBe(false);
    expect(container.querySelector(".spatial-css3d-host")).toBeNull();

    canvas.dispatchEvent(new Event("webglcontextlost", { cancelable: true }));
    canvas.dispatchEvent(new Event("webglcontextrestored"));
    renderer?.dispose();
    expect(onAccelerationLost).toHaveBeenCalledOnce();
    expect(rendererState.disposeCalls).toBe(1);
  });

  test("removes the WebGL context-loss listener on ordinary disposal", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1000, 600));
    document.body.append(container);
    const onAccelerationLost = vi.fn();
    const renderer = await mountThreeSpatialRenderer(container, {
      onAccelerationLost,
    });
    const canvas = container.querySelector<HTMLCanvasElement>(
      ".spatial-three-canvas",
    );
    if (canvas === null) throw new Error("WebGL canvas was not mounted.");

    renderer?.dispose();
    canvas.dispatchEvent(new Event("webglcontextlost", { cancelable: true }));

    expect(onAccelerationLost).not.toHaveBeenCalled();
    expect(rendererState.disposeCalls).toBe(1);
  });
});

const SPATIAL_PALETTE_PROPERTIES = [
  "--spatial-card-surface",
  "--spatial-card-text",
  "--spatial-card-muted",
  "--spatial-card-user",
  "--spatial-card-assistant",
  "--spatial-card-neutral",
  "--spatial-card-emphasis",
  "--spatial-card-edge-muted",
] as const;

function spatialPaletteValues(
  surface: string,
  text: string,
  assistant: string,
): Readonly<Record<string, string>> {
  return Object.fromEntries(
    SPATIAL_PALETTE_PROPERTIES.map((name) => [name, ({
      "--spatial-card-surface": surface,
      "--spatial-card-text": text,
      "--spatial-card-muted": "#607b86",
      "--spatial-card-user": "#315cbd",
      "--spatial-card-assistant": assistant,
      "--spatial-card-neutral": "#526b78",
      "--spatial-card-emphasis": "#0e7788",
      "--spatial-card-edge-muted": "#496f7f",
    })[name]]),
  );
}

async function flushMutationObserver(): Promise<void> {
  await Promise.resolve();
  await Promise.resolve();
}

function drainFrames(callbacks: Map<number, FrameRequestCallback>): number {
  let frames = 0;
  while (callbacks.size > 0 && frames < 300) {
    const current = [...callbacks.values()];
    callbacks.clear();
    current.forEach((callback) => callback(frames * 16.67));
    frames += 1;
  }
  return frames;
}

function screenPoint(
  world: THREE.Vector3,
  camera: THREE.PerspectiveCamera,
  viewport: DOMRect,
): { readonly x: number; readonly y: number } {
  camera.updateMatrixWorld();
  const projected = world.clone().project(camera);
  return {
    x: Number(
      (viewport.left + (projected.x + 1) * viewport.width * 0.5).toFixed(6),
    ),
    y: Number(
      (viewport.top + (1 - projected.y) * viewport.height * 0.5).toFixed(6),
    ),
  };
}

function fakeCanvasContext(): Partial<CanvasRenderingContext2D> {
  return {
    beginPath: vi.fn(),
    clearRect: vi.fn(),
    closePath: vi.fn(),
    fill: vi.fn(),
    fillText: vi.fn(),
    lineTo: vi.fn(),
    measureText: vi.fn((value: string) => ({ width: value.length * 12 }) as TextMetrics),
    moveTo: vi.fn(),
    quadraticCurveTo: vi.fn(),
    stroke: vi.fn(),
  };
}

function mockRect(element: Element, value: DOMRect): void {
  element.getBoundingClientRect = () => value;
}

function rect(left: number, top: number, width: number, height: number): DOMRect {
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
