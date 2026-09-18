import { afterEach, describe, expect, test, vi } from "vitest";
import type { SpatialRendererCallbacks, SpatialRendererProjection } from "../scene/renderer/contracts";

const rendererTransitionState = vi.hoisted(() => ({
  calls: [] as Array<{
    readonly operation: "capture" | "resize" | "set-mode";
    readonly full: boolean;
    readonly mode?: string;
  }>,
  callbacks: [] as SpatialRendererCallbacks[],
  projections: [] as SpatialRendererProjection[],
}));

vi.mock("three", async (importOriginal) => {
  const actual = await importOriginal<typeof import("three")>();
  class WebGLRenderer {
    readonly domElement: HTMLCanvasElement;

    constructor(options: { canvas: HTMLCanvasElement }) {
      this.domElement = options.canvas;
    }

    setPixelRatio(): void {}
    setSize(): void {}
    render(): void {}
    dispose(): void {}
  }
  return { ...actual, WebGLRenderer };
});

vi.mock("three/addons/renderers/CSS3DRenderer.js", async () => {
  const THREE = await vi.importActual<typeof import("three")>("three");
  class CSS3DObject extends THREE.Object3D {
    constructor(readonly element: HTMLElement) {
      super();
    }
  }
  class CSS3DRenderer {
    readonly domElement = document.createElement("div");
    setSize(): void {}
    render(scene: import("three").Object3D): void {
      scene.traverse((object) => {
        const element = (object as CSS3DObject).element;
        if (
          element instanceof HTMLElement &&
          element.parentElement !== this.domElement
        ) {
          this.domElement.append(element);
        }
      });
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
    minDistance = 0;
    maxDistance = Number.POSITIVE_INFINITY;
    minPolarAngle = 0;
    maxPolarAngle = Math.PI;
    readonly target = new THREE.Vector3();
    update(): boolean {
      return false;
    }
    dispose(): void {}
  }
  return { OrbitControls };
});

vi.mock("../scene/renderer/threeRenderer", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../scene/renderer/threeRenderer")>();
  return {
    ...actual,
    async mountThreeSpatialRenderer(
      ...args: Parameters<typeof actual.mountThreeSpatialRenderer>
    ) {
      rendererTransitionState.callbacks.push(args[1] ?? {});
      const renderer = await actual.mountThreeSpatialRenderer(...args);
      if (renderer === undefined) return undefined;
      const container = args[0];
      const isFull = () =>
        container.closest(".spatial-enhancement")?.classList.contains(
          "spatial-enhancement--full",
        ) === true;
      return {
        ...renderer,
        captureReaderTransition() {
          rendererTransitionState.calls.push({
            operation: "capture",
            full: isFull(),
          });
          renderer.captureReaderTransition();
        },
        resize() {
          rendererTransitionState.calls.push({
            operation: "resize",
            full: isFull(),
          });
          renderer.resize();
        },
        setMode(mode: Parameters<typeof renderer.setMode>[0]) {
          rendererTransitionState.calls.push({
            operation: "set-mode",
            full: isFull(),
            mode,
          });
          renderer.setMode(mode);
        },
        syncProjection(projection: SpatialRendererProjection) {
          rendererTransitionState.projections.push(projection);
          renderer.syncProjection(projection);
        },
      };
    },
  };
});

import type {
  Disposable,
  ExtensionContribution,
  FrontendModuleContext,
} from "../../../composition/contracts";
import { bindUiTooltips } from "../../../host/ui/tooltipOverlay";
import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_LOCAL_LEXICAL_V2_PROVIDER_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
  type AgenticSpatialSurfaceV3,
  type SpatialSemanticMedia,
  type SpatialSemanticMessagePresentation,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
} from "../../../contracts/relevance/spatial";
import { createSpatialModule } from "./module";

const disposables: Disposable[] = [];
const originalImageDecode = Object.getOwnPropertyDescriptor(
  HTMLImageElement.prototype,
  "decode",
);
const malformedNeighborhoods: readonly (readonly [
  string,
  (base: SpatialSemanticNeighborhood) => SpatialSemanticNeighborhood,
])[] = [
  [
    "unlinked cross-session target",
    (base) => ({
      ...base,
      nodes: [
        ...base.nodes,
        {
          ...base.nodes[1],
          braneId: "brane-unlinked",
          sessionId: "session-unlinked",
          turnId: "turn-unlinked",
          title: "Unlinked answer",
        },
      ],
    }),
  ],
  [
    "same-session target",
    (base) => ({
      ...base,
      nodes: base.nodes.map((node) =>
        node.braneId === "brane-related"
          ? { ...node, sessionId: base.focusSessionId }
          : node,
      ),
    }),
  ],
  [
    "reversed target-to-focus edge",
    (base) => ({
      ...base,
      edges: base.edges.map((edge) => ({
        ...edge,
        sourceBraneId: edge.targetBraneId,
        targetBraneId: edge.sourceBraneId,
      })),
    }),
  ],
  [
    "target mislabeled as focus",
    (base) => ({
      ...base,
      nodes: base.nodes.map((node) =>
        node.braneId === "brane-related"
          ? {
              ...node,
              isFocus: true,
              sessionId: base.focusSessionId,
              turnId: base.focusTurnId ?? node.turnId,
            }
          : node,
      ),
    }),
  ],
  [
    "focus-turn version skew",
    (base) => ({
      ...base,
      nodes: base.nodes.map((node) =>
        node.isFocus ? { ...node, turnId: "turn-version-skew" } : node,
      ),
    }),
  ],
];
const validPresentationFile = {
  versionId: "version-file",
  displayName: "README.TXT",
  mediaType: "text/plain",
} as const;
const malformedPresentationFiles: readonly (readonly [string, unknown])[] = [
  ["a non-array file collection", { ...validPresentationFile }],
  [
    "more than six file descriptors",
    Array.from({ length: 7 }, (_, index) => ({
      ...validPresentationFile,
      versionId: `version-file-${index}`,
    })),
  ],
  [
    "duplicate file version identities",
    [validPresentationFile, { ...validPresentationFile }],
  ],
  [
    "an unbounded file display name",
    [{ ...validPresentationFile, displayName: "x".repeat(256) }],
  ],
  [
    "a padded file media type",
    [{ ...validPresentationFile, mediaType: " text/plain" }],
  ],
];

