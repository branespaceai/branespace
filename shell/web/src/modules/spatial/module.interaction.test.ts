import { afterEach, describe, expect, test, vi } from "vitest";

const rendererTransitionState = vi.hoisted(() => ({
  calls: [] as Array<{
    readonly operation: "capture" | "resize" | "set-mode";
    readonly full: boolean;
    readonly mode?: string;
  }>,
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
    render(): void {}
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

vi.mock("./threeRenderer", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./threeRenderer")>();
  return {
    ...actual,
    async mountThreeSpatialRenderer(
      ...args: Parameters<typeof actual.mountThreeSpatialRenderer>
    ) {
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
      };
    },
  };
});

import type {
  Disposable,
  ExtensionContribution,
  FrontendModuleContext,
} from "../../composition/contracts";
import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  type AgenticSpatialSurfaceV1,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
} from "../../contracts/spatial";
import { createSpatialModule } from "./module";

const disposables: Disposable[] = [];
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

describe("Spatial semantic surface interaction", () => {
  afterEach(async () => {
    for (const disposable of disposables.splice(0).reverse()) {
      await disposable.dispose();
    }
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    rendererTransitionState.calls.length = 0;
    document.body.replaceChildren();
  });

  test("exposes the exact related node as the primary reduced-motion reader navigation", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    let contribution: ExtensionContribution<AgenticSpatialSurfaceV1> | undefined;
    const module = createSpatialModule();
    const runtime = await module.activate({
      moduleId: "ai.branespace.shell.spatial",
      abortSignal: new AbortController().signal,
      extensions: {
        contribute(candidate) {
          contribution = candidate as ExtensionContribution<AgenticSpatialSurfaceV1>;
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
    const surface: AgenticSpatialSurfaceV1 = {
      apiVersion: 1,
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
    let contribution: ExtensionContribution<AgenticSpatialSurfaceV1> | undefined;
    const module = createSpatialModule();
    const runtime = await module.activate({
      moduleId: "ai.branespace.shell.spatial",
      abortSignal: new AbortController().signal,
      extensions: {
        contribute(candidate) {
          contribution = candidate as ExtensionContribution<AgenticSpatialSurfaceV1>;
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
    const surface: AgenticSpatialSurfaceV1 = {
      apiVersion: 1,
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
    expect(status?.textContent).toContain("accessible DOM fallback");
    expect(status?.textContent).toContain("3D spatial mode unavailable");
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
      "Layout: helix",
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
      expect(card.tagName).toBe("BUTTON");
      expect(card.tabIndex).toBe(0);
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
    expect(cards).toHaveLength(2);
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

    mockRect(field, domRect(0, 0, 1120, 720));
    mockRect(readerRoot, domRect(0, 0, 1120, 720));
    mockRect(message, domRect(360, 180, 400, 120));
    mockRect(composerRoot, domRect(300, 540, 520, 140));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    expect(root?.dataset.readerLayout).toBe("ambient");
    expect(cards.every((card) => card.style.order === "")).toBe(true);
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
      emptyNeighborhood(),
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
      container.querySelectorAll(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ).toHaveLength(0);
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
        expect(status?.textContent).toContain(
          "checking WebGL or WebGPU acceleration",
        );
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
      expect(status?.textContent).toContain("labeled semantic DOM fallback");
      expect(status?.textContent).toContain(
        "DOM reader · labeled semantic artifacts",
      );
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
      expect(fullSpatialControls).toHaveLength(5);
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
      expect(cards[0]?.tabIndex).toBe(0);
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

  test("preserves Related focus ownership and announces freshness transitions", async () => {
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
    if (summary === null || related === null || live === null) {
      throw new Error("Related accessibility controls were not mounted.");
    }
    related.focus();
    expect(document.activeElement).toBe(related);

    setFreshness("refreshing");
    await flushMicrotasks();
    expect(related.isConnected).toBe(true);
    expect(document.activeElement).toBe(summary);
    expect(related.disabled).toBe(true);
    expect(live.textContent).toContain("Related semantic conversations updating");
    expect(live.textContent).toContain("navigation paused");

    setFreshness("degraded");
    await flushMicrotasks();
    expect(related.isConnected).toBe(true);
    expect(document.activeElement).toBe(summary);
    expect(live.textContent).toContain("Related semantic conversations stale");
    expect(live.textContent).toContain("navigation paused");
  });

  test("withholds a valid target when its exact focus is absent from the current reader", async () => {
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
    ).toBe(true);
    expect(container.querySelectorAll(".spatial-alternative__item")).toHaveLength(
      0,
    );
    expect(
      container.querySelector(
        'button[aria-label="Open related session: Related answer"]',
      ),
    ).toBeNull();
    expect(navigateToTarget).not.toHaveBeenCalled();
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
    let contribution: ExtensionContribution<AgenticSpatialSurfaceV1> | undefined;
    const module = createSpatialModule();
    const runtime = await module.activate({
      moduleId: "ai.branespace.shell.spatial",
      abortSignal: new AbortController().signal,
      extensions: {
        contribute(candidate) {
          contribution = candidate as ExtensionContribution<AgenticSpatialSurfaceV1>;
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
    const surface: AgenticSpatialSurfaceV1 = {
      apiVersion: 1,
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
      "semantic neighborhood unavailable",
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
      { operation: "set-mode", full: true, mode: "helix" },
    ]);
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

async function mountNeighborhoodSurface(
  neighborhood: SpatialSemanticNeighborhood,
  primaryBraneId = "brane-current",
  onMountedSync?: (roots: {
    container: HTMLDivElement;
    readerRoot: HTMLElement;
    composerRoot: HTMLFormElement;
    message: HTMLElement;
  }) => void,
): Promise<{
  container: HTMLDivElement;
  navigateToTarget: ReturnType<typeof vi.fn>;
  readerRoot: HTMLElement;
  composerRoot: HTMLFormElement;
  message: HTMLElement;
  setFreshness(value: SpatialSemanticNeighborhoodFreshness): void;
}> {
  let contribution: ExtensionContribution<AgenticSpatialSurfaceV1> | undefined;
  const module = createSpatialModule();
  const runtime = await module.activate({
    moduleId: "ai.branespace.shell.spatial",
    abortSignal: new AbortController().signal,
    extensions: {
      contribute(candidate) {
        contribution = candidate as ExtensionContribution<AgenticSpatialSurfaceV1>;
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
  let freshness: SpatialSemanticNeighborhoodFreshness = "current";
  let notifyChange: (() => void) | undefined;
  const surface: AgenticSpatialSurfaceV1 = {
    apiVersion: 1,
    viewId: "view-current",
    readerRoot,
    composerRoot,
    getItems: () => [
      {
        id: "message-current",
        braneId: primaryBraneId,
        type: "agent.session.message",
        role: "user",
        title: "Current question",
        summary: "Tell me about John von Neumann.",
        element: message,
      },
    ],
    getSemanticNeighborhood: () => neighborhood,
    getSemanticNeighborhoodFreshness: () => freshness,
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
    readerRoot,
    composerRoot,
    message,
    setFreshness(value) {
      freshness = value;
      notifyChange?.();
    },
  };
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
