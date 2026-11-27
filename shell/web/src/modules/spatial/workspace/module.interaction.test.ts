import "./spatialSurfaceFixtures";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import type { ExtensionContribution, FrontendModuleContext } from "../../../composition/contracts";
import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  type AgenticSpatialSurfaceV3,
  type SpatialSemanticNeighborhoodFreshness,
} from "../../../contracts/relevance/spatial";
import { createSpatialModule } from "./module";
import {
  disposables,
  emptyNeighborhood,
  focusOnlyNeighborhood,
  flushMicrotasks,
  inertPresentations,
  mediaQuery,
  mountNeighborhoodSurface,
  rendererTransitionState,
  setupSpatialSurfaceFixtures,
  validNeighborhood,
} from "./spatialSurfaceFixtures";

describe("Spatial semantic surface interaction", () => {
  setupSpatialSurfaceFixtures();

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
      isActive: () => true,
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
    // The item itself is the navigation; its feedback control is not.
    expect(relatedControl?.querySelectorAll("button.spatial-alternative__item")).toHaveLength(1);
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

  test("keeps the first particle field hidden until real results arrive, with no false warning", async () => {
    const { container, setFreshness } = await mountNeighborhoodSurface(null);
    const loading = container.querySelector<HTMLElement>(".spatial-semantic-loading")!;
    const status = document.body.querySelector<HTMLElement>(".spatial-status")!;
    setFreshness("refreshing");
    expect(loading.hidden).toBe(true);
    expect(container.querySelector<HTMLElement>(".spatial-field")?.hidden).toBe(true);
    expect(status.hidden).toBe(true);
    setFreshness("unavailable");
    expect(loading.hidden).toBe(true);
    expect(status.hidden).toBe(true);
  });

  test("keeps confirmed failures stable during retry until recovery is known", async () => {
    const { container, setProblem, setFreshness, refreshSemanticNeighborhood } =
      await mountNeighborhoodSurface(null);
    const status = document.body.querySelector<HTMLElement>(".spatial-status")!;
    const loading = container.querySelector<HTMLElement>(".spatial-semantic-loading")!;
    vi.useFakeTimers();
    setProblem("unavailable");
    expect(status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(status.hidden).toBe(true);
    const icon = document.querySelector<HTMLButtonElement>(".related-read-status-button")!;
    expect(icon.hidden).toBe(false);
    expect(icon.closest(".spatial-toolbar")).toBe(container.querySelector(".spatial-toolbar"));
    expect(status?.querySelector(".agentic-notice")).toBeNull();
    expect(icon.getAttribute("aria-label")).toBe("Related conversations unavailable");
    icon.click();
    const details = document.querySelector<HTMLElement>(".related-read-status-details")!;
    expect(details.textContent).toContain("Related conversations could not be checked.");
    expect(loading.hidden).toBe(true);
    setProblem("unavailable");
    expect(document.querySelector(".related-read-status-button")).toBe(icon);
    details.querySelector<HTMLButtonElement>("button")!.click();
    expect(refreshSemanticNeighborhood).toHaveBeenCalledTimes(1);
    setFreshness("refreshing");
    expect(status.hidden).toBe(true);
    expect(icon.hidden).toBe(false);
    expect(details.querySelector<HTMLButtonElement>("button")!.disabled).toBe(true);
    expect(loading.hidden).toBe(true);
    setProblem(undefined);
    setFreshness("unavailable");
    expect(status.hidden).toBe(true);
    expect(loading.hidden).toBe(true);
  });

  test("keeps frozen-index recovery in semantic details through refresh, without composer nagging", async () => {
    const { setProblem, setFreshness, refreshSemanticNeighborhood, onOpenOperationalStatus, onOpenIndexing, onOpenRelevancePermissions } =
      await mountNeighborhoodSurface(null);
    const status = document.body.querySelector<HTMLElement>(".spatial-status")!;
    setProblem("indexing_needs_attention");
    expect(status.hidden).toBe(true);
    expect(status.querySelector(".agentic-notice")).toBeNull();
    document.querySelector<HTMLButtonElement>('.related-read-status-button')!.click();
    const details = document.querySelector<HTMLElement>('.related-read-status-details')!;
    expect(details.textContent).toContain("Related-item indexing is unavailable");
    const recovery = details.querySelector<HTMLButtonElement>(".spatial-relevance-permissions")!;
    expect(recovery.textContent).toBe("Operational status");
    recovery.click();
    expect(onOpenOperationalStatus).toHaveBeenCalledTimes(1);
    expect(onOpenRelevancePermissions).not.toHaveBeenCalled();
    expect(details.querySelector(".spatial-indexing-setup")).toBeNull();
    expect(onOpenIndexing).not.toHaveBeenCalled();
    expect(onOpenRelevancePermissions).not.toHaveBeenCalled();
    expect(status.querySelector(".spatial-retrieval-retry")).toBeNull();
    expect(refreshSemanticNeighborhood).not.toHaveBeenCalled();
    setFreshness("refreshing");
    expect(status.hidden).toBe(true);
    expect(recovery.hidden).toBe(false);
    expect(details.querySelector(".spatial-indexing-setup")).toBeNull();
    setProblem(undefined);
    expect(status.hidden).toBe(true);
    setFreshness("unavailable");
    setProblem("permission_needed");
    expect(recovery.textContent).toBe("Open permissions");
    expect(status.querySelector(".spatial-indexing-setup")).toBeNull();
    recovery.click();
    expect(onOpenRelevancePermissions).toHaveBeenCalledWith("query");
    expect(onOpenOperationalStatus).toHaveBeenCalledTimes(1);
  });

  test("keeps an empty conversation quiet even when a previous read failed", async () => {
    const { container, setProblem, setFreshness, surface } =
      await mountNeighborhoodSurface(null);
    surface.getSemanticFocus = () => undefined;
    setProblem("unavailable");
    expect(document.body.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(true);
    setFreshness("refreshing");
    expect(container.querySelector<HTMLElement>(".spatial-semantic-loading")?.hidden).toBe(true);
    expect(container.querySelector("[aria-busy=true]")).toBeNull();
    expect(container.querySelector<HTMLElement>(".spatial-enhancement")?.hidden).toBe(false);
    expect(container.querySelector<HTMLElement>(".spatial-enhancement")?.dataset.readerReady).toBe("false");
  });

  test("keeps permission recovery available before the first particles are fetched", async () => {
    const { container, composerRoot, setProblem, setFreshness, disposeSpatial } = await mountNeighborhoodSurface(null);
    setProblem("permission_needed");
    expect(document.body.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(false);
    expect(container.querySelector<HTMLElement>(".spatial-toolbar")?.hidden).toBe(false);
    const status = document.body.querySelector<HTMLElement>(".spatial-status")!;
    const action = status.querySelector<HTMLButtonElement>(".spatial-relevance-permissions")!;
    expect(status.nextElementSibling).toBe(composerRoot);
    expect(status.classList.contains("spatial-status--composer")).toBe(true);
    expect(action.hidden).toBe(false);
    expect(action.closest(".agentic-notice--warning")).not.toBeNull();
    expect(action.dataset.variant).toBe("primary");
    expect(container.querySelector(".spatial-relevance-permissions")).toBeNull();
    expect(container.querySelector<HTMLElement>(".spatial-control--primary")?.hidden).toBe(false);
    expect(container.querySelector<HTMLElement>(".spatial-enhancement")?.dataset.readerReady).toBe("false");
    setProblem("permission_needed");
    expect(status.querySelector(".spatial-relevance-permissions")).toBe(action);
    setFreshness("refreshing");
    expect(status.hidden).toBe(false);
    expect(status.querySelector(".spatial-relevance-permissions")).toBe(action);
    setProblem(undefined);
    expect(action.hidden).toBe(true);
    await disposeSpatial();
    expect(status.isConnected).toBe(false);
  });

  test("keeps the rail visible but opens the particle field only after a turn and real particles", async () => {
    const { container, setFreshness, setNeighborhood, surface } = await mountNeighborhoodSurface(null);
    let hasTurn = false;
    surface.getSemanticFocus = () => hasTurn ? { sessionId: "session-current", sourceTitle: "New session" } : undefined;
    const root = container.querySelector<HTMLElement>(".spatial-enhancement")!;
    const field = container.querySelector<HTMLElement>(".spatial-field")!;
    const mode = container.querySelector<HTMLButtonElement>(".spatial-control--primary")!;
    setFreshness("refreshing");
    expect(root.hidden).toBe(false);
    expect(root.dataset.readerReady).toBe("false");

    // Results alone cannot activate an empty conversation.
    setNeighborhood(validNeighborhood());
    setFreshness("current");
    expect(root.hidden).toBe(false);
    expect(root.dataset.readerReady).toBe("false");

    setNeighborhood(focusOnlyNeighborhood());
    hasTurn = true;
    setFreshness("current");
    expect(root.hidden).toBe(false);
    expect(root.dataset.readerReady).toBe("false");
    expect(field.hidden).toBe(true);
    expect(mode.hidden).toBe(false);

    setFreshness("refreshing");
    setNeighborhood(validNeighborhood());
    expect(root.dataset.readerReady).toBe("false");
    setFreshness("current");
    expect(root.dataset.readerReady).toBe("true");
    expect(field.hidden).toBe(false);
    expect(mode.hidden).toBe(false);
    expect(root.classList.contains("spatial-enhancement--full")).toBe(false);

    for (const freshness of ["refreshing", "degraded"] as const) {
      setFreshness(freshness);
      expect(root.dataset.readerReady).toBe("true");
    }
    setNeighborhood(emptyNeighborhood());
    setFreshness("current");
    expect(root.dataset.readerReady).toBe("true");
    hasTurn = false;
    setFreshness("unavailable");
    expect(root.hidden).toBe(false);
    expect(root.dataset.readerReady).toBe("false");
  });

  test("renders a full Unicode summary admitted by Core without a projection warning", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    const neighborhood = validNeighborhood();
    const unicode = "x".repeat(279) + "🌧";
    const projection = {
      ...neighborhood, nodes: neighborhood.nodes.map(node => ({ ...node, summary: unicode })),
    };
    const { setNeighborhood } = await mountNeighborhoodSurface(projection, "brane-current");
    expect(document.querySelector<HTMLElement>(".spatial-status")?.dataset.semanticState).toBe("current");
    expect(document.body.textContent).not.toContain("The related-item view could not be displayed.");
    vi.useFakeTimers();
    setNeighborhood({ ...projection, nodes: projection.nodes.map(node => ({ ...node, summary: unicode + "x" })) });
    expect(document.body.textContent).not.toContain("The related-item view could not be displayed.");
    await vi.advanceTimersByTimeAsync(5_000);
    const icon = document.querySelector<HTMLButtonElement>(".related-read-status-button")!;
    expect(icon.hidden).toBe(false);
    icon.click();
    expect(document.body.textContent).toContain("The related-item view could not be displayed.");
    setNeighborhood(projection);
    expect(document.querySelector<HTMLElement>(".spatial-status")?.dataset.semanticState).toBe("current");
  });

  test("keeps an empty neighborhood-projection failure visible", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});

    await mountNeighborhoodSurface(
      emptyNeighborhood(),
      "brane-current",
      undefined,
      undefined,
      false,
      false,
      false,
      true,
    );

    const status = document.body.querySelector<HTMLElement>(".spatial-status");
    expect(status?.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(status?.hidden).toBe(true);
    const icon = document.querySelector<HTMLButtonElement>(".related-read-status-button")!;
    expect(icon.hidden).toBe(false);
    expect(icon.closest(".spatial-toolbar")).not.toBeNull();
    expect(icon.closest(".spatial-status")).toBeNull();
    expect(status?.querySelector(".agentic-notice")).toBeNull();
    icon.click();
    expect(status?.dataset.semanticState).toBe("unavailable");
    expect(document.querySelector(".related-read-status-details")?.textContent).toContain(
      "The related-item view could not be displayed.",
    );
  });

  test("keeps an empty item-projection failure visible", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal("navigator", {});

    await mountNeighborhoodSurface(
      emptyNeighborhood(),
      "brane-current",
      undefined,
      undefined,
      false,
      false,
      true,
    );

    await flushMicrotasks();
    const status = document.body.querySelector<HTMLElement>(".spatial-status");
    expect(status?.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(status?.hidden).toBe(true);
    const icon = document.querySelector<HTMLButtonElement>(".related-read-status-button")!;
    expect(icon.hidden).toBe(false);
    expect(icon.closest(".spatial-toolbar")).not.toBeNull();
    expect(icon.closest(".spatial-status")).toBeNull();
    expect(status?.querySelector(".agentic-notice")).toBeNull();
    icon.click();
    expect(status?.dataset.semanticState).toBe("unavailable");
    expect(status?.dataset.rendererState).toBe("accelerated");
    expect(document.querySelector(".related-read-status-details")?.textContent).toContain("The related-item view could not be displayed.");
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
        sourceTitle: "Conversation session-…",
        title: "Related answer",
        sourceKind: "conversation",
      }),
    );
  });
});