describe("Spatial semantic surface interaction", () => {
  afterEach(async () => {
    for (const disposable of disposables.splice(0).reverse()) {
      await disposable.dispose();
    }
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    if (originalImageDecode === undefined) {
      Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
    } else {
      Object.defineProperty(
        HTMLImageElement.prototype,
        "decode",
        originalImageDecode,
      );
    }
    rendererTransitionState.calls.length = 0;
    rendererTransitionState.callbacks.length = 0;
    rendererTransitionState.projections.length = 0;
    document.body.replaceChildren();
  });

  test("exposes the exact related node as the primary reduced-motion reader navigation", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    let contribution: ExtensionContribution<AgenticSpatialSurfaceV3> | undefined;
    const module = createSpatialModule();
    const runtime = await module.activate({
      moduleId: "ai.branespace.shell.spatial",
      abortSignal: new AbortController().signal,
      extensions: {
        contribute(candidate) {
          contribution = candidate as ExtensionContribution<AgenticSpatialSurfaceV3>;
          return { dispose() {} };
        },
      },
      presentations: inertPresentations(),
      uiCommands: { register: () => ({ dispose() {} }) },
    } satisfies FrontendModuleContext);
    disposables.push(runtime);

    const readerRoot = document.createElement("main");
    const composerRoot = document.createElement("form");
    const message = document.createElement("article");
    message.tabIndex = -1;
    readerRoot.append(message);
    document.body.append(readerRoot, composerRoot);
    const navigateToTarget = vi.fn(async () => true);
    let neighborhoodFreshness: SpatialSemanticNeighborhoodFreshness =
      "current";
    let notifySpatialChange: (() => void) | undefined;
    const surface: AgenticSpatialSurfaceV3 = {
      apiVersion: 3,
      viewId: "view-current",
      readerRoot,
      composerRoot,
      getItems: () => [
        {
          id: "message-current",
          braneId: "brane-current",
          type: "agent.session.message",
          role: "user",
          title: "Current question",
          summary: "Tell me about John von Neumann.",
          element: message,
        },
      ],
      getSemanticNeighborhood: () => ({
        schemaId: SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
        state: "ready",
        focusSessionId: "session-current",
        focusTurnId: "turn-current",
        sourceWatermark: 42,
        providerId: SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
        providerPluginId: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
        providerCapabilityName: SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
        truncated: false,
        nodes: [
          {
            braneId: "brane-current",
            sessionId: "session-current",
            turnId: "turn-current",
            role: "user",
            title: "Current question",
            summary: "Tell me about John von Neumann.",
            createdAt: "2026-08-24T11:59:00.000Z",
            sourceEventSequence: 40,
            isFocus: true,
          },
          {
            braneId: "brane-related",
            sessionId: "session-related",
            turnId: "turn-related",
            role: "assistant",
            title: "Related answer",
            summary: "A prior conversation about John von Neumann.",
            createdAt: "2026-08-23T11:00:00.000Z",
            sourceEventSequence: 21,
            isFocus: false,
          },
        ],
        edges: [
          {
            sourceBraneId: "brane-current",
            targetBraneId: "brane-related",
            kind: "semantic_similarity",
            score: 0.91,
            rank: 1,
          },
        ],
      }),
      getSemanticNeighborhoodFreshness: () => neighborhoodFreshness,
      resolveMessagePresentation: async () => ({ files: [], media: [] }),
      navigateToTarget,
      subscribe(listener) {
        notifySpatialChange = listener;
        return { dispose() {} };
      },
    };
    const container = document.createElement("div");
    document.body.append(container);
    if (contribution === undefined) {
      throw new Error("Spatial contribution was not registered.");
    }
    const mounted = await contribution.mount(container, {
      moduleId: "ai.branespace.shell.spatial",
      viewId: "view-current",
      outletInstanceId: "outlet-spatial",
      abortSignal: new AbortController().signal,
      getSnapshot: () => surface,
    });
    if (mounted !== undefined) disposables.push(mounted);

    const root = container.querySelector<HTMLElement>(".spatial-enhancement");
    const relatedControl = container.querySelector<HTMLDetailsElement>(
      "details.spatial-alternative",
    );
    const relatedSummary = relatedControl?.querySelector<HTMLElement>("summary");
    expect(root?.dataset.readerSemanticNavigation).toBe("semantic-cards");
    expect(relatedControl?.hidden).toBe(false);
    expect(relatedSummary?.textContent).toBe("Related1");
    expect(relatedSummary?.getAttribute("aria-label")).toBe(
      "Related semantic conversation, 1",
    );
    expect(relatedControl?.querySelectorAll("button")).toHaveLength(1);
    expect(
      relatedControl?.querySelector('[data-spatial-brane-id="brane-current"]'),
    ).toBeNull();

    relatedControl!.open = true;
    const related = container.querySelector<HTMLButtonElement>(
      'button[aria-label="Open related session: Related answer"]',
    );
    expect(related).not.toBeNull();
    expect(related?.type).toBe("button");
    expect(related?.tabIndex).toBe(0);
    expect(related?.dataset.spatialBraneId).toBe("brane-related");
    expect(related?.dataset.spatialSessionId).toBe("session-related");
    expect(related?.dataset.spatialTurnId).toBe("turn-related");
    related?.focus();
    expect(document.activeElement).toBe(related);

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(relatedControl?.open).toBe(false);
    expect(document.activeElement).toBe(relatedSummary);

    relatedControl!.open = true;
    related?.click();

    expect(relatedControl?.open).toBe(false);
    expect(navigateToTarget).toHaveBeenCalledOnce();
    expect(navigateToTarget).toHaveBeenCalledWith({
      sessionId: "session-related",
      messageBraneId: "brane-related",
      turnId: "turn-related",
    });
    await flushMicrotasks();
    expect(container.querySelector(".spatial-live")?.textContent).toBe(
      "Opened related session: Related answer.",
    );

    neighborhoodFreshness = "degraded";
    notifySpatialChange?.();
    expect(root?.dataset.semanticProjectionState).toBe("degraded");
    expect(relatedSummary?.textContent).toBe("Related · stale1");
    expect(relatedSummary?.getAttribute("aria-label")).toBe(
      "Related semantic conversations stale, 1 result; navigation paused",
    );
    const staleRelated = container.querySelector<HTMLButtonElement>(
      'button[aria-label="Open related session: Related answer"]',
    );
    expect(staleRelated?.disabled).toBe(true);

    staleRelated?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await flushMicrotasks();
    expect(navigateToTarget).toHaveBeenCalledOnce();
    expect(container.querySelector(".spatial-live")?.textContent).toBe(
      "Related conversations are stale; navigation is paused.",
    );
  });

  test("withholds an unlinked target when the exact focus is absent", async () => {
    let contribution: ExtensionContribution<AgenticSpatialSurfaceV3> | undefined;
    const module = createSpatialModule();
    const runtime = await module.activate({
      moduleId: "ai.branespace.shell.spatial",
      abortSignal: new AbortController().signal,
      extensions: {
        contribute(candidate) {
          contribution = candidate as ExtensionContribution<AgenticSpatialSurfaceV3>;
          return { dispose() {} };
        },
      },
      presentations: inertPresentations(),
      uiCommands: { register: () => ({ dispose() {} }) },
    } satisfies FrontendModuleContext);
    disposables.push(runtime);

    const readerRoot = document.createElement("main");
    const composerRoot = document.createElement("form");
    document.body.append(readerRoot, composerRoot);
    const navigateToTarget = vi.fn(async () => false);
    const surface: AgenticSpatialSurfaceV3 = {
      apiVersion: 3,
      viewId: "view-current",
      readerRoot,
      composerRoot,
      getItems: () => [],
      getSemanticNeighborhood: () => ({
        schemaId: SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
        state: "ready",
        focusSessionId: "session-current",
        focusTurnId: "turn-current",
        sourceWatermark: 42,
        providerId: SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
        providerPluginId: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
        providerCapabilityName: SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
        truncated: false,
        nodes: [
          {
            braneId: "brane-related",
            sessionId: "session-related",
            turnId: "turn-related",
            role: "assistant",
            title: "Missing related answer",
            summary: "The stale projection no longer has an exact DOM target.",
            createdAt: "2026-08-23T11:00:00.000Z",
            sourceEventSequence: 21,
            isFocus: false,
          },
        ],
        edges: [],
      }),
      getSemanticNeighborhoodFreshness: () => "current",
      resolveMessagePresentation: async () => ({ files: [], media: [] }),
      navigateToTarget,
      subscribe: () => ({ dispose() {} }),
    };
    const container = document.createElement("div");
    document.body.append(container);
    if (contribution === undefined) {
      throw new Error("Spatial contribution was not registered.");
    }
    const mounted = await contribution.mount(container, {
      moduleId: "ai.branespace.shell.spatial",
      viewId: "view-current",
      outletInstanceId: "outlet-spatial",
      abortSignal: new AbortController().signal,
      getSnapshot: () => surface,
    });
    if (mounted !== undefined) disposables.push(mounted);

    expect(
      container.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
        .semanticProjectionState,
    ).toBe("unavailable");
    expect(
      container.querySelector<HTMLDetailsElement>(".spatial-alternative")
        ?.hidden,
    ).toBe(true);
    expect(
      container.querySelector(
        'button[aria-label="Open related session: Missing related answer"]',
      ),
    ).toBeNull();
    expect(container.querySelectorAll(".spatial-alternative__item")).toHaveLength(
      0,
    );
    expect(navigateToTarget).not.toHaveBeenCalled();
  });

  test("shows bounded related-message media in the reader particle and releases it when stale", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => null,
    );
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const createObjectUrl = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValueOnce("blob:spatial-related-source")
      .mockReturnValueOnce("blob:spatial-related-image");
    const revokeObjectUrl = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    const naturalWidth = vi
      .spyOn(HTMLImageElement.prototype, "naturalWidth", "get")
      .mockReturnValue(96);
    const naturalHeight = vi
      .spyOn(HTMLImageElement.prototype, "naturalHeight", "get")
      .mockReturnValue(64);
    const previousDecode = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    let finishSourceDecode: (() => void) | undefined;
    const pendingSourceDecode = new Promise<void>((resolve) => {
      finishSourceDecode = resolve;
    });
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: vi
        .fn()
        .mockImplementationOnce(() => pendingSourceDecode)
        .mockResolvedValue(undefined),
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(
      (callback) => callback(new Blob(["thumb"], { type: "image/webp" })),
    );
    try {
      const content = new Blob(["png"], { type: "image/png" });
      const resolveMessagePresentation = vi.fn(async (
        _query: Parameters<AgenticSpatialSurfaceV3["resolveMessagePresentation"]>[0],
      ) => ({ files: [{
        versionId: "version-image",
        displayName: "generated-map.png",
        mediaType: "image/png",
      }, {
        versionId: "version-report",
        displayName: "generated-report.pdf",
        mediaType: "application/pdf",
      }], media: [{
        versionId: "version-image",
        displayName: "generated-map.png",
        mediaType: "image/png",
        contentSizeBytes: content.size,
        content,
      }] }));
      const { container, navigateToTarget, setFreshness } =
        await mountNeighborhoodSurface(
          validNeighborhood(),
          "brane-current",
          undefined,
          resolveMessagePresentation,
        );
      await vi.waitFor(() => expect(createObjectUrl).toHaveBeenCalledTimes(1));
      // A same-evidence surface refresh during decode must neither stale the
      // result nor strand the target without a queued replacement.
      setFreshness("current");
      finishSourceDecode?.();
      await vi.waitFor(() => {
        expect(
          container.querySelector<HTMLImageElement>(
            ".spatial-reader-semantic-card__thumbnail",
          )?.src,
        ).toBe("blob:spatial-related-image");
      });

      const card = container.querySelector<HTMLButtonElement>(
        ".spatial-reader-semantic-card",
      );
      const image = card?.querySelector<HTMLImageElement>(
        ".spatial-reader-semantic-card__thumbnail",
      );
      expect(image?.src).toBe("blob:spatial-related-image");
      expect(image?.alt).toBe("");
      expect(card?.getAttribute("aria-label")).toContain(
        "Includes image: generated-map.png",
      );
      expect(resolveMessagePresentation).toHaveBeenCalledWith(
        expect.objectContaining({
          target: {
            sessionId: "session-related",
            turnId: "turn-related",
            messageBraneId: "brane-related",
          },
          sourceWatermark: 42,
          maxContentBytes: 12 * 1024 * 1024,
          maxItems: 6,
        }),
      );
      expect(rendererTransitionState.projections.at(-1)?.satellites)
        .toContainEqual(expect.objectContaining({
          id: "brane-related",
          files: [
            {
              identity: "version-image",
              displayName: "generated-map.png",
              mediaType: "image/png",
            },
            {
              identity: "version-report",
              displayName: "generated-report.pdf",
              mediaType: "application/pdf",
            },
          ],
        }));
      card?.click();
      await flushMicrotasks();
      expect(navigateToTarget).toHaveBeenCalledOnce();

      setFreshness("degraded");
      expect(
        card?.querySelector(".spatial-reader-semantic-card__thumbnail"),
      ).toBeNull();
      expect(revokeObjectUrl).toHaveBeenCalledWith(
        "blob:spatial-related-image",
      );
      expect(revokeObjectUrl).toHaveBeenCalledWith(
        "blob:spatial-related-source",
      );
      expect(createObjectUrl).toHaveBeenCalledTimes(2);
      expect(rendererTransitionState.projections.at(-1)?.satellites).toEqual(
        [],
      );
    } finally {
      naturalWidth.mockRestore();
      naturalHeight.mockRestore();
      if (previousDecode === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(
          HTMLImageElement.prototype,
          "decode",
          previousDecode,
        );
      }
    }
  });

  test("bounds six-preview decoding to two pipelines and revokes every URL when stale", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const createdUrls: string[] = [];
    let sourceSequence = 0;
    let thumbnailSequence = 0;
    vi.spyOn(URL, "createObjectURL").mockImplementation((content) => {
      const url = content instanceof Blob && content.type === "image/webp"
        ? `blob:six-thumbnail-${++thumbnailSequence}`
        : `blob:six-source-${++sourceSequence}`;
      createdUrls.push(url);
      return url;
    });
    const revokeObjectUrl = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    vi.spyOn(
      HTMLImageElement.prototype,
      "naturalWidth",
      "get",
    ).mockReturnValue(96);
    vi.spyOn(
      HTMLImageElement.prototype,
      "naturalHeight",
      "get",
    ).mockReturnValue(64);
    const pendingDecodes: Array<() => void> = [];
    let activeDecodes = 0;
    let peakActiveDecodes = 0;
    const previousDecodeDescriptor = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: vi.fn(() => {
        activeDecodes += 1;
        peakActiveDecodes = Math.max(peakActiveDecodes, activeDecodes);
        return new Promise<void>((resolve) => {
          pendingDecodes.push(() => {
            activeDecodes -= 1;
            resolve();
          });
        });
      }),
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(
      (callback) => callback(new Blob(["thumb"], { type: "image/webp" })),
    );
    try {
      const media = Array.from({ length: 6 }, (_, index) =>
        sizedRasterMedia(`six-version-${index + 1}`)
      );
      const resolveMessagePresentation = vi.fn(async () => ({
        files: media.map(spatialFileDescriptor),
        media,
      }));
      const mounted = await mountNeighborhoodSurface(
        validNeighborhood(),
        "brane-current",
        undefined,
        resolveMessagePresentation,
      );

      await vi.waitFor(() => expect(pendingDecodes).toHaveLength(2));
      expect(peakActiveDecodes).toBe(2);
      const heldFirstDecode = pendingDecodes.shift();
      if (heldFirstDecode === undefined) {
        throw new Error("The first controlled image decode was not started.");
      }
      // Let items 2–6 finish before item 1. The bounded worker pool must still
      // publish previews in canonical artifact order, not completion order.
      for (let completed = 0; completed < 10; completed += 1) {
        await vi.waitFor(() =>
          expect(pendingDecodes.length).toBeGreaterThan(0)
        );
        pendingDecodes.shift()?.();
        await flushMicrotasks();
        expect(activeDecodes).toBeLessThanOrEqual(2);
      }
      expect(activeDecodes).toBe(1);
      heldFirstDecode();
      await flushMicrotasks();
      await vi.waitFor(() =>
        expect(pendingDecodes.length).toBeGreaterThan(0)
      );
      pendingDecodes.shift()?.();
      await flushMicrotasks();
      await vi.waitFor(() =>
        expect(
          mounted.container.querySelectorAll(
            ".spatial-reader-semantic-card__thumbnail",
          ),
        ).toHaveLength(6)
      );
      expect(activeDecodes).toBe(0);
      expect(peakActiveDecodes).toBe(2);
      expect(createdUrls).toHaveLength(12);
      const relatedCard = mounted.container.querySelector<HTMLElement>(
        "[data-spatial-brane-id='brane-related']",
      );
      expect(relatedCard?.getAttribute("aria-label")).toContain(
        "Includes 6 images: six-version-1.png, six-version-2.png, " +
          "six-version-3.png, six-version-4.png, six-version-5.png, " +
          "six-version-6.png.",
      );
      expect(resolveMessagePresentation).toHaveBeenCalledWith(
        expect.objectContaining({
          target: {
            sessionId: "session-related",
            turnId: "turn-related",
            messageBraneId: "brane-related",
          },
          sourceWatermark: 42,
          maxItems: 6,
        }),
      );

      mounted.setFreshness("degraded");
      await flushMicrotasks();
      for (const url of createdUrls) {
        expect(
          revokeObjectUrl.mock.calls.filter(([candidate]) => candidate === url),
        ).toHaveLength(1);
      }
    } finally {
      if (previousDecodeDescriptor === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(HTMLImageElement.prototype, "decode", {
          ...previousDecodeDescriptor,
        });
      }
    }
  });

  test("poisons the media lane when browser-native decodes exceed their deadline", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const createdUrls: string[] = [];
    vi.spyOn(URL, "createObjectURL").mockImplementation(() => {
      const url = `blob:hung-source-${createdUrls.length + 1}`;
      createdUrls.push(url);
      return url;
    });
    const revokeObjectUrl = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    const previousDecodeDescriptor = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    const decode = vi.fn(() => new Promise<void>(() => {}));
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: decode,
    });
    try {
      const media = Array.from({ length: 6 }, (_, index) =>
        sizedRasterMedia(`hung-version-${index + 1}`)
      );
      const mounted = await mountNeighborhoodSurface(
        validNeighborhood(),
        "brane-current",
        undefined,
        async () => ({
          files: media.map(spatialFileDescriptor),
          media,
        }),
      );
      await flushMicrotasks();

      expect(decode).toHaveBeenCalledTimes(2);
      expect(createdUrls).toHaveLength(2);
      await vi.advanceTimersByTimeAsync(5_001);
      await flushMicrotasks();

      // Both browser promises are intentionally still pending. No later item
      // may start decoding, and source URL custody must already be released.
      expect(decode).toHaveBeenCalledTimes(2);
      expect(createdUrls).toHaveLength(2);
      for (const url of createdUrls) {
        expect(
          revokeObjectUrl.mock.calls.filter(([candidate]) => candidate === url),
        ).toHaveLength(1);
      }
      mounted.setFreshness("degraded");
      await flushMicrotasks();
      expect(
        mounted.container.querySelectorAll(
          ".spatial-reader-semantic-card__thumbnail",
        ),
      ).toHaveLength(0);
    } finally {
      if (previousDecodeDescriptor === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(
          HTMLImageElement.prototype,
          "decode",
          previousDecodeDescriptor,
        );
      }
      vi.useRealTimers();
    }
  });

  test("projects current-message media into the CSS3D conversation particle", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    vi.spyOn(URL, "createObjectURL")
      .mockReturnValueOnce("blob:spatial-current-source")
      .mockReturnValueOnce("blob:spatial-current-image");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const naturalWidth = vi
      .spyOn(HTMLImageElement.prototype, "naturalWidth", "get")
      .mockReturnValue(120);
    const naturalHeight = vi
      .spyOn(HTMLImageElement.prototype, "naturalHeight", "get")
      .mockReturnValue(90);
    const previousDecode = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: vi.fn(async () => {}),
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(
      (callback) => callback(new Blob(["thumb"], { type: "image/webp" })),
    );
    try {
      const content = new Blob(["jpeg"], { type: "image/jpeg" });
      const resolveMessagePresentation = vi.fn(async (
        _query: Parameters<AgenticSpatialSurfaceV3["resolveMessagePresentation"]>[0],
      ) => ({ files: [{
        versionId: "version-current-image",
        displayName: "assistant-image.jpg",
        mediaType: "image/jpeg",
      }, {
        versionId: "version-current-readme",
        displayName: "README.TXT",
        mediaType: "text/plain",
      }], media: [{
        versionId: "version-current-image",
        displayName: "assistant-image.jpg",
        mediaType: "image/jpeg",
        contentSizeBytes: content.size,
        content,
      }] }));
      const { container } = await mountNeighborhoodSurface(
        emptyNeighborhood(),
        "brane-current",
        undefined,
        resolveMessagePresentation,
        true,
      );
      await vi.waitFor(() => {
        expect(
          container.querySelector<HTMLImageElement>(
            ".spatial-card__thumbnail",
          )?.src,
        ).toBe("blob:spatial-current-image");
      });

      const card = container.querySelector<HTMLButtonElement>(".spatial-card");
      expect(
        card?.querySelector<HTMLImageElement>(".spatial-card__thumbnail")?.src,
      ).toBe("blob:spatial-current-image");
      expect(card?.getAttribute("aria-label")).toContain(
        "Includes image: assistant-image.jpg",
      );
      expect(rendererTransitionState.projections.at(-1)?.primary)
        .toContainEqual(expect.objectContaining({
          id: "message-current",
          media: [{
            identity: "version-current-image",
            displayName: "assistant-image.jpg",
            url: "blob:spatial-current-image",
          }],
          files: [
            {
              identity: "version-current-image",
              displayName: "assistant-image.jpg",
              mediaType: "image/jpeg",
            },
            {
              identity: "version-current-readme",
              displayName: "README.TXT",
              mediaType: "text/plain",
            },
          ],
        }));
      expect(resolveMessagePresentation).toHaveBeenCalledWith(
        expect.objectContaining({
          target: {
            sessionId: "session-current",
            turnId: "turn-current",
            messageBraneId: "brane-current",
          },
          sourceRevision: 1,
        }),
      );
      expect(resolveMessagePresentation.mock.calls[0]?.[0]).not.toHaveProperty(
        "sourceWatermark",
      );
    } finally {
      naturalWidth.mockRestore();
      naturalHeight.mockRestore();
      if (previousDecode === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(
          HTMLImageElement.prototype,
          "decode",
          previousDecode,
        );
      }
    }
  });

  test("rejects a media surface result that exceeds the per-message item bound", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const createObjectUrl = vi.spyOn(URL, "createObjectURL");
    const content = new Blob(["png"], { type: "image/png" });
    const resolveMessagePresentation = vi.fn(async () => ({
      files: [1, 2, 3, 4, 5, 6, 7].map((position) => ({
        versionId: `version-image-${position}`,
        displayName: `image-${position}.png`,
        mediaType: "image/png",
      })),
      media: [1, 2, 3, 4, 5, 6, 7].map((position) => ({
        versionId: `version-image-${position}`,
        displayName: `image-${position}.png`,
        mediaType: "image/png",
        contentSizeBytes: content.size,
        content,
      })),
    }));
    const { container } = await mountNeighborhoodSurface(
      validNeighborhood(),
      "brane-current",
      undefined,
      resolveMessagePresentation,
    );

    await vi.waitFor(() =>
      expect(resolveMessagePresentation).toHaveBeenCalledOnce()
    );
    await flushMicrotasks();
    expect(
      container.querySelector(".spatial-reader-semantic-card__thumbnail"),
    ).toBeNull();
    expect(createObjectUrl).not.toHaveBeenCalled();
  });

  test.each(malformedPresentationFiles)(
    "rejects a message presentation with %s",
    async (_label, files) => {
      vi.stubGlobal(
        "matchMedia",
        vi.fn((query: string) => mediaQuery(query, true)),
      );
      const createObjectUrl = vi.spyOn(URL, "createObjectURL");
      const resolveMessagePresentation = vi.fn(async () => ({
        files,
        media: [],
      }) as unknown as SpatialSemanticMessagePresentation);

      await mountNeighborhoodSurface(
        validNeighborhood(),
        "brane-current",
        undefined,
        resolveMessagePresentation,
      );

      await vi.waitFor(() =>
        expect(resolveMessagePresentation).toHaveBeenCalledOnce()
      );
      await flushMicrotasks();
      const related = rendererTransitionState.projections.at(-1)?.satellites
        ?.find((item) => item.id === "brane-related");
      expect(related?.files ?? []).toEqual([]);
      expect(createObjectUrl).not.toHaveBeenCalled();
    },
  );

  test("retains only sanitized file descriptor fields from a valid presentation", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => null,
    );
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const resolveMessagePresentation = vi.fn(async () => ({
      files: [{
        ...validPresentationFile,
        artifactId: "private-artifact-selector",
        contentObjectId: "private-content-selector",
        path: "/private/source/path",
        content: new Blob(["private"]),
      }],
      media: [],
    }) as unknown as SpatialSemanticMessagePresentation);

    await mountNeighborhoodSurface(
      validNeighborhood(),
      "brane-current",
      undefined,
      resolveMessagePresentation,
    );

    await vi.waitFor(() => {
      const related = rendererTransitionState.projections.at(-1)?.satellites
        ?.find((item) => item.id === "brane-related");
      expect(related?.files).toEqual([{
        identity: validPresentationFile.versionId,
        displayName: validPresentationFile.displayName,
        mediaType: validPresentationFile.mediaType,
      }]);
      expect(related?.files?.[0]).not.toHaveProperty("artifactId");
      expect(related?.files?.[0]).not.toHaveProperty("contentObjectId");
      expect(related?.files?.[0]).not.toHaveProperty("path");
      expect(related?.files?.[0]).not.toHaveProperty("content");
    });
  });

  test("keeps higher-priority thumbnails when a lower-priority target reaches the live bound", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    let objectUrlSequence = 0;
    vi.spyOn(URL, "createObjectURL").mockImplementation(
      () => `blob:priority-${++objectUrlSequence}`,
    );
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(
      64,
    );
    vi.spyOn(
      HTMLImageElement.prototype,
      "naturalHeight",
      "get",
    ).mockReturnValue(64);
    const previousDecode = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: vi.fn(async () => {}),
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(
      (callback) => callback(new Blob(["thumb"], { type: "image/webp" })),
    );
    try {
      const base = validNeighborhood();
      const relatedNodes = Array.from({ length: 13 }, (_, index) => ({
        ...base.nodes[1]!,
        braneId: `brane-related-${String(index + 1).padStart(2, "0")}`,
        sessionId: `session-related-${String(index + 1).padStart(2, "0")}`,
        turnId: `turn-related-${String(index + 1).padStart(2, "0")}`,
        sourceEventSequence: 100 + index,
      }));
      const neighborhood: SpatialSemanticNeighborhood = {
        ...base,
        nodes: [base.nodes[0]!, ...relatedNodes],
        edges: relatedNodes.map((node, index) => ({
          sourceBraneId: base.nodes[0]!.braneId,
          targetBraneId: node.braneId,
          kind: "semantic_similarity" as const,
          score: 0.9 - index * 0.01,
          rank: index + 1,
        })),
      };
      const content = new Blob(["png"], { type: "image/png" });
      const resolveMessagePresentation = vi.fn(
        async (
          query: Parameters<
            AgenticSpatialSurfaceV3["resolveMessagePresentation"]
          >[0],
        ) => ({
          files: [1, 2].map((position) => ({
            versionId: `${query.target.messageBraneId}-version-${position}`,
            displayName: `image-${position}.png`,
            mediaType: "image/png",
          })),
          media: query.maxItems === 0 ? [] : [1, 2].map((position) => ({
            versionId: `${query.target.messageBraneId}-version-${position}`,
            displayName: `image-${position}.png`,
            mediaType: "image/png",
            contentSizeBytes: content.size,
            content,
          })),
        }),
      );
      const { container } = await mountNeighborhoodSurface(
        neighborhood,
        "brane-current",
        undefined,
        resolveMessagePresentation,
      );

      await vi.waitFor(() =>
        expect(resolveMessagePresentation).toHaveBeenCalledTimes(13),
      );
      await flushMicrotasks();
      expect(
        container.querySelector(
          '[data-spatial-brane-id="brane-related-01"] .spatial-reader-semantic-card__thumbnail',
        ),
      ).not.toBeNull();
      expect(
        container.querySelector(
          '[data-spatial-brane-id="brane-related-13"] .spatial-reader-semantic-card__thumbnail',
        ),
      ).toBeNull();
    } finally {
      if (previousDecode === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(
          HTMLImageElement.prototype,
          "decode",
          previousDecode,
        );
      }
    }
  });

  test.each([
    ["an oversized edge", 8_193, 1],
    ["an oversized pixel area", 8_192, 4_097],
  ])("rejects source media with %s", async (_case, width, height) => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const raster = installSpatialRasterPipeline(
      "rejected-source",
      { width, height },
      { width: 1, height: 1 },
    );
    const media = sizedRasterMedia("rejected-version");
    const { container } = await mountNeighborhoodSurface(
      validNeighborhood(),
      "brane-current",
      undefined,
      async () => ({
        files: [spatialFileDescriptor(media)],
        media: [media],
      }),
    );

    await vi.waitFor(() =>
      expect(raster.revokeObjectUrl).toHaveBeenCalledWith(
        "blob:rejected-source-source-1",
      ),
    );
    expect(raster.toBlob).not.toHaveBeenCalled();
    expect(
      container.querySelector(".spatial-reader-semantic-card__thumbnail"),
    ).toBeNull();
  });

  test("admits the exact intrinsic bounds and downscales the display bitmap to 512 pixels", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const raster = installSpatialRasterPipeline(
      "bounded-source",
      { width: 8_192, height: 4_096 },
      { width: 512, height: 256 },
    );
    const media = sizedRasterMedia("bounded-version");
    const { container } = await mountNeighborhoodSurface(
      validNeighborhood(),
      "brane-current",
      undefined,
      async () => ({
        files: [spatialFileDescriptor(media)],
        media: [media],
      }),
    );

    await vi.waitFor(() =>
      expect(
        container.querySelector<HTMLImageElement>(
          ".spatial-reader-semantic-card__thumbnail",
        )?.src,
      ).toBe("blob:bounded-source-thumbnail-1"),
    );
    expect(raster.encodedSizes).toEqual([[512, 256]]);
    expect(raster.revokeObjectUrl).toHaveBeenCalledWith(
      "blob:bounded-source-source-1",
    );
  });

  test("releases the source URL when native image decode reaches its deadline", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const createObjectUrl = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:decode-timeout");
    const revokeObjectUrl = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    const previousDecode = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: vi.fn(() => new Promise<void>(() => {})),
    });
    try {
      await mountNeighborhoodSurface(
        validNeighborhood(),
        "brane-current",
        undefined,
        async () => {
          const media = sizedRasterMedia("timeout-version");
          return { files: [spatialFileDescriptor(media)], media: [media] };
        },
      );
      await flushMicrotasks();
      expect(createObjectUrl).toHaveBeenCalledOnce();

      await vi.advanceTimersByTimeAsync(5_000);
      await flushMicrotasks();

      expect(revokeObjectUrl).toHaveBeenCalledWith("blob:decode-timeout");
    } finally {
      if (previousDecode === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(
          HTMLImageElement.prototype,
          "decode",
          previousDecode,
        );
      }
      vi.useRealTimers();
    }
  });

  test("aborts pending native image decode and releases its source URL on invalidation", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:decode-abort");
    const revokeObjectUrl = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    const previousDecode = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: vi.fn(() => new Promise<void>(() => {})),
    });
    let requestSignal: AbortSignal | undefined;
    try {
      const { setFreshness } = await mountNeighborhoodSurface(
        validNeighborhood(),
        "brane-current",
        undefined,
        async (query) => {
          requestSignal = query.signal;
          const media = sizedRasterMedia("abort-version");
          return {
            files: [spatialFileDescriptor(media)],
            media: [media],
          };
        },
      );
      await flushMicrotasks();

      setFreshness("degraded");

      await vi.waitFor(() =>
        expect(revokeObjectUrl).toHaveBeenCalledWith("blob:decode-abort"),
      );
      expect(requestSignal?.aborted).toBe(true);
    } finally {
      if (previousDecode === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(
          HTMLImageElement.prototype,
          "decode",
          previousDecode,
        );
      }
    }
  });

  test("caps aggregate encoded media at 48 MiB and revokes an evicted thumbnail URL", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const raster = installSpatialRasterPipeline(
      "aggregate",
      { width: 64, height: 64 },
      { width: 64, height: 64 },
    );
    const initialTargets = Array.from(
      { length: 7 },
      (_, index) => `bounded-${index + 1}`,
    );
    const resolveMessagePresentation = vi.fn(
      async (
        query: Parameters<
          AgenticSpatialSurfaceV3["resolveMessagePresentation"]
        >[0],
      ) => {
        const media = sizedRasterMedia(
          `version-${query.target.messageBraneId}`,
          8 * 1024 * 1024,
        );
        return {
          files: [spatialFileDescriptor(media)],
          media: query.maxItems === 0 ? [] : [media],
        };
      },
    );
    const mounted = await mountNeighborhoodSurface(
      neighborhoodWithRelatedTargets(initialTargets),
      "brane-current",
      undefined,
      resolveMessagePresentation,
    );

    await vi.waitFor(() =>
      expect(resolveMessagePresentation).toHaveBeenCalledTimes(7),
    );
    await flushMicrotasks();
    expect(resolveMessagePresentation).toHaveBeenCalledTimes(7);
    expect(
      resolveMessagePresentation.mock.calls[5]?.[0].maxContentBytes,
    ).toBe(
      8 * 1024 * 1024,
    );
    expect(resolveMessagePresentation.mock.calls[6]?.[0]).toEqual(
      expect.objectContaining({ maxContentBytes: 0, maxItems: 0 }),
    );
    const admittedThumbnailUrls = raster.createdUrls.filter((url) =>
      url.includes("-thumbnail-"),
    );
    expect(admittedThumbnailUrls).toHaveLength(6);
    expect(
      raster.revokeObjectUrl.mock.calls.some((call: unknown[]) =>
        admittedThumbnailUrls.includes(String(call[0])),
      ),
    ).toBe(false);

    mounted.setNeighborhood(
      neighborhoodWithRelatedTargets(["new-priority", ...initialTargets]),
    );

    await vi.waitFor(() =>
      expect(resolveMessagePresentation).toHaveBeenCalledTimes(8),
    );
    expect(
      resolveMessagePresentation.mock.calls[7]?.[0].target.messageBraneId,
    ).toBe(
      "brane-new-priority",
    );
    expect(
      raster.revokeObjectUrl.mock.calls.some((call: unknown[]) =>
        admittedThumbnailUrls.includes(String(call[0])),
      ),
    ).toBe(true);
  });

  test("revokes thumbnail URLs on exact projection replacement and view disposal", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const raster = installSpatialRasterPipeline(
      "lifecycle",
      { width: 64, height: 64 },
      { width: 64, height: 64 },
    );
    const resolveMessagePresentation = vi.fn(async () => {
      const media = sizedRasterMedia("lifecycle-version");
      return { files: [spatialFileDescriptor(media)], media: [media] };
    });
    const mounted = await mountNeighborhoodSurface(
      validNeighborhood(),
      "brane-current",
      undefined,
      resolveMessagePresentation,
    );
    await vi.waitFor(() =>
      expect(
        mounted.container.querySelector<HTMLImageElement>(
          ".spatial-reader-semantic-card__thumbnail",
        )?.src,
      ).toBe("blob:lifecycle-thumbnail-1"),
    );

    mounted.setNeighborhood({
      ...validNeighborhood(),
      sourceWatermark: 43,
    });

    await vi.waitFor(() =>
      expect(
        mounted.container.querySelector<HTMLImageElement>(
          ".spatial-reader-semantic-card__thumbnail",
        )?.src,
      ).toBe("blob:lifecycle-thumbnail-2"),
    );
    expect(raster.revokeObjectUrl).toHaveBeenCalledWith(
      "blob:lifecycle-thumbnail-1",
    );

    await mounted.disposeSpatial();

    expect(raster.revokeObjectUrl).toHaveBeenCalledWith(
      "blob:lifecycle-thumbnail-2",
    );
  });

  test("leaves ordinary reader actions pointer-transparent in normal motion", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, false)),
    );
    const { container, navigateToTarget } = await mountNeighborhoodSurface(
      validNeighborhood(),
    );
    const message = document.querySelector("article");
    const underlyingAction = document.createElement("button");
    underlyingAction.textContent = "Open source";
    message?.append(underlyingAction);
    const action = vi.fn();
    underlyingAction.addEventListener("click", action);
    const click = new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      clientX: 320,
      clientY: 220,
    });

    expect(underlyingAction.dispatchEvent(click)).toBe(true);
    expect(click.defaultPrevented).toBe(false);
    expect(action).toHaveBeenCalledOnce();
    expect(navigateToTarget).not.toHaveBeenCalled();
    expect(
      container.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
        .readerSemanticNavigation,
    ).toBe("semantic-cards");
  });

  test("shows accessible deterministic semantic-card clusters when acceleration is unavailable", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    const resize = installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const {
      container,
      navigateToTarget,
      readerRoot,
      composerRoot,
      message,
      setFreshness,
    } = await mountNeighborhoodSurface(neighborhoodWithTwoTargets());
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    const sessionBar = document.createElement("nav");
    sessionBar.className = "agentic-session-bar";
    const action = document.createElement("button");
    action.textContent = "Open source";
    sessionBar.append(action);
    readerRoot.append(sessionBar);

    const viewport = domRect(0, 0, 1000, 700);
    const messageBounds = domRect(300, 180, 400, 120);
    const composerBounds = domRect(250, 540, 500, 140);
    const actionBounds = domRect(780, 205, 80, 40);
    const contentColumnBounds = domRect(250, 0, 500, viewport.height);
    mockRect(field, viewport);
    mockRect(readerRoot, viewport);
    mockRect(message, messageBounds);
    mockRect(composerRoot, composerBounds);
    mockRect(action, actionBounds);
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    expect(container.querySelector(".spatial-three-canvas")).toBeNull();
    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    const status = container.querySelector<HTMLElement>(".spatial-status");
    expect(mode?.disabled).toBe(true);
    expect(mode?.textContent).toBe("Spatial unavailable");
    expect(mode?.getAttribute("aria-pressed")).toBe("false");
    expect(mode?.getAttribute("aria-label")).toBe(
      "Semantic 3D spatial perspective",
    );
    expect(mode?.getAttribute("aria-description")).toContain(
      "WebGL or WebGPU acceleration is unavailable",
    );
    expect(status?.dataset.rendererState).toBe("reader-only");
    expect(status?.hidden).toBe(true);
    expect(status?.textContent).toBe("");
    expect(status?.textContent).not.toContain("Full spatial");
    mode?.click();
    expect(
      container.querySelector(".spatial-enhancement")?.classList.contains(
        "spatial-enhancement--full",
      ),
    ).toBe(false);
    expect(readerRoot.hidden).toBe(false);
    expect(composerRoot.hidden).toBe(false);
    for (const label of [
      "Layout: sphere",
      "Rotate left",
      "Rotate right",
      "Zoom out",
      "Zoom in",
    ]) {
      expect(
        [...container.querySelectorAll<HTMLButtonElement>("button")].find(
          (button) => button.textContent === label,
        )?.hidden,
      ).toBe(true);
    }
    const layer = container.querySelector<HTMLElement>(
      ".spatial-reader-semantic-layer",
    );
    expect(layer?.hidden).toBe(false);
    const cards = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ];
    expect(cards).toHaveLength(2);
    expect(cards.map((card) => [
      card.querySelector(".spatial-reader-semantic-card__type")?.textContent,
      card.querySelector(".spatial-reader-semantic-card__title")?.textContent,
      card.querySelector(".spatial-reader-semantic-card__summary")?.textContent,
    ])).toEqual([
      [
        "Related response",
        "Related answer",
        "A prior conversation about John von Neumann.",
      ],
      [
        "Related question",
        "Related question",
        "A second prior conversation about John von Neumann.",
      ],
    ]);
    const cardBounds = cards.map((card) => inlineCardRect(card, viewport));
    for (const [index, card] of cards.entries()) {
      expect(card.tagName).toBe("ARTICLE");
      expect(card.querySelector<HTMLButtonElement>(".spatial-reader-semantic-card__open")?.tabIndex).toBe(0);
      expect(card.getAttribute("aria-hidden")).toBeNull();
      expect(getComputedStyle(card).pointerEvents).toBe("auto");
      expect(cardBounds[index]?.width).toBeGreaterThanOrEqual(136);
      expect(cardBounds[index]?.width).toBeLessThanOrEqual(196);
      expect(containsRect(viewport, cardBounds[index]!)).toBe(true);
      expect(intersectsRect(cardBounds[index]!, messageBounds)).toBe(false);
      expect(intersectsRect(cardBounds[index]!, composerBounds)).toBe(false);
      expect(intersectsRect(cardBounds[index]!, actionBounds)).toBe(false);
      expect(intersectsRect(cardBounds[index]!, contentColumnBounds)).toBe(false);
      expect(card.dataset.spatialDepthBand).toBe(
        index === 0 ? "near" : "middle",
      );
      expect(card.style.getPropertyValue("--spatial-reader-depth")).not.toBe("");
      expect(card.style.getPropertyValue("--spatial-reader-opacity")).not.toBe("");
    }
    expect(new Set(cards.map((card) => card.dataset.spatialAnchorId))).toEqual(
      new Set(["brane-current"]),
    );
    expect(cards.map((card) => card.dataset.spatialClusterIndex)).toEqual([
      "0",
      "1",
    ]);
    expect(cards[0]?.style.getPropertyValue("--spatial-reader-opacity")).toBe(
      "0.98",
    );
    expect(cards[1]?.style.getPropertyValue("--spatial-reader-opacity")).toBe(
      "0.38",
    );
    expect(intersectsRect(cardBounds[0]!, cardBounds[1]!)).toBe(true);
    expect(overlapRatio(cardBounds[0]!, cardBounds[1]!)).toBeGreaterThan(0.8);
    const inspector = container.querySelector<HTMLElement>(
      ".spatial-inspector",
    );
    expect(inspector?.hidden).toBe(true);
    cards[0]?.dispatchEvent(new MouseEvent("mouseenter"));
    expect(cards.every((card) => card.dataset.spatialClusterExpanded === "true")).toBe(true);
    expect(cards[0]?.dataset.spatialPreviewed).toBe("true");
    expect(cards[1]?.dataset.spatialPreviewed).toBe("false");
    expect(
      cards[0]?.querySelector(".spatial-reader-semantic-card__details")
        ?.textContent,
    ).toContain("Roleassistant");
    expect(inspector?.hidden).toBe(true);
    expect(
      cards[1]?.style.getPropertyValue("--spatial-reader-expanded-x"),
    ).not.toBe("0px");
    cards[0]?.dispatchEvent(new MouseEvent("mouseleave"));
    expect(cards.every((card) => card.dataset.spatialClusterExpanded === "false")).toBe(true);
    expect(cards.every((card) => card.dataset.spatialPreviewed === "false")).toBe(true);
    cards[1]?.focus();
    expect(cards.every((card) => card.dataset.spatialClusterExpanded === "true")).toBe(true);
    expect(cards[1]?.dataset.spatialPreviewed).toBe("true");
    cards[1]?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(cards.every((card) => card.dataset.spatialClusterExpanded === "false")).toBe(true);
    expect(cards.every((card) => card.dataset.spatialPreviewed === "false")).toBe(true);
    expect(document.activeElement).toBe(cards[1]);
    cards[0]?.click();
    await flushMicrotasks();
    expect(navigateToTarget).toHaveBeenCalledOnce();
    expect(navigateToTarget).toHaveBeenCalledWith({
      sessionId: "session-related",
      messageBraneId: "brane-related",
      turnId: "turn-related",
    });

    const expandedComposerBounds = domRect(
      0,
      Math.max(0, cardBounds[0]!.top - 8),
      viewport.width,
      viewport.bottom - Math.max(0, cardBounds[0]!.top - 8),
    );
    mockRect(composerRoot, expandedComposerBounds);
    expect(resize.has(composerRoot)).toBe(true);
    resize.get(composerRoot)?.();
    await flushMicrotasks();
    const reflowedCards = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ];
    expect(reflowedCards).toHaveLength(0);

    setFreshness("degraded");
    expect(layer?.hidden).toBe(true);
    expect(
      container.querySelectorAll(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ).toHaveLength(0);
    expect(
      container.querySelector<HTMLButtonElement>(
        ".spatial-alternative__item",
      )?.disabled,
    ).toBe(true);
  });

  test("uses a non-overlapping semantic grid when the field and reader are split", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const { container, readerRoot, composerRoot, message } =
      await mountNeighborhoodSurface(neighborhoodWithTwoTargets());
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    const semanticFieldBounds = domRect(0, 0, 560, 720);
    const readerBounds = domRect(560, 0, 560, 720);
    mockRect(field, semanticFieldBounds);
    mockRect(readerRoot, readerBounds);
    mockRect(message, domRect(650, 180, 380, 120));
    mockRect(composerRoot, domRect(610, 540, 460, 140));

    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    const root = container.querySelector<HTMLElement>(".spatial-enhancement");
    const layer = container.querySelector<HTMLElement>(
      ".spatial-reader-semantic-layer",
    );
    const cards = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ];
    expect(root?.dataset.readerLayout).toBe("grid");
    expect(layer?.getAttribute("aria-label")).toBe("Semantic neighborhood");
    expect(layer?.style.gridTemplateColumns).toBe(
      "repeat(2, minmax(0, 1fr))",
    );
    expect(cards).toHaveLength(2);
    expect(cards.map((card) => card.style.gridColumn)).toEqual(["1", "2"]);
    expect(cards.every((card) => card.style.order === "")).toBe(true);
    expect(
      cards.map((card) =>
        card.querySelector(".spatial-reader-semantic-card__title")?.textContent
      ),
    ).toEqual(["Related answer", "Related question"]);
    expect(
      cards.every((card) =>
        card.style.left === "" &&
        card.style.top === "" &&
        card.style.width === "" &&
        card.style.height === ""
      ),
    ).toBe(true);
    expect(cards.map((card) => card.dataset.spatialClusterCount)).toEqual([
      "1",
      "1",
    ]);
    expect(cards.every((card) => card.dataset.spatialDepthBand === "near"))
      .toBe(true);

    mockRect(field, domRect(0, 0, 500, 720));
    mockRect(readerRoot, domRect(500, 0, 620, 720));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    expect(root?.dataset.readerLayout).toBe("grid");
    expect(layer?.style.gridTemplateColumns).toBe(
      "repeat(1, minmax(0, 1fr))",
    );
    expect(cards.map((card) => card.style.gridColumn)).toEqual(["1", "1"]);

    mockRect(field, domRect(0, 0, 1120, 720));
    mockRect(readerRoot, domRect(0, 0, 1120, 720));
    mockRect(message, domRect(360, 180, 400, 120));
    mockRect(composerRoot, domRect(300, 540, 520, 140));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    expect(root?.dataset.readerLayout).toBe("ambient");
    expect(cards.every((card) => card.style.order === "")).toBe(true);
  });

  test("keeps an old whole-conversation topic target visible after a recent acknowledgement", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const oldTopic = document.createElement("article");
    const recentAcknowledgement = document.createElement("article");
    const getItems = vi.fn((requiredSourceBraneIds: readonly string[] = []) => [
      ...(requiredSourceBraneIds.includes("brane-old-topic")
        ? [{
            id: "message-old-topic",
            braneId: "brane-old-topic",
            type: "agent.session.message",
            role: "user" as const,
            title: "Original topic",
            summary: "Discuss John von Neumann's work.",
            element: oldTopic,
          }]
        : []),
      {
        id: "message-recent-acknowledgement",
        braneId: "brane-recent-acknowledgement",
        type: "agent.session.message",
        role: "assistant" as const,
        title: "Recent response",
        summary: "You're welcome.",
        element: recentAcknowledgement,
      },
    ]);
    const { container, readerRoot, composerRoot } =
      await mountNeighborhoodSurface(
        wholeConversationNeighborhoodWithOldSource(),
        "brane-recent-acknowledgement",
        undefined,
        async () => ({ files: [], media: [] }),
        false,
        true,
        false,
        false,
        undefined,
        getItems,
      );
    readerRoot.append(oldTopic, recentAcknowledgement);
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    mockRect(field, domRect(0, 0, 560, 720));
    mockRect(readerRoot, domRect(560, 0, 560, 720));
    mockRect(oldTopic, domRect(650, -900, 380, 120));
    mockRect(recentAcknowledgement, domRect(650, 180, 380, 120));
    mockRect(composerRoot, domRect(610, 540, 460, 140));

    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    expect(getItems).toHaveBeenCalledWith(["brane-old-topic"]);
    const card = container.querySelector<HTMLElement>(
      '.spatial-reader-semantic-card[data-spatial-brane-id="brane-related-topic"]',
    );
    expect(card?.hidden).toBe(false);
    expect(card?.dataset.spatialAnchorId).toBe("brane-old-topic");
    expect(
      card?.querySelector(".spatial-reader-semantic-card__title")?.textContent,
    ).toBe("Earlier related discussion");
  });

  test("reveals a measured rank-ordered masonry wall one viewport at a time", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const targetIds = Array.from({ length: 20 }, (_, index) => `target-${index + 1}`);
    const { container, readerRoot, composerRoot, message } =
      await mountNeighborhoodSurface(neighborhoodWithRelatedTargets(targetIds));
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    const allCards = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card",
      ),
    ];
    allCards.forEach((card, index) => {
      Object.defineProperty(card, "scrollHeight", {
        configurable: true,
        value: index % 2 === 0 ? 120 : 220,
      });
    });
    mockRect(field, domRect(0, 0, 560, 720));
    mockRect(readerRoot, domRect(560, 0, 560, 720));
    mockRect(message, domRect(650, 180, 380, 120));
    mockRect(composerRoot, domRect(610, 540, 460, 140));

    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    const rankedTitles = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card .spatial-reader-semantic-card__title",
      ),
    ].map((title) => title.textContent);
    expect(rankedTitles).toEqual(
      Array.from({ length: 20 }, (_, index) => `Related ${index + 1}`),
    );
    const initiallyVisible = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ];
    expect(initiallyVisible.length).toBeGreaterThan(6);
    expect(initiallyVisible.length).toBeLessThan(20);
    expect(new Set(initiallyVisible.map((card) => card.style.gridRow)).size)
      .toBeGreaterThan(2);
    expect(initiallyVisible.some((card) => card.style.gridRow.endsWith("span 9")))
      .toBe(true);
    expect(initiallyVisible.some((card) => card.style.gridRow.endsWith("span 12")))
      .toBe(true);

    const focusedCard = initiallyVisible[0];
    if (focusedCard === undefined) throw new Error("Missing visible semantic card.");
    focusedCard.focus();
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();
    expect(document.activeElement).toBe(focusedCard);

    const count = container.querySelector<HTMLElement>(
      ".spatial-reader-semantic-count",
    );
    const more = container.querySelector<HTMLButtonElement>(
      ".spatial-reader-semantic-more",
    );
    if (more === null) throw new Error("Missing semantic disclosure control.");
    const tooltipBinding = bindUiTooltips(container, { enterDelayMs: 0 });
    disposables.push(tooltipBinding);
    expect(count?.getAttribute("role")).toBe("status");
    expect(count?.getAttribute("aria-live")).toBe("polite");
    expect(count?.textContent).toBe(
      `Showing ${initiallyVisible.length} of 20 loaded related objects`,
    );
    expect(more.textContent).toBe("Show more related objects");
    expect(more.getAttribute("aria-controls")).toBe(
      container.querySelector(".spatial-reader-semantic-layer")?.id,
    );
    more.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(more.hasAttribute("data-ui-tooltip")).toBe(false);
    expect(
      document.querySelector<HTMLElement>(`#${tooltipBinding.descriptionId}`)
        ?.getAttribute("aria-hidden"),
    ).toBe("true");
    more.click();
    await flushMicrotasks();

    const nextVisibleCount = container.querySelectorAll(
      ".spatial-reader-semantic-card:not([hidden])",
    ).length;
    expect(nextVisibleCount).toBeGreaterThan(initiallyVisible.length);
    expect(document.activeElement).toBe(more);

    const revealedCards = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ];
    mockRect(field, domRect(0, 0, 560, 300));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();
    expect(revealedCards.every((card) => !card.hidden)).toBe(true);
    expect(document.activeElement).toBe(more);

    for (
      let page = 0;
      page < 10 && more.getAttribute("aria-disabled") !== "true";
      page += 1
    ) {
      more.focus();
      more.click();
      await flushMicrotasks();
    }
    expect(more.hidden).toBe(false);
    expect(more.getAttribute("aria-disabled")).toBe("true");
    expect(more.textContent).toBe("All loaded related objects shown");
    expect(document.activeElement).toBe(more);
  });

  test("loads a continuation only after every currently loaded card is revealed", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
    const loadMore = vi.fn(async () => true);
    const { container, readerRoot, composerRoot, message } =
      await mountNeighborhoodSurface(
        pagedNeighborhoodWithRelatedTargets(
          Array.from({ length: 8 }, (_, index) => `target-${index + 1}`),
          "cursor-page-2",
        ),
        "brane-current",
        undefined,
        undefined,
        false,
        true,
        false,
        false,
        loadMore,
      );
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    mockRect(field, domRect(0, 0, 560, 360));
    mockRect(readerRoot, domRect(560, 0, 560, 360));
    mockRect(message, domRect(650, 180, 380, 120));
    mockRect(composerRoot, domRect(610, 300, 460, 60));

    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    const more = container.querySelector<HTMLButtonElement>(
      ".spatial-reader-semantic-more",
    );
    const count = container.querySelector<HTMLElement>(
      ".spatial-reader-semantic-count",
    );
    if (more === null) throw new Error("Missing semantic disclosure control.");
    const initiallyVisible = container.querySelectorAll(
      ".spatial-reader-semantic-card:not([hidden])",
    ).length;
    expect(initiallyVisible).toBeLessThan(8);
    expect(count?.textContent).toBe(
      `Showing ${initiallyVisible} of 8 loaded related objects; more available`,
    );
    expect(more.textContent).toBe("Show more related objects");
    expect(more.dataset.action).toBe("reveal");
    expect(more.getAttribute("aria-disabled")).toBe("false");

    more.click();
    await flushMicrotasks();
    expect(loadMore).not.toHaveBeenCalled();
    for (
      let reveal = 0;
      reveal < 8 && more.dataset.action === "reveal";
      reveal += 1
    ) {
      more.click();
      await flushMicrotasks();
    }
    expect(more.textContent).toBe("Load more related objects");
    expect(more.dataset.action).toBe("load");

    more.click();
    await flushMicrotasks();
    expect(loadMore).toHaveBeenCalledTimes(1);
    expect(more.textContent).toBe("Load more related objects");
  });

  test("leaves an empty split field blank without fabricating semantic cards", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const { container, readerRoot } = await mountNeighborhoodSurface(
      null,
      "brane-current",
      undefined,
      undefined,
      false,
      false,
    );
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    mockRect(field, domRect(0, 0, 560, 720));
    mockRect(readerRoot, domRect(560, 0, 560, 720));

    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    const root = container.querySelector<HTMLElement>(".spatial-enhancement");
    expect(root?.dataset.readerLayout).toBe("grid");
    expect(container.querySelector(".spatial-reader-semantic-empty")).toBeNull();
    expect(container.textContent).not.toContain("No related conversations yet.");
    expect(
      container.querySelector<HTMLElement>(".spatial-status")?.hidden,
    ).toBe(true);
    expect(
      container.querySelector<HTMLElement>(".spatial-status")?.textContent,
    ).toBe("");
    expect(
      container.querySelectorAll(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ).toHaveLength(0);
  });

  test("shows initial skeletons until an empty query settles, with no false warning", async () => {
    const { container, setFreshness } = await mountNeighborhoodSurface(null);
    const loading = container.querySelector<HTMLElement>(".spatial-semantic-loading")!;
    const status = container.querySelector<HTMLElement>(".spatial-status")!;
    setFreshness("refreshing");
    expect(loading.hidden).toBe(false);
    expect(loading.closest("[hidden]")).toBeNull();
    expect(loading.querySelectorAll('[aria-hidden="true"]')).toHaveLength(4);
    expect(status.hidden).toBe(true);
    setFreshness("unavailable");
    expect(loading.hidden).toBe(true);
    expect(status.hidden).toBe(true);
  });

  test("shows confirmed failures with the conversation notice and clears them during retry", async () => {
    const { container, setProblem, setFreshness, refreshSemanticNeighborhood } =
      await mountNeighborhoodSurface(null);
    const status = container.querySelector<HTMLElement>(".spatial-status")!;
    const loading = container.querySelector<HTMLElement>(".spatial-semantic-loading")!;
    setProblem("unavailable");
    expect(status.hidden).toBe(false);
    expect(status.querySelector(".agentic-notice--error[role=alert]")?.textContent)
      .toContain("Related conversations could not be checked.");
    expect(loading.hidden).toBe(true);
    const notice = status.firstElementChild;
    setProblem("unavailable");
    expect(status.firstElementChild).toBe(notice);
    status.querySelector<HTMLButtonElement>(".spatial-retrieval-retry")?.click();
    expect(refreshSemanticNeighborhood).toHaveBeenCalledTimes(1);
    setFreshness("refreshing");
    expect(status.hidden).toBe(true);
    expect(loading.hidden).toBe(false);
    setProblem(undefined);
    setFreshness("unavailable");
    expect(status.hidden).toBe(true);
    expect(loading.hidden).toBe(true);
  });

  test("explains a frozen index without offering an ineffective retry", async () => {
    const { container, setProblem, refreshSemanticNeighborhood } =
      await mountNeighborhoodSurface(null);
    const status = container.querySelector<HTMLElement>(".spatial-status")!;
    setProblem("indexing_needs_attention");
    expect(status.hidden).toBe(false);
    expect(status.textContent).toContain("Related items are unavailable.");
    expect(status.querySelector(".spatial-recovery-limitation[role=status]")?.textContent)
      .toContain("Check operational status for recovery options.");
    expect(status.querySelector(".agentic-notice--warning")).toBeNull();
    expect(status.querySelector(".spatial-retrieval-retry")).toBeNull();
    expect(refreshSemanticNeighborhood).not.toHaveBeenCalled();
    setProblem(undefined);
    expect(status.hidden).toBe(true);
  });

  test("keeps an empty conversation quiet even when a previous read failed", async () => {
    const { container, setProblem, setFreshness, surface } =
      await mountNeighborhoodSurface(null);
    surface.getSemanticFocus = () => undefined;
    setProblem("unavailable");
    expect(container.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(true);
    setFreshness("refreshing");
    expect(container.querySelector<HTMLElement>(".spatial-semantic-loading")?.hidden).toBe(true);
    expect(container.querySelector("[aria-busy=true]")).toBeNull();
  });

  test("keeps an empty neighborhood-projection failure visible", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});

    const { container } = await mountNeighborhoodSurface(
      emptyNeighborhood(),
      "brane-current",
      undefined,
      undefined,
      false,
      false,
      false,
      true,
    );

    const status = container.querySelector<HTMLElement>(".spatial-status");
    expect(status?.hidden).toBe(false);
    expect(status?.dataset.semanticState).toBe("unavailable");
    expect(status?.textContent).toContain(
      "The related-item view could not be displayed.",
    );
  });

  test("keeps an empty item-projection failure visible", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal("navigator", {});

    const { container } = await mountNeighborhoodSurface(
      emptyNeighborhood(),
      "brane-current",
      undefined,
      undefined,
      false,
      false,
      true,
    );

    await flushMicrotasks();
    const status = container.querySelector<HTMLElement>(".spatial-status");
    expect(status?.hidden).toBe(false);
    expect(status?.dataset.semanticState).toBe("unavailable");
    expect(status?.dataset.rendererState).toBe("accelerated");
    expect(status?.textContent).toContain("The related-item view could not be displayed.");
  });

  test("projects generic current and related conversation provenance", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => null,
    );
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => mediaQuery("(prefers-reduced-motion: reduce)", false)),
    );

    await mountNeighborhoodSurface(
      validNeighborhood(),
      "brane-current",
      undefined,
      undefined,
      true,
    );
    await flushMicrotasks();

    const projection = rendererTransitionState.projections.at(-1);
    expect(projection?.primary).toContainEqual(
      expect.objectContaining({
        id: "message-current",
        sourceId: "conversation:session-current",
        sourceTitle: "Current conversation",
        sourceKind: "conversation",
      }),
    );
    expect(projection?.satellites).toContainEqual(
      expect.objectContaining({
        id: "brane-related",
        sourceId: "conversation:session-related",
        sourceTitle: "Related answer",
        sourceKind: "conversation",
      }),
    );
  });

  test("keeps full spatial entry disabled while renderer capability is pending", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    let assertedPending = false;

    const { container } = await mountNeighborhoodSurface(
      validNeighborhood(),
      "brane-current",
      ({ container }) => {
        const mode = container.querySelector<HTMLButtonElement>(
          ".spatial-control--primary",
        );
        const loading = container.querySelector<HTMLElement>(
          ".spatial-renderer-loading",
        );
        const toolbar = container.querySelector<HTMLElement>(".spatial-toolbar");
        const status = container.querySelector<HTMLElement>(".spatial-status");
        expect(mode?.textContent).toBe("Checking spatial");
        expect(mode?.disabled).toBe(true);
        expect(mode?.getAttribute("aria-label")).toBe(
          "Semantic 3D spatial perspective",
        );
        expect(mode?.getAttribute("data-ui-tooltip")).toBe(
          "Semantic 3D spatial perspective",
        );
        expect(mode?.getAttribute("aria-description")).toContain(
          "Checking WebGL or WebGPU acceleration",
        );
        expect(mode?.hasAttribute("title")).toBe(false);
        expect(
          container.querySelector<HTMLElement>(".spatial-heading")?.textContent,
        ).toBe("Semantic 3D spatial perspective");
        expect(status?.dataset.rendererState).toBe("pending");
        expect(status?.hidden).toBe(true);
        expect(status?.textContent).toBe("");
        expect(toolbar?.getAttribute("aria-busy")).toBe("true");
        expect(loading?.hidden).toBe(false);
        expect(loading?.classList.contains("ui-loading-indicator--circular")).toBe(
          true,
        );
        expect(loading?.getAttribute("role")).toBe("status");
        expect(loading?.getAttribute("aria-live")).toBe("polite");
        expect(loading?.getAttribute("aria-atomic")).toBe("true");
        expect(
          loading
            ?.querySelector(".ui-loading-indicator__graphic")
            ?.getAttribute("aria-hidden"),
        ).toBe("true");
        expect(loading?.textContent).toBe(
          "Checking 3D spatial mode availability…",
        );
        expect(
          container.querySelector(".spatial-enhancement")?.classList.contains(
            "spatial-enhancement--full",
          ),
        ).toBe(false);
        assertedPending = true;
      },
    );

    expect(assertedPending).toBe(true);
    await flushMicrotasks();
    expect(
      container.querySelector<HTMLElement>(".spatial-renderer-loading")?.hidden,
    ).toBe(true);
    expect(
      container.querySelector<HTMLElement>(".spatial-toolbar")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("false");
  });

  test.each(["missing", "throwing"] as const)(
    "uses labeled DOM semantic cards when an accelerated renderer has a %s label context",
    async (failureMode) => {
      vi.stubGlobal("WebGLRenderingContext", class {});
      vi.spyOn(
        HTMLCanvasElement.prototype,
        "getContext",
      ).mockImplementation(() => {
        if (failureMode === "throwing") {
          throw new Error("2D canvas unavailable");
        }
        return null;
      });
      let frame = 0;
      vi.spyOn(window, "requestAnimationFrame").mockImplementation(
        (callback) => {
          const id = ++frame;
          queueMicrotask(() => callback(performance.now()));
          return id;
        },
      );
      vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

      const viewport = domRect(0, 0, 1000, 700);
      const messageBounds = domRect(300, 180, 400, 120);
      const composerBounds = domRect(250, 540, 500, 140);
      const actionBounds = domRect(780, 205, 80, 40);
      const contentColumnBounds = domRect(250, 0, 500, viewport.height);
      const {
        container,
        navigateToTarget,
        readerRoot,
        composerRoot,
      } = await mountNeighborhoodSurface(
        validNeighborhood(),
        "brane-current",
        ({ container, readerRoot, composerRoot, message }) => {
          const field = container.querySelector<HTMLElement>(".spatial-field");
          if (field === null) throw new Error("Spatial field was not mounted.");
          const sessionAction = document.createElement("button");
          sessionAction.textContent = "Refresh session";
          readerRoot.append(sessionAction);
          mockRect(field, viewport);
          mockRect(readerRoot, viewport);
          mockRect(message, messageBounds);
          mockRect(composerRoot, composerBounds);
          mockRect(sessionAction, actionBounds);
          vi.spyOn(
            HTMLCanvasElement.prototype,
            "getBoundingClientRect",
          ).mockImplementation(() => viewport);
        },
      );
      await flushMicrotasks();

      expect(container.querySelector(".spatial-three-canvas")).not.toBeNull();
      const status = container.querySelector<HTMLElement>(".spatial-status");
      expect(status?.dataset.rendererState).toBe("accelerated");
      expect(status?.hidden).toBe(true);
      expect(status?.textContent).toBe("");
      const mode = container.querySelector<HTMLButtonElement>(
        ".spatial-control--primary",
      );
      expect(mode?.textContent).toBe("Spatial unavailable");
      expect(mode?.disabled).toBe(true);
      expect(mode?.getAttribute("aria-label")).toBe(
        "Semantic 3D spatial perspective",
      );
      mode?.click();
      expect(
        container.querySelector(".spatial-enhancement")?.classList.contains(
          "spatial-enhancement--full",
        ),
      ).toBe(false);
      expect(readerRoot.hidden).toBe(false);
      expect(readerRoot.inert).not.toBe(true);
      expect(composerRoot.hidden).toBe(false);
      expect(composerRoot.inert).not.toBe(true);
      const fullSpatialControls = [
        ...container.querySelectorAll<HTMLButtonElement>(
          ".spatial-control:not(.spatial-control--primary)",
        ),
      ];
      expect(fullSpatialControls).toHaveLength(6);
      expect(fullSpatialControls.every((control) => control.hidden)).toBe(true);
      const cards = [
        ...container.querySelectorAll<HTMLElement>(
          ".spatial-reader-semantic-card:not([hidden])",
        ),
      ];
      expect(cards).toHaveLength(1);
      expect(
        cards[0]?.querySelector(".spatial-reader-semantic-card__title")
          ?.textContent,
      ).toBe("Related answer");
      expect(
        cards[0]?.querySelector(".spatial-reader-semantic-card__summary")
          ?.textContent,
      ).toBe("A prior conversation about John von Neumann.");
      const cardBounds = inlineCardRect(cards[0]!, viewport);
      expect(cards[0]?.getAttribute("aria-hidden")).toBeNull();
      expect(cards[0]?.querySelector<HTMLButtonElement>(".spatial-reader-semantic-card__open")?.tabIndex).toBe(0);
      expect(getComputedStyle(cards[0]!).pointerEvents).toBe("auto");
      expect(containsRect(viewport, cardBounds)).toBe(true);
      expect(intersectsRect(cardBounds, messageBounds)).toBe(false);
      expect(intersectsRect(cardBounds, composerBounds)).toBe(false);
      expect(intersectsRect(cardBounds, actionBounds)).toBe(false);
      expect(intersectsRect(cardBounds, contentColumnBounds)).toBe(false);
      cards[0]?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      await flushMicrotasks();
      expect(navigateToTarget).toHaveBeenCalledOnce();
      expect(
        container.querySelectorAll('[class^="spatial-reader-semantic-card"]'),
      ).not.toHaveLength(0);
    },
  );

  test("preserves Related focus ownership while refreshing quietly with skeleton cards", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    const { container, setFreshness } = await mountNeighborhoodSurface(
      neighborhoodWithTwoTargets(),
    );
    await flushMicrotasks();

    const summary = container.querySelector<HTMLElement>(
      ".spatial-alternative__summary",
    );
    const related = container.querySelector<HTMLButtonElement>(
      ".spatial-alternative__item",
    );
    const live = container.querySelector<HTMLElement>(".spatial-live");
    const root = container.querySelector<HTMLElement>(".spatial-enhancement");
    const status = container.querySelector<HTMLElement>(".spatial-status");
    const loading = container.querySelector<HTMLElement>(
      ".spatial-semantic-loading",
    );
    if (
      summary === null ||
      related === null ||
      live === null ||
      root === null ||
      status === null ||
      loading === null
    ) {
      throw new Error("Related accessibility controls were not mounted.");
    }
    expect(loading.hidden).toBe(true);
    related.focus();
    expect(document.activeElement).toBe(related);

    setFreshness("refreshing");
    await flushMicrotasks();
    expect(related.isConnected).toBe(true);
    expect(document.activeElement).toBe(summary);
    expect(related.disabled).toBe(true);
    expect(loading.hidden).toBe(false);
    expect(loading.querySelectorAll(".spatial-particle-skeleton")).toHaveLength(4);
    expect(loading.parentElement?.classList.contains("spatial-field")).toBe(true);
    expect(loading.getAttribute("role")).toBe("status");
    expect(loading.textContent).toBe("Loading related items…");
    expect(root.getAttribute("aria-busy")).toBe("true");
    expect(status.hidden).toBe(true);
    expect(live.textContent).toBe("");

    setFreshness("degraded");
    await flushMicrotasks();
    expect(related.isConnected).toBe(true);
    expect(document.activeElement).toBe(summary);
    expect(loading.hidden).toBe(true);
    expect(root.hasAttribute("aria-busy")).toBe(false);
    expect(status.hidden).toBe(true);
    expect(status.dataset.semanticState).toBe("degraded");
    expect(status.textContent).toBe("");
    expect(live.textContent).toBe("");
  });

  test("keeps a valid target navigable when its exact lineage is outside the reader primary window", async () => {
    const { container, navigateToTarget } = await mountNeighborhoodSurface(
      validNeighborhood(),
      "brane-version-skew",
    );

    expect(
      container.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
        .semanticProjectionState,
    ).toBe("current");
    expect(
      container.querySelector<HTMLDetailsElement>(".spatial-alternative")
        ?.hidden,
    ).toBe(false);
    expect(container.querySelectorAll(".spatial-alternative__item")).toHaveLength(
      1,
    );
    const related = container.querySelector<HTMLButtonElement>(
      'button[aria-label="Open related session: Related answer"]',
    );
    expect(related).not.toBeNull();
    related?.click();
    await flushMicrotasks();
    expect(navigateToTarget).toHaveBeenCalledWith({
      sessionId: "session-related",
      messageBraneId: "brane-related",
      turnId: "turn-related",
    });
  });

  test("routes a full-spatial brane selection to its exact navigation target", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => mediaQuery("(prefers-reduced-motion: reduce)", false)),
    );
    const { container, navigateToTarget } = await mountNeighborhoodSurface(
      validNeighborhood(),
    );
    await flushMicrotasks();

    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    if (mode === null) throw new Error("Spatial mode control was not mounted.");
    mode.click();
    const callbacks = rendererTransitionState.callbacks.at(-1);
    expect(callbacks).toBeDefined();
    callbacks?.onSatelliteHover?.("brane-related");
    const inspector = container.querySelector<HTMLElement>(
      ".spatial-inspector",
    );
    expect(inspector?.hidden).toBe(false);
    expect(inspector?.textContent).toContain("Semantic preview");
    expect(inspector?.textContent).toContain("Related answer");
    callbacks?.onSatelliteSelect?.({
      satelliteId: "brane-related",
      anchorId: "brane-current",
    });
    await flushMicrotasks();

    expect(navigateToTarget).toHaveBeenCalledOnce();
    expect(navigateToTarget).toHaveBeenCalledWith({
      sessionId: "session-related",
      messageBraneId: "brane-related",
      turnId: "turn-related",
    });
  });

  test("previews and clears a hovered current-conversation brane in full spatial mode", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => mediaQuery("(prefers-reduced-motion: reduce)", false)),
    );
    const firstMessage = document.createElement("article");
    const secondMessage = document.createElement("article");
    const { container } = await mountNeighborhoodSurface(
      focusOnlyNeighborhood(),
      "brane-current",
      undefined,
      async () => ({ files: [], media: [] }),
      false,
      true,
      false,
      false,
      undefined,
      () => [
        {
          id: "message-current",
          braneId: "brane-current",
          type: "agent.session.message",
          role: "user",
          title: "Current question",
          summary: "Tell me about John von Neumann.",
          element: firstMessage,
        },
        {
          id: "message-earlier",
          braneId: "brane-earlier",
          type: "agent.session.message",
          role: "assistant",
          title: "Earlier answer",
          summary: "A prior answer about John von Neumann.",
          element: secondMessage,
        },
      ],
    );
    await flushMicrotasks();

    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    if (mode === null) throw new Error("Spatial mode control was not mounted.");
    mode.click();
    const callbacks = rendererTransitionState.callbacks.at(-1);
    const inspector = container.querySelector<HTMLElement>(
      ".spatial-inspector",
    );
    expect(callbacks?.onPrimaryHover).toBeTypeOf("function");

    callbacks?.onPrimarySelect?.("message-current");
    expect(inspector?.hidden).toBe(false);
    expect(inspector?.textContent).toContain("Locked selection");
    expect(inspector?.textContent).toContain("Current question");

    callbacks?.onPrimaryHover?.("message-earlier");
    expect(inspector?.hidden).toBe(false);
    expect(inspector?.textContent).toContain("Preview");
    expect(inspector?.textContent).toContain("Earlier answer");

    callbacks?.onPrimaryHover?.(undefined);
    expect(inspector?.hidden).toBe(false);
    expect(inspector?.textContent).toContain("Locked selection");
    expect(inspector?.textContent).toContain("Current question");
  });

  test("opens a target-bearing current-conversation brane in the exact reader location", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => mediaQuery("(prefers-reduced-motion: reduce)", false)),
    );
    const { container, navigateToTarget } = await mountNeighborhoodSurface(
      focusOnlyNeighborhood(),
      "brane-current",
      undefined,
      async () => ({ files: [], media: [] }),
      true,
    );
    await flushMicrotasks();
    const root = container.querySelector<HTMLElement>(".spatial-enhancement");
    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    if (root === null || mode === null) {
      throw new Error("Spatial controls were not mounted.");
    }
    mode.click();
    const card = container.querySelector<HTMLButtonElement>(
      ".spatial-card:not(.spatial-source-card)",
    );
    if (card === null) throw new Error("Current message brane was not mounted.");

    card.click();
    await flushMicrotasks();

    expect(root.classList.contains("spatial-enhancement--full")).toBe(false);
    expect(navigateToTarget).toHaveBeenCalledOnce();
    expect(navigateToTarget).toHaveBeenCalledWith({
      sessionId: "session-current",
      messageBraneId: "brane-current",
      turnId: "turn-current",
    });
  });

  test.each(malformedNeighborhoods)(
    "fails closed on a %s projection",
    async (_label, mutate) => {
      const { container, navigateToTarget } = await mountNeighborhoodSurface(
        mutate(validNeighborhood()),
      );

      expect(
        container.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
          .semanticProjectionState,
      ).toBe("unavailable");
      expect(
        container.querySelector<HTMLDetailsElement>(".spatial-alternative")
          ?.hidden,
      ).toBe(true);
      expect(
        container.querySelectorAll(".spatial-alternative__item"),
      ).toHaveLength(0);
      expect(
        container.querySelectorAll(".spatial-reader-semantic-card"),
      ).toHaveLength(0);
      expect(navigateToTarget).not.toHaveBeenCalled();
    },
  );

  test("does not render semantic targets attributed to another provider plugin", async () => {
    let contribution: ExtensionContribution<AgenticSpatialSurfaceV3> | undefined;
    const module = createSpatialModule();
    const runtime = await module.activate({
      moduleId: "ai.branespace.shell.spatial",
      abortSignal: new AbortController().signal,
      extensions: {
        contribute(candidate) {
          contribution = candidate as ExtensionContribution<AgenticSpatialSurfaceV3>;
          return { dispose() {} };
        },
      },
      presentations: inertPresentations(),
      uiCommands: { register: () => ({ dispose() {} }) },
    } satisfies FrontendModuleContext);
    disposables.push(runtime);

    const readerRoot = document.createElement("main");
    const composerRoot = document.createElement("form");
    document.body.append(readerRoot, composerRoot);
    const navigateToTarget = vi.fn(async () => true);
    const surface: AgenticSpatialSurfaceV3 = {
      apiVersion: 3,
      viewId: "view-current",
      readerRoot,
      composerRoot,
      getItems: () => [],
      getSemanticNeighborhood: () => ({
        schemaId: SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
        state: "ready",
        focusSessionId: "session-current",
        focusTurnId: "turn-current",
        sourceWatermark: 42,
        providerId: SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
        providerPluginId: "ai.branespace.spatial.unexpected",
        providerCapabilityName: SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
        truncated: false,
        nodes: [
          {
            braneId: "brane-untrusted",
            sessionId: "session-untrusted",
            turnId: "turn-untrusted",
            role: "assistant",
            title: "Untrusted related answer",
            summary: "This target must not reach the Shell presentation.",
            createdAt: "2026-08-23T11:00:00.000Z",
            sourceEventSequence: 21,
            isFocus: false,
          },
        ],
        edges: [],
      }),
      getSemanticNeighborhoodFreshness: () => "current",
      resolveMessagePresentation: async () => ({ files: [], media: [] }),
      navigateToTarget,
      subscribe: () => ({ dispose() {} }),
    };
    const container = document.createElement("div");
    document.body.append(container);
    if (contribution === undefined) {
      throw new Error("Spatial contribution was not registered.");
    }
    const mounted = await contribution.mount(container, {
      moduleId: "ai.branespace.shell.spatial",
      viewId: "view-current",
      outletInstanceId: "outlet-spatial",
      abortSignal: new AbortController().signal,
      getSnapshot: () => surface,
    });
    if (mounted !== undefined) disposables.push(mounted);

    expect(
      container.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
        .semanticProjectionState,
    ).toBe("unavailable");
    expect(
      container.querySelector<HTMLDetailsElement>(".spatial-alternative")
        ?.hidden,
    ).toBe(true);
    expect(container.querySelectorAll(".spatial-alternative__item")).toHaveLength(
      0,
    );
    expect(container.querySelector(".spatial-status")?.textContent).toContain(
      "The related-item view could not be displayed.",
    );
    expect(navigateToTarget).not.toHaveBeenCalled();
  });

  test("captures reader geometry before expanding and resizes before spatial mode starts", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => mediaQuery("(prefers-reduced-motion: reduce)", false)),
    );
    const { container } = await mountNeighborhoodSurface(
      focusOnlyNeighborhood(),
    );
    await flushMicrotasks();
    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    if (mode === null) throw new Error("Spatial mode control was not mounted.");
    expect(mode.disabled).toBe(false);
    rendererTransitionState.calls.length = 0;

    mode.click();

    expect(rendererTransitionState.calls.slice(0, 3)).toEqual([
      { operation: "capture", full: false },
      { operation: "resize", full: true },
      { operation: "set-mode", full: true, mode: "sphere" },
    ]);
  });

  test("clears a keyboard-selected source before Escape exits spatial mode", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    let frame = 0;
    vi.stubGlobal(
      "requestAnimationFrame",
      vi.fn((callback: FrameRequestCallback) => {
        const id = ++frame;
        queueMicrotask(() => callback(performance.now()));
        return id;
      }),
    );
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => mediaQuery("(prefers-reduced-motion: reduce)", false)),
    );
    const { container } = await mountNeighborhoodSurface(
      focusOnlyNeighborhood(),
    );
    await flushMicrotasks();
    const root = container.querySelector<HTMLElement>(".spatial-enhancement");
    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    if (root === null || mode === null) {
      throw new Error("Spatial source controls were not mounted.");
    }

    mode.click();
    const source = await vi.waitFor(() => {
      const candidate = container.querySelector<HTMLButtonElement>(
        ".spatial-source-card",
      );
      if (candidate === null) throw new Error("Spatial source is pending.");
      return candidate;
    });
    source.focus();
    source.click();
    expect(source.getAttribute("aria-pressed")).toBe("true");
    expect(root.classList.contains("spatial-enhancement--full")).toBe(true);

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(source.getAttribute("aria-pressed")).toBe("false");
    expect(root.classList.contains("spatial-enhancement--full")).toBe(true);

    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(root.classList.contains("spatial-enhancement--full")).toBe(false);
  });

  test("returns focus to the spatial control when a primary card is removed", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    let frame = 0;
    vi.stubGlobal(
      "requestAnimationFrame",
      vi.fn((callback: FrameRequestCallback) => {
        const id = ++frame;
        queueMicrotask(() => callback(performance.now()));
        return id;
      }),
    );
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => mediaQuery("(prefers-reduced-motion: reduce)", false)),
    );
    const projectedElement = document.createElement("article");
    let includePrimary = true;
    const getItems: AgenticSpatialSurfaceV3["getItems"] = () =>
      includePrimary
        ? [{
            id: "message-current",
            braneId: "brane-current",
            type: "agent.session.message",
            role: "user",
            title: "Current question",
            summary: "Tell me about John von Neumann.",
            element: projectedElement,
          }]
        : [];
    const { container, setFreshness } = await mountNeighborhoodSurface(
      focusOnlyNeighborhood(),
      "brane-current",
      undefined,
      async () => ({ files: [], media: [] }),
      false,
      true,
      false,
      false,
      undefined,
      getItems,
    );
    await flushMicrotasks();
    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    if (mode === null) throw new Error("Spatial mode control was not mounted.");
    mode.click();
    const card = await vi.waitFor(() => {
      const candidate = container.querySelector<HTMLButtonElement>(
        ".spatial-card:not(.spatial-source-card)",
      );
      if (candidate === null) throw new Error("Primary spatial card is pending.");
      return candidate;
    });
    card.focus();
    expect(document.activeElement).toBe(card);

    includePrimary = false;
    setFreshness("current");
    await flushMicrotasks();

    expect(card.isConnected).toBe(false);
    expect(document.activeElement).toBe(mode);
  });

  test("shows message details only while the full spatial scene is active", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => mediaQuery("(prefers-reduced-motion: reduce)", false)),
    );
    const { container } = await mountNeighborhoodSurface(
      focusOnlyNeighborhood(),
    );
    await flushMicrotasks();

    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    const card = container.querySelector<HTMLButtonElement>(".spatial-card");
    const inspector = container.querySelector<HTMLElement>(
      ".spatial-inspector",
    );
    if (mode === null || card === null || inspector === null) {
      throw new Error("Spatial detail controls were not mounted.");
    }

    card.dispatchEvent(new MouseEvent("mouseenter"));
    expect(inspector.hidden).toBe(true);
    expect(inspector.textContent).toBe("");

    mode.click();
    expect(inspector.hidden).toBe(false);
    expect(inspector.textContent).toContain("Preview");
    card.click();
    expect(inspector.hidden).toBe(false);
    expect(inspector.textContent).toContain("Locked selection");
    expect(inspector.textContent).toContain("Current question");

    mode.click();
    expect(inspector.hidden).toBe(true);
    expect(inspector.textContent).toBe("");

    mode.click();
    expect(inspector.hidden).toBe(false);
    expect(inspector.textContent).toContain("Locked selection");
  });

  test("forces the linear reader when reduced motion is requested and never auto-reenters", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    const motion = mutableMediaQuery(true);
    vi.stubGlobal("matchMedia", vi.fn(() => motion.query));
    const { container, readerRoot, composerRoot } =
      await mountNeighborhoodSurface(focusOnlyNeighborhood());
    await flushMicrotasks();

    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    const root = container.querySelector<HTMLElement>(".spatial-enhancement");
    if (mode === null || root === null) {
      throw new Error("Spatial mode controls were not mounted.");
    }
    expect(mode.disabled).toBe(true);
    expect(mode.textContent).toBe("Spatial unavailable");
    expect(mode.getAttribute("aria-label")).toBe(
      "Semantic 3D spatial perspective",
    );
    mode.click();
    expect(root.classList.contains("spatial-enhancement--full")).toBe(false);

    motion.setMatches(false);
    expect(mode.disabled).toBe(false);
    expect(mode.textContent).toBe("Enter spatial");
    expect(root.classList.contains("spatial-enhancement--full")).toBe(false);

    const composerControl = document.createElement("textarea");
    composerRoot.append(composerControl);
    composerControl.focus();
    mode.click();
    await flushMicrotasks();
    expect(root.classList.contains("spatial-enhancement--full")).toBe(true);
    expect(readerRoot.hidden).toBe(true);
    expect(composerRoot.hidden).toBe(true);

    motion.setMatches(true);
    await flushMicrotasks();
    expect(root.classList.contains("spatial-enhancement--full")).toBe(false);
    expect(readerRoot.hidden).toBe(false);
    expect(readerRoot.inert).not.toBe(true);
    expect(composerRoot.hidden).toBe(false);
    expect(composerRoot.inert).not.toBe(true);
    expect(document.activeElement).toBe(composerControl);
    expect(mode.disabled).toBe(true);
    expect(mode.getAttribute("aria-pressed")).toBe("false");

    motion.setMatches(false);
    await flushMicrotasks();
    expect(mode.disabled).toBe(false);
    expect(mode.textContent).toBe("Enter spatial");
    expect(root.classList.contains("spatial-enhancement--full")).toBe(false);
    expect(document.activeElement).toBe(composerControl);
  });

  test("falls back once and restores composer focus after WebGL context loss", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    const motion = mutableMediaQuery(false);
    vi.stubGlobal("matchMedia", vi.fn(() => motion.query));
    const { container, readerRoot, composerRoot } =
      await mountNeighborhoodSurface(focusOnlyNeighborhood());
    await flushMicrotasks();

    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    const root = container.querySelector<HTMLElement>(".spatial-enhancement");
    const canvas = container.querySelector<HTMLCanvasElement>(
      ".spatial-three-canvas",
    );
    if (mode === null || root === null || canvas === null) {
      throw new Error("Accelerated Spatial controls were not mounted.");
    }
    const composerControl = document.createElement("textarea");
    composerRoot.append(composerControl);
    composerControl.focus();
    mode.click();
    await flushMicrotasks();
    expect(root.classList.contains("spatial-enhancement--full")).toBe(true);

    const loss = new Event("webglcontextlost", { cancelable: true });
    expect(canvas.dispatchEvent(loss)).toBe(false);
    await flushMicrotasks();
    expect(loss.defaultPrevented).toBe(true);
    expect(root.classList.contains("spatial-enhancement--full")).toBe(false);
    expect(readerRoot.hidden).toBe(false);
    expect(readerRoot.inert).not.toBe(true);
    expect(composerRoot.hidden).toBe(false);
    expect(composerRoot.inert).not.toBe(true);
    expect(document.activeElement).toBe(composerControl);
    expect(mode.disabled).toBe(true);
    expect(mode.textContent).toBe("Spatial unavailable");
    expect(canvas.isConnected).toBe(false);

    canvas.dispatchEvent(new Event("webglcontextrestored"));
    await flushMicrotasks();
    expect(root.classList.contains("spatial-enhancement--full")).toBe(false);
    expect(mode.disabled).toBe(true);
  });
});

