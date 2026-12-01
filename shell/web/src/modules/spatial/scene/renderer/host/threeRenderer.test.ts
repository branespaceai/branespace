import { describe, expect, test, vi } from "vitest";

// Install the shared Three.js mocks before importing the renderer.
import {
  drainFrames,
  flushMutationObserver,
  frameCallbacks,
  mockRect,
  rect,
  rendererState,
  screenPoint,
  spatialPaletteValues,
} from "./threeRenderer.test.fixture";
import * as THREE from "three";
import { mountThreeSpatialRenderer } from "./threeRenderer";
import { observeAccelerationLoss } from "./backend";

describe("ThreeSpatialRenderer", () => {
  test("only the mounted WebGPU device loss restores the reader, exactly once", async () => {
    const canvas = document.createElement("canvas");
    let signalLoss!: (reason: GPUDeviceLostInfo) => void;
    const lostDevice = new Promise<GPUDeviceLostInfo>(resolve => { signalLoss = resolve; });
    const lost = vi.fn(), closed = vi.fn();
    const stop = observeAccelerationLoss(canvas, lostDevice, lost);
    const closeBeforeLoss = observeAccelerationLoss(canvas, lostDevice, closed);
    closeBeforeLoss();
    signalLoss({ reason: "destroyed", message: "" });
    await lostDevice;
    canvas.dispatchEvent(new Event("webglcontextlost", { cancelable: true }));
    expect(lost).toHaveBeenCalledTimes(1);
    expect(closed).not.toHaveBeenCalled();
    stop();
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
    // The primary materializes from the topology's core rather than from its
    // reader rectangle; the satellite still rises from its fresh rectangle.
    expect(primary.position.distanceTo(new THREE.Vector3(0, 0, -9.5))).toBeLessThan(2.5);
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
    host.dataset.skin = "dark";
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
          palettes[host.dataset.skin as keyof typeof palettes]?.[name] ?? "",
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

    host.dataset.skin = "light";
    await flushMutationObserver();
    drainFrames(frameCallbacks);
    expect(semanticCard.material.map).not.toBe(darkTexture);
    expect(semanticCard.material.color.getHexString()).toBe("ffffff");

    const lightTexture = semanticCard.material.map;
    renderer?.dispose();
    host.dataset.skin = "windows98";
    await flushMutationObserver();
    expect(semanticCard.material.map).toBe(lightTexture);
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
