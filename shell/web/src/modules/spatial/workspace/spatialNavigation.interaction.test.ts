import "./spatialSurfaceFixtures";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import type { ExtensionContribution, FrontendModuleContext } from "../../../composition/contracts";
import {
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  type AgenticSpatialSurfaceV3,
} from "../../../contracts/relevance/spatial";
import { createSpatialModule } from "./module";
import {
  containsRect,
  disposables,
  domRect,
  fakeCanvasContext,
  flushMicrotasks,
  focusOnlyNeighborhood,
  inertPresentations,
  inlineCardRect,
  intersectsRect,
  malformedNeighborhoods,
  mediaQuery,
  mockRect,
  mountNeighborhoodSurface,
  mutableMediaQuery,
  neighborhoodWithTwoTargets,
  rendererTransitionState,
  setupSpatialSurfaceFixtures,
  validNeighborhood,
} from "./spatialSurfaceFixtures";

describe("Spatial semantic surface interaction", () => {
  setupSpatialSurfaceFixtures();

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
        const status = document.body.querySelector<HTMLElement>(".spatial-status");
        expect(mode?.textContent).toBe("Checking spatial");
        expect(mode?.disabled).toBe(true);
        expect(mode?.getAttribute("aria-label")).toBe(
          "Semantic 3D spatial perspective",
        );
        expect(mode?.getAttribute("data-ui-tooltip")).toBe(
          "Checking spatial",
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
      const status = document.body.querySelector<HTMLElement>(".spatial-status");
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
      // Particle and feedback visibility controls belong to the reader, not the scene.
      const fullSpatialControls = [
        ...container.querySelectorAll<HTMLButtonElement>(
          ".spatial-toolbar .spatial-control:not(.spatial-control--primary):not(.spatial-feedback-hidden):not(.spatial-reader-toggle)",
        ),
      ];
      expect(fullSpatialControls).toHaveLength(6);
      expect(document.body.querySelector(".spatial-retrieval-retry")).toBeNull();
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
      cards[0]?.querySelector<HTMLButtonElement>(".spatial-reader-semantic-card__open")?.click();
      await flushMicrotasks();
      expect(navigateToTarget).toHaveBeenCalledOnce();
      expect(
        container.querySelectorAll('[class^="spatial-reader-semantic-card"]'),
      ).not.toHaveLength(0);
    },
  );

  test("preserves Related focus ownership without recurring skeletons during refresh", async () => {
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
    const status = document.body.querySelector<HTMLElement>(".spatial-status");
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
    expect(loading.hidden).toBe(true);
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
    const { container, navigateToTarget, setFreshness, setNeighborhood } = await mountNeighborhoodSurface(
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
    expect(inspector?.textContent).toContain("Related ·");
    expect(inspector?.textContent).toContain("Related answer");
    callbacks?.onSatelliteHover?.(undefined);
    await new Promise(resolve => setTimeout(resolve, 250));
    expect(inspector?.hidden).toBe(true);
    callbacks?.onSatelliteHover?.("brane-related");
    callbacks?.onSatelliteSelect?.({
      satelliteId: "brane-related",
      anchorId: "brane-current",
    });
    await flushMicrotasks();

    // A click reads the particle in place; the jump is the inspector's action.
    expect(navigateToTarget).not.toHaveBeenCalled();
    expect(inspector?.dataset.spatialInspectorState).toBe("selected");
    setFreshness("refreshing");
    expect(inspector?.hidden).toBe(true);
    setNeighborhood(null);
    expect(inspector?.hidden).toBe(true);
    setNeighborhood(validNeighborhood());
    setFreshness("current");
    expect(inspector?.hidden).toBe(false);
    expect(inspector?.dataset.spatialInspectorState).toBe("selected");
    const open = inspector?.querySelector<HTMLButtonElement>(".spatial-inspector__open");
    expect(open?.textContent).toBe("Open conversation");
    open?.click();
    await flushMicrotasks();
    expect(navigateToTarget).toHaveBeenCalledOnce();
    expect(navigateToTarget).toHaveBeenCalledWith({
      sessionId: "session-related",
      messageBraneId: "brane-related",
      turnId: "turn-related",
    });
    // A replacement that no longer contains this exact target drops the pin.
    setNeighborhood(focusOnlyNeighborhood());
    expect(inspector?.hidden).toBe(true);
    setNeighborhood(validNeighborhood());
    expect(inspector?.hidden).toBe(true);
    callbacks?.onSatelliteSelect?.({ satelliteId: "brane-related", anchorId: "brane-current" });
    expect(inspector?.hidden).toBe(false);
    const original = validNeighborhood();
    rendererTransitionState.clearFocus.mockClear();
    setNeighborhood({ ...original, nodes: original.nodes.map(node =>
      node.braneId === "brane-related" ? { ...node, turnId: "another-turn" } : node) });
    expect(inspector?.hidden).toBe(true);
    expect(rendererTransitionState.clearFocus).toHaveBeenCalledWith(true);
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
    expect(inspector?.dataset.spatialInspectorState).toBe("selected");
    expect(inspector?.textContent).toContain("Current question");

    callbacks?.onPrimaryHover?.("message-earlier");
    expect(inspector?.hidden).toBe(false);
    expect(inspector?.dataset.spatialInspectorState).toBe("selected");
    expect(inspector?.textContent).toContain("Current question");

    callbacks?.onPrimaryHover?.(undefined);
    expect(inspector?.hidden).toBe(false);
    expect(inspector?.dataset.spatialInspectorState).toBe("selected");
    expect(inspector?.textContent).toContain("Current question");

    // Closing the panel leaves the focused state, not only the panel.
    inspector?.querySelector<HTMLButtonElement>(".spatial-inspector__close")?.click();
    await flushMicrotasks();
    expect(inspector?.hidden).toBe(true);
    expect(
      container.querySelector(".spatial-card:not(.spatial-source-card)")?.getAttribute("aria-pressed"),
    ).toBe("false");
    expect(container.querySelector(".spatial-live")?.textContent).toBe("Spatial selection cleared.");
    callbacks?.onPrimaryHover?.("message-earlier");
    expect(inspector?.hidden).toBe(false);
    expect(inspector?.dataset.spatialInspectorState).toBe("preview");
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

    // The click selects and reads the card; the reader jump is explicit.
    expect(root.classList.contains("spatial-enhancement--full")).toBe(true);
    expect(navigateToTarget).not.toHaveBeenCalled();
    const inspector = container.querySelector<HTMLElement>(".spatial-inspector");
    expect(inspector?.dataset.spatialInspectorState).toBe("selected");
    const open = inspector?.querySelector<HTMLButtonElement>(".spatial-inspector__open");
    expect(open?.textContent).toBe("Show in conversation");
    open?.click();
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
    vi.useFakeTimers();
    // The related-status dialog restores scroll on close; jsdom has no viewport.
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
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
      isActive: () => true,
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
    expect(document.body.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(5_000);
    const details = container.querySelector<HTMLButtonElement>(".related-read-status-button");
    expect(details).not.toBeNull();
    details!.click();
    expect(document.body.querySelector(".related-read-status-details")?.textContent).toContain(
      "The related-item view could not be displayed.",
    );
    expect(document.body.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(true);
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

    // The scene opens clean: a preview the reader held does not carry over.
    mode.click();
    expect(inspector.hidden).toBe(true);
    card.dispatchEvent(new MouseEvent("mouseenter"));
    expect(inspector.hidden).toBe(false);
    expect(inspector.dataset.spatialInspectorState).toBe("preview");
    card.click();
    expect(inspector.hidden).toBe(false);
    expect(inspector.dataset.spatialInspectorState).toBe("selected");
    expect(inspector.textContent).toContain("Current question");

    mode.click();
    expect(inspector.hidden).toBe(true);
    expect(inspector.textContent).toBe("");

    mode.click();
    expect(inspector.hidden).toBe(false);
    expect(inspector.dataset.spatialInspectorState).toBe("selected");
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