function validNeighborhood(): SpatialSemanticNeighborhood {
  return {
    schemaId: SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
    state: "ready",
    focusSessionId: "session-current",
    focusTurnId: "turn-current",
    sourceWatermark: 42,
    providerId: SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
    providerPluginId: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
    providerCapabilityName: SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
    truncated: false,
    nodes: [
      {
        braneId: "brane-current",
        sessionId: "session-current",
        turnId: "turn-current",
        role: "user",
        title: "Current question",
        summary: "Tell me about John von Neumann.",
        createdAt: "2026-08-24T11:59:00.000Z",
        sourceEventSequence: 40,
        isFocus: true,
      },
      {
        braneId: "brane-related",
        sessionId: "session-related",
        turnId: "turn-related",
        role: "assistant",
        title: "Related answer",
        summary: "A prior conversation about John von Neumann.",
        createdAt: "2026-08-23T11:00:00.000Z",
        sourceEventSequence: 21,
        isFocus: false,
      },
    ],
    edges: [
      {
        sourceBraneId: "brane-current",
        targetBraneId: "brane-related",
        kind: "semantic_similarity",
        score: 0.91,
        rank: 1,
      },
    ],
  };
}

function neighborhoodWithTwoTargets(): SpatialSemanticNeighborhood {
  const base = validNeighborhood();
  return {
    ...base,
    nodes: [
      ...base.nodes,
      {
        braneId: "brane-related-question",
        sessionId: "session-related-question",
        turnId: "turn-related-question",
        role: "user",
        title: "Related question",
        summary: "A second prior conversation about John von Neumann.",
        createdAt: "2026-08-22T10:00:00.000Z",
        sourceEventSequence: 18,
        isFocus: false,
      },
    ],
    edges: [
      ...base.edges,
      {
        sourceBraneId: "brane-current",
        targetBraneId: "brane-related-question",
        kind: "semantic_similarity",
        score: 0.87,
        rank: 2,
      },
    ],
  };
}

