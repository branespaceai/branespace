import { afterEach, beforeEach, vi } from "vitest";

import type { SpatialRendererCallbacks, SpatialRendererProjection } from "../scene/renderer/host/contracts";

const rendererTransitionState = vi.hoisted(() => ({
  calls: [] as Array<{
    readonly operation: "capture" | "resize" | "set-mode";
    readonly full: boolean;
    readonly mode?: string;
  }>,
  callbacks: [] as SpatialRendererCallbacks[],
  projections: [] as SpatialRendererProjection[],
  clearFocus: vi.fn<(memberOnly?: boolean) => void>(),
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

vi.mock("../scene/renderer/host/threeRenderer", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../scene/renderer/host/threeRenderer")>();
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
        clearFocus(memberOnly?: boolean) {
          rendererTransitionState.clearFocus(memberOnly);
          return renderer.clearFocus(memberOnly);
        },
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

import type { Disposable, ExtensionContribution, FrontendModuleContext } from "../../../composition/contracts";

import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_LOCAL_LEXICAL_V2_PROVIDER_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
  type AgenticSpatialSurfaceV3,
  type SpatialSemanticMedia,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
} from "../../../contracts/relevance/spatial";

import { createSpatialModule } from "./module";
import type { SpatialModuleOptions } from "./options";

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
  options: SpatialModuleOptions = {},
): Promise<{
  container: HTMLDivElement;
  navigateToTarget: ReturnType<typeof vi.fn>;
  refreshSemanticNeighborhood: ReturnType<typeof vi.fn>;
  onOpenOperationalStatus: ReturnType<typeof vi.fn>;
  onOpenIndexing: ReturnType<typeof vi.fn>;
  onOpenRelevancePermissions: ReturnType<typeof vi.fn>;
  surface: AgenticSpatialSurfaceV3;
  readerRoot: HTMLElement;
  composerRoot: HTMLFormElement;
  message: HTMLElement;
  setFreshness(value: SpatialSemanticNeighborhoodFreshness): void;
  setNeighborhood(value: SpatialSemanticNeighborhood | null): void;
  setProblem(value: "unavailable" | "permission_needed" | "indexing_needs_attention" | undefined): void;
  disposeSpatial(): Promise<void>;
}> {
  let contribution: ExtensionContribution<AgenticSpatialSurfaceV3> | undefined;
  let problem: "unavailable" | "permission_needed" | "indexing_needs_attention" | undefined;
  const onOpenOperationalStatus = vi.fn();
  const onOpenIndexing = vi.fn();
  const onOpenRelevancePermissions = vi.fn();
  const module = createSpatialModule({ onOpenOperationalStatus, onOpenIndexing, onOpenRelevancePermissions, ...options });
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
    isActive: () => true,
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
    onOpenOperationalStatus,
    onOpenIndexing,
    onOpenRelevancePermissions,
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

export function setupSpatialSurfaceFixtures(): void {
  beforeEach(() => {
    const setProperty = CSSStyleDeclaration.prototype.setProperty;
    // Kobalte's unregistered thumb briefly writes an invalid length. Real
    // browsers ignore it; jsdom 29's CSS parser throws instead.
    vi.spyOn(CSSStyleDeclaration.prototype, "setProperty").mockImplementation(function (
      this: CSSStyleDeclaration, property, value, priority,
    ) {
      if (value !== "calc(NaN%)") setProperty.call(this, property, value, priority);
    });
  });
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
    rendererTransitionState.clearFocus.mockClear();
    document.body.replaceChildren();
  });
}

export {
  containsRect,
  disposables,
  domRect,
  emptyNeighborhood,
  fakeCanvasContext,
  flushMicrotasks,
  focusOnlyNeighborhood,
  inertPresentations,
  inlineCardRect,
  installResizeObserver,
  installSpatialRasterPipeline,
  intersectsRect,
  malformedNeighborhoods,
  malformedPresentationFiles,
  mediaQuery,
  mockRect,
  mountNeighborhoodSurface,
  mutableMediaQuery,
  neighborhoodWithRelatedTargets,
  neighborhoodWithTwoTargets,
  originalImageDecode,
  overlapRatio,
  pagedNeighborhoodWithRelatedTargets,
  rendererTransitionState,
  sizedRasterMedia,
  spatialFileDescriptor,
  validNeighborhood,
  validPresentationFile,
  wholeConversationNeighborhoodWithOldSource,
};