function focusOnlyNeighborhood(): SpatialSemanticNeighborhood {
  const base = validNeighborhood();
  return {
    ...base,
    nodes: [base.nodes[0]!],
    edges: [],
  };
}

function emptyNeighborhood(): SpatialSemanticNeighborhood {
  const base = validNeighborhood();
  return {
    ...base,
    state: "empty",
    nodes: [],
    edges: [],
  };
}

function neighborhoodWithRelatedTargets(
  targetIds: readonly string[],
): SpatialSemanticNeighborhood {
  const base = validNeighborhood();
  const focus = base.nodes[0]!;
  const related = targetIds.map((targetId, index) => ({
    braneId: `brane-${targetId}`,
    sessionId: `session-${targetId}`,
    turnId: `turn-${targetId}`,
    role: "assistant" as const,
    title: `Related ${index + 1}`,
    summary: `Bounded media target ${index + 1}.`,
    createdAt: "2026-08-23T11:00:00.000Z",
    sourceEventSequence: 100 + index,
    isFocus: false,
  }));
  return {
    ...base,
    nodes: [focus, ...related],
    edges: related.map((node, index) => ({
      sourceBraneId: focus.braneId,
      targetBraneId: node.braneId,
      kind: "semantic_similarity" as const,
      score: 0.99 - index * 0.01,
      rank: index + 1,
    })),
  };
}

function pagedNeighborhoodWithRelatedTargets(
  targetIds: readonly string[],
  nextCursor: string | null,
): SpatialSemanticNeighborhood {
  const legacy = neighborhoodWithRelatedTargets(targetIds);
  if (legacy.schemaId !== SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID) {
    throw new Error("Expected the v1 neighborhood fixture.");
  }
  return {
    schemaId: SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
    state: legacy.state,
    focusSessionId: legacy.focusSessionId,
    focusTurnId: legacy.focusTurnId,
    sourceWatermark: legacy.sourceWatermark,
    conversationWatermark: legacy.sourceWatermark,
    providerId: SPATIAL_LOCAL_LEXICAL_V2_PROVIDER_ID,
    providerPluginId: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
    providerCapabilityName: "relevance.query",
    candidateSnapshotTruncated: false,
    nextCursor,
    nodes: legacy.nodes,
    edges: legacy.edges,
  };
}

function wholeConversationNeighborhoodWithOldSource(): SpatialSemanticNeighborhood {
  return {
    schemaId: SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
    state: "ready",
    focusSessionId: "session-current",
    focusTurnId: null,
    sourceWatermark: 84,
    conversationWatermark: 84,
    providerId: SPATIAL_LOCAL_LEXICAL_V2_PROVIDER_ID,
    providerPluginId: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
    providerCapabilityName: "relevance.query",
    candidateSnapshotTruncated: false,
    nextCursor: null,
    nodes: [
      {
        braneId: "brane-old-topic",
        sessionId: "session-current",
        turnId: "turn-old-topic",
        role: "user",
        title: "Original topic",
        summary: "Discuss John von Neumann's work.",
        createdAt: "2026-08-20T10:00:00.000Z",
        sourceEventSequence: 4,
        isFocus: true,
      },
      {
        braneId: "brane-recent-acknowledgement",
        sessionId: "session-current",
        turnId: "turn-recent-acknowledgement",
        role: "assistant",
        title: "Recent response",
        summary: "You're welcome.",
        createdAt: "2026-08-24T12:00:00.000Z",
        sourceEventSequence: 84,
        isFocus: true,
      },
      {
        braneId: "brane-related-topic",
        sessionId: "session-related",
        turnId: "turn-related-topic",
        role: "assistant",
        title: "Earlier related discussion",
        summary: "A prior discussion about John von Neumann.",
        createdAt: "2026-08-19T11:00:00.000Z",
        sourceEventSequence: 2,
        isFocus: false,
      },
    ],
    edges: [{
      sourceBraneId: "brane-old-topic",
      targetBraneId: "brane-related-topic",
      kind: "semantic_similarity",
      score: 0.94,
      rank: 1,
    }],
  };
}

async function mountNeighborhoodSurface(
  neighborhood: SpatialSemanticNeighborhood | null,
  primaryBraneId = "brane-current",
  onMountedSync?: (roots: {
    container: HTMLDivElement;
    readerRoot: HTMLElement;
    composerRoot: HTMLFormElement;
    message: HTMLElement;
  }) => void,
  resolveMessagePresentation: AgenticSpatialSurfaceV3["resolveMessagePresentation"] =
    async () => ({ files: [], media: [] }),
  includeCurrentTarget = false,
  includePrimaryItem = true,
  failItemProjection = false,
  failNeighborhoodProjection = false,
  loadMoreSemanticNeighborhood?: AgenticSpatialSurfaceV3["loadMoreSemanticNeighborhood"],
  getItemsOverride?: AgenticSpatialSurfaceV3["getItems"],
): Promise<{
  container: HTMLDivElement;
  navigateToTarget: ReturnType<typeof vi.fn>;
  refreshSemanticNeighborhood: ReturnType<typeof vi.fn>;
  surface: AgenticSpatialSurfaceV3;
  readerRoot: HTMLElement;
  composerRoot: HTMLFormElement;
  message: HTMLElement;
  setFreshness(value: SpatialSemanticNeighborhoodFreshness): void;
  setNeighborhood(value: SpatialSemanticNeighborhood): void;
  setProblem(value: "unavailable" | "permission_needed" | "indexing_needs_attention" | undefined): void;
  disposeSpatial(): Promise<void>;
}> {
  let contribution: ExtensionContribution<AgenticSpatialSurfaceV3> | undefined;
  let problem: "unavailable" | "permission_needed" | "indexing_needs_attention" | undefined;
  const module = createSpatialModule();
  const runtime = await module.activate({
    moduleId: "ai.branespace.shell.spatial",
    abortSignal: new AbortController().signal,
    extensions: {
      contribute(candidate) {
        contribution = candidate as ExtensionContribution<AgenticSpatialSurfaceV3>;
        return { dispose() {} };
      },
    },
    presentations: inertPresentations(),
    uiCommands: { register: () => ({ dispose() {} }) },
  } satisfies FrontendModuleContext);
  disposables.push(runtime);

  const readerRoot = document.createElement("main");
  const composerRoot = document.createElement("form");
  const message = document.createElement("article");
  readerRoot.append(message);
  document.body.append(readerRoot, composerRoot);
  const navigateToTarget = vi.fn(async () => true);
  const refreshSemanticNeighborhood = vi.fn();
  let currentNeighborhood = neighborhood;
  let freshness: SpatialSemanticNeighborhoodFreshness =
    neighborhood === null ? "unavailable" : "current";
  let notifyChange: (() => void) | undefined;
  const surface: AgenticSpatialSurfaceV3 = {
    apiVersion: 3,
    viewId: "view-current",
    readerRoot,
    composerRoot,
    getItems: (requiredSourceBraneIds) => {
      if (failItemProjection) {
        throw new Error("Item projection unavailable.");
      }
      if (getItemsOverride !== undefined) {
        return getItemsOverride(requiredSourceBraneIds);
      }
      return includePrimaryItem
        ? [
            {
              id: "message-current",
              braneId: primaryBraneId,
              type: "agent.session.message",
              role: "user",
              title: "Current question",
              summary: "Tell me about John von Neumann.",
              ...(includeCurrentTarget
                ? {
                    sourceRevision: 1,
                    target: {
                      sessionId:
                        neighborhood?.focusSessionId ?? "session-current",
                      turnId: neighborhood?.focusTurnId ?? "turn-current",
                      messageBraneId: primaryBraneId,
                    },
                  }
                : {}),
              element: message,
            },
          ]
        : [];
    },
    getSemanticNeighborhood: () => {
      if (failNeighborhoodProjection) {
        throw new Error("Neighborhood projection unavailable.");
      }
      return currentNeighborhood;
    },
    getSemanticNeighborhoodFreshness: () =>
      failNeighborhoodProjection ? "unavailable" : freshness,
    getSemanticNeighborhoodProblem: () => problem,
    refreshSemanticNeighborhood,
    ...(loadMoreSemanticNeighborhood === undefined
      ? {}
      : { loadMoreSemanticNeighborhood }),
    resolveMessagePresentation,
    navigateToTarget,
    subscribe(listener) {
      notifyChange = listener;
      return { dispose() {} };
    },
  };
  const container = document.createElement("div");
  document.body.append(container);
  if (contribution === undefined) {
    throw new Error("Spatial contribution was not registered.");
  }
  const mountedResult = contribution.mount(container, {
    moduleId: "ai.branespace.shell.spatial",
    viewId: "view-current",
    outletInstanceId: "outlet-spatial",
    abortSignal: new AbortController().signal,
    getSnapshot: () => surface,
  });
  onMountedSync?.({ container, readerRoot, composerRoot, message });
  const mounted = await mountedResult;
  if (mounted !== undefined) disposables.push(mounted);
  return {
    container,
    navigateToTarget,
    refreshSemanticNeighborhood,
    surface,
    readerRoot,
    composerRoot,
    message,
    setFreshness(value) {
      freshness = value;
      notifyChange?.();
    },
    setNeighborhood(value) {
      currentNeighborhood = value;
      notifyChange?.();
    },
    setProblem(value) {
      problem = value;
      notifyChange?.();
    },
    async disposeSpatial() {
      await mounted?.dispose();
    },
  };
}

function sizedRasterMedia(
  versionId: string,
  contentSizeBytes = 3,
): SpatialSemanticMedia {
  const content = new Blob(["png"], { type: "image/png" });
  Object.defineProperty(content, "size", {
    configurable: true,
    value: contentSizeBytes,
  });
  return {
    versionId,
    displayName: `${versionId}.png`,
    mediaType: content.type,
    contentSizeBytes,
    content,
  };
}

function spatialFileDescriptor(media: SpatialSemanticMedia): {
  readonly versionId: string;
  readonly displayName: string;
  readonly mediaType: string;
} {
  return {
    versionId: media.versionId,
    displayName: media.displayName,
    mediaType: media.mediaType,
  };
}

function fakeCanvasContext(): Partial<CanvasRenderingContext2D> {
  return {
    beginPath: vi.fn(),
    clip: vi.fn(),
    clearRect: vi.fn(),
    closePath: vi.fn(),
    drawImage: vi.fn(),
    fill: vi.fn(),
    fillText: vi.fn(),
    lineTo: vi.fn(),
    measureText: vi.fn((value: string) =>
      ({ width: value.length * 12 }) as TextMetrics
    ),
    moveTo: vi.fn(),
    quadraticCurveTo: vi.fn(),
    restore: vi.fn(),
    save: vi.fn(),
    stroke: vi.fn(),
  };
}

function installSpatialRasterPipeline(
  prefix: string,
  source: { readonly width: number; readonly height: number },
  thumbnail: { readonly width: number; readonly height: number },
): {
  readonly createdUrls: string[];
  readonly encodedSizes: Array<readonly [number, number]>;
  readonly revokeObjectUrl: ReturnType<typeof vi.spyOn>;
  readonly toBlob: ReturnType<typeof vi.spyOn>;
} {
  const createdUrls: string[] = [];
  let sourceSequence = 0;
  let thumbnailSequence = 0;
  vi.spyOn(URL, "createObjectURL").mockImplementation((content) => {
    const url = content instanceof Blob && content.type === "image/webp"
      ? `blob:${prefix}-thumbnail-${++thumbnailSequence}`
      : `blob:${prefix}-source-${++sourceSequence}`;
    createdUrls.push(url);
    return url;
  });
  const revokeObjectUrl = vi
    .spyOn(URL, "revokeObjectURL")
    .mockImplementation(() => {});
  vi.spyOn(
    HTMLImageElement.prototype,
    "naturalWidth",
    "get",
  ).mockImplementation(function (this: HTMLImageElement) {
    return this.src.includes(`blob:${prefix}-thumbnail-`)
      ? thumbnail.width
      : source.width;
  });
  vi.spyOn(
    HTMLImageElement.prototype,
    "naturalHeight",
    "get",
  ).mockImplementation(function (this: HTMLImageElement) {
    return this.src.includes(`blob:${prefix}-thumbnail-`)
      ? thumbnail.height
      : source.height;
  });
  Object.defineProperty(HTMLImageElement.prototype, "decode", {
    configurable: true,
    value: vi.fn(async () => {}),
  });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    drawImage: vi.fn(),
  } as unknown as CanvasRenderingContext2D);
  const encodedSizes: Array<readonly [number, number]> = [];
  const toBlob = vi
    .spyOn(HTMLCanvasElement.prototype, "toBlob")
    .mockImplementation(function (
      this: HTMLCanvasElement,
      callback: BlobCallback,
    ) {
      encodedSizes.push([this.width, this.height]);
      callback(new Blob(["thumb"], { type: "image/webp" }));
    });
  return { createdUrls, encodedSizes, revokeObjectUrl, toBlob };
}

async function flushMicrotasks(): Promise<void> {
  for (let attempt = 0; attempt < 8; attempt += 1) {
    await Promise.resolve();
  }
}

function mediaQuery(query: string, matches: boolean): MediaQueryList {
  return {
    media: query,
    matches,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(() => true),
  };
}

function mutableMediaQuery(initialMatches: boolean): {
  readonly query: MediaQueryList;
  setMatches(matches: boolean): void;
} {
  const listeners = new Set<EventListenerOrEventListenerObject>();
  let matches = initialMatches;
  const query = {
    media: "(prefers-reduced-motion: reduce)",
    get matches() {
      return matches;
    },
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(
      (_type: string, listener: EventListenerOrEventListenerObject) => {
        listeners.add(listener);
      },
    ),
    removeEventListener: vi.fn(
      (_type: string, listener: EventListenerOrEventListenerObject) => {
        listeners.delete(listener);
      },
    ),
    dispatchEvent: vi.fn((event: Event) => {
      for (const listener of listeners) {
        if (typeof listener === "function") listener(event);
        else listener.handleEvent(event);
      }
      return !event.defaultPrevented;
    }),
  } as unknown as MediaQueryList;
  return {
    query,
    setMatches(nextMatches) {
      matches = nextMatches;
      query.dispatchEvent(new Event("change"));
    },
  };
}

function inertPresentations(): FrontendModuleContext["presentations"] {
  return {
    register: () => ({ dispose() {} }),
    decorate: () => ({ dispose() {} }),
  };
}

function domRect(
  left: number,
  top: number,
  width: number,
  height: number,
): DOMRect {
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

function mockRect(element: Element, value: DOMRect): void {
  element.getBoundingClientRect = () => value;
}

function installResizeObserver(): Map<Element, () => void> {
  const triggers = new Map<Element, () => void>();
  class TestResizeObserver implements ResizeObserver {
    constructor(private readonly callback: ResizeObserverCallback) {}

    observe(target: Element): void {
      triggers.set(target, () => this.callback([], this));
    }

    unobserve(target: Element): void {
      triggers.delete(target);
    }

    disconnect(): void {
      triggers.clear();
    }
  }
  vi.stubGlobal("ResizeObserver", TestResizeObserver);
  return triggers;
}

function inlineCardRect(card: HTMLElement, viewport: DOMRect): DOMRect {
  return domRect(
    viewport.left + Number.parseFloat(card.style.left),
    viewport.top + Number.parseFloat(card.style.top),
    Number.parseFloat(card.style.width),
    Number.parseFloat(card.style.height),
  );
}

function containsRect(outer: DOMRect, inner: DOMRect): boolean {
  return inner.left >= outer.left &&
    inner.top >= outer.top &&
    inner.right <= outer.right &&
    inner.bottom <= outer.bottom;
}

function intersectsRect(left: DOMRect, right: DOMRect): boolean {
  return left.left < right.right &&
    left.right > right.left &&
    left.top < right.bottom &&
    left.bottom > right.top;
}

function overlapRatio(left: DOMRect, right: DOMRect): number {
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
