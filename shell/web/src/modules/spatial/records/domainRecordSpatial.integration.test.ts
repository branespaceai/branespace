import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

const rendererState = vi.hoisted(() => ({
  projections: [] as Array<{
    readonly primary: readonly { readonly id: string }[];
    readonly satellites?: readonly {
      readonly id: string;
      readonly sourceId?: string;
      readonly sourceTitle?: string;
      readonly sourceKind?: string;
    }[];
    readonly relations?: readonly {
      readonly anchorId: string;
      readonly satelliteId: string;
    }[];
  }>,
}));

vi.mock("../scene/renderer/host/threeRenderer", () => ({
  mountThreeSpatialRenderer: vi.fn(async () => ({
    backend: "webgl" as const,
    syncProjection(projection: (typeof rendererState.projections)[number]) {
      rendererState.projections.push(projection);
    },
    captureReaderTransition() {},
    setMode() {},
    setInteraction() {},
    setInstrument() {},
    frameTable() {},
    focus: () => true,
    clearFocus() {
      return false;
    },
    pick: () => undefined,
    refreshAnchors() {},
    resize() {},
    setTransform() {},
    dispose() {},
  })),
}));

import type {
  Disposable,
  ExtensionContribution,
  FrontendModuleContext,
} from "../../../composition/contracts";
import type { DomainRecordOperations } from "../../../contracts/records/domainRecords";
import type {
  AgenticSpatialSurfaceV3,
  SpatialSemanticRecordOperations,
} from "../../../contracts/relevance/spatial";
import { SpatialRelevanceQueryError } from "../../../contracts/relevance/spatial";
import { createSpatialModule } from "../workspace/module";
import { ContextualPluginViewHost } from "../../../host/contextualViews/ContextualPluginViewHost";

const disposables: Disposable[] = [];
const RECORD_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

describe("generic record spatial projection", () => {
  beforeEach(() => {
    const setProperty = CSSStyleDeclaration.prototype.setProperty;
    // Match the shared spatial DOM fixture: browsers ignore this transient
    // Kobalte thumb length; jsdom 29's CSS parser throws before registration.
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
    rendererState.projections.length = 0;
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("projects current catalog-backed records into reader/list/3D and opens the host reader", async () => {
    vi.spyOn(ContextualPluginViewHost.prototype, "hasView").mockReturnValue(true);
    const openInteractive = vi.spyOn(ContextualPluginViewHost.prototype, "open").mockResolvedValue(true);
    vi.stubGlobal("matchMedia", vi.fn(() => mediaQuery(false)));
    let animationFrame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++animationFrame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
    const originalShowModal = Object.getOwnPropertyDescriptor(
      HTMLDivElement.prototype,
      "showModal",
    );
    Object.defineProperty(HTMLDivElement.prototype, "showModal", {
      configurable: true,
      value(this: HTMLDivElement) {
        this.setAttribute("open", "");
      },
    });

    const domainRecords = domainRecordOperations();
    const semanticRecords = semanticRecordOperations("message-brane-old");
    const onOpenRelevancePermissions = vi.fn();
    const onOpenIndexing = vi.fn();
    let notifyRelevanceAuthorizationChange: (() => void) | undefined;
    let contribution: ExtensionContribution<AgenticSpatialSurfaceV3> | undefined;
    const module = createSpatialModule({
      domainRecords: () => domainRecords,
      semanticRecords: () => semanticRecords,
      catalogRevision: () => 1,
      onOpenRelevancePermissions,
      onOpenIndexing,
      sourceName: id => ({
        "example.customers": "Customer records", "example.inventory": "Inventory",
        "ai.example.records": "Research archive",
      })[id],
      conversationName: id => id === "session-2" ? "Project notes" : undefined,
      subscribeRelevanceAuthorizationInvalidation(listener) {
        notifyRelevanceAuthorizationChange = listener;
        return { dispose() {} };
      },
    });
    const runtime = await module.activate({
      moduleId: "ai.branespace.shell.spatial",
      abortSignal: new AbortController().signal,
      extensions: {
        contribute(candidate) {
          contribution = candidate as ExtensionContribution<AgenticSpatialSurfaceV3>;
          return { dispose() {} };
        },
      },
      presentations: {
        register: () => ({ dispose() {} }),
        decorate: () => ({ dispose() {} }),
      },
      uiCommands: { register: () => ({ dispose() {} }) },
    } satisfies FrontendModuleContext);
    disposables.push(runtime);

    const readerRoot = document.createElement("main");
    const composerRoot = document.createElement("form");
    const oldMessage = document.createElement("article");
    const message = document.createElement("article");
    readerRoot.append(oldMessage, message);
    document.body.append(readerRoot, composerRoot);
    let turnId = "turn-1";
    let hasFocus = false;
    let messageFreshness: "refreshing" | "current" = "refreshing";
    let resolveOldLineage = true;
    let notifySpatialChange: (() => void) | undefined;
    const loadMoreMessages = vi.fn(async () => {
      throw new Error("Message continuation expired.");
    });
    const surface: AgenticSpatialSurfaceV3 = {
      apiVersion: 3,
      isActive: () => true,
      viewId: "view-1",
      readerRoot,
      composerRoot,
      getItems: vi.fn((requiredSourceBraneIds: readonly string[] = []) => [
        ...(resolveOldLineage &&
            requiredSourceBraneIds.includes("message-brane-old")
          ? [{
              id: "message-old",
              braneId: "message-brane-old",
              type: "conversation.message",
              role: "user" as const,
              title: "Earlier account discussion",
              summary: "Discuss the account represented by this record.",
              element: oldMessage,
            }]
          : []),
        {
          id: "message-1",
          braneId: "message-brane-1",
          type: "conversation.message",
          role: "user" as const,
          title: "Current question",
          summary: "Show the related record.",
          element: message,
        },
      ]),
      getSemanticNeighborhood: () => ({
        schemaId: "spatial.semantic_neighborhood.v2",
        state: "ready",
        focusSessionId: "session-1",
        focusTurnId: null,
        sourceWatermark: 2,
        conversationWatermark: 2,
        providerId: "ai.branespace.spatial.local_lexical.neighborhood_v2",
        providerPluginId: "ai.branespace.spatial.local_lexical",
        providerCapabilityName: "relevance.query",
        candidateSnapshotTruncated: false,
        nextCursor: "message-page-2",
        nodes: [{
          braneId: "message-brane-1",
          sessionId: "session-1",
          turnId: "turn-1",
          role: "user",
          title: "Current question",
          summary: "Show the related record.",
          createdAt: "2026-08-29T10:00:00Z",
          sourceEventSequence: 1,
          isFocus: true,
        }, {
          braneId: "message-brane-old",
          sessionId: "session-1",
          turnId: "turn-old",
          role: "user",
          title: "Earlier account discussion",
          summary: "Discuss the account represented by this record.",
          createdAt: "2026-08-28T10:00:00Z",
          sourceEventSequence: 0,
          isFocus: true,
        }, {
          braneId: "message-brane-related",
          sessionId: "session-2",
          turnId: "turn-2",
          role: "assistant",
          title: "Related response",
          summary: "Related conversational context.",
          createdAt: "2026-08-29T10:01:00Z",
          sourceEventSequence: 2,
          isFocus: false,
        }],
        edges: [{
          sourceBraneId: "message-brane-old",
          targetBraneId: "message-brane-related",
          kind: "semantic_similarity",
          score: 0.9,
          rank: 1,
        }],
      }),
      getSemanticNeighborhoodFreshness: () => messageFreshness,
      getSemanticFocus: () => hasFocus ? ({
        sessionId: "session-1",
        turnId,
      }) : undefined,
      loadMoreSemanticNeighborhood: loadMoreMessages,
      resolveMessagePresentation: async () => ({ files: [], media: [] }),
      navigateToTarget: async () => false,
      subscribe: (listener) => {
        notifySpatialChange = listener;
        return { dispose() {} };
      },
    };
    const container = document.createElement("div");
    document.body.append(container);
    if (contribution === undefined) throw new Error("Missing spatial contribution.");
    const mounted = await contribution.mount(container, {
      moduleId: "ai.branespace.shell.spatial",
      viewId: "view-1",
      outletInstanceId: "spatial-1",
      abortSignal: new AbortController().signal,
      getSnapshot: () => surface,
    });
    if (mounted !== undefined) disposables.push(mounted);

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(semanticRecords.queryPagedSpatialSemanticRecordNeighborhood).not.toHaveBeenCalled();
    expect(document.body.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(true);
    expect(document.body.querySelector<HTMLElement>(".spatial-semantic-loading")?.hidden).toBe(true);
    hasFocus = true;
    notifySpatialChange?.();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(semanticRecords.queryPagedSpatialSemanticRecordNeighborhood).toHaveBeenCalledOnce();
    messageFreshness = "current";
    notifySpatialChange?.();
    await waitFor(() =>
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock.calls
        .length === 1
    );
    expect(
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock
        .calls[0]?.[0],
    ).toMatchObject({
      focusSessionId: "session-1",
      pageSize: 24,
    });
    expect(
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock
        .calls[0]?.[0],
    ).not.toHaveProperty("focusTurnId");
    await waitFor(() => document.body.querySelector<HTMLElement>(".spatial-reader-domain-record-card")?.inert === false);
    turnId = "turn-2";
    notifySpatialChange?.();
    const updatingRecord = document.body.querySelector<HTMLElement>(".spatial-reader-domain-record-card")!;
    expect(updatingRecord.inert).toBe(true);
    expect(updatingRecord.querySelector<HTMLElement>(".spatial-reader-semantic-card__state")?.hidden).toBe(false);
    expect(updatingRecord.querySelector(".spatial-reader-semantic-card__state")?.textContent).toBe("Updating…");
    await waitFor(() =>
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock.calls
        .length === 2
    );
    expect(
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock
        .calls[1]?.[0],
    ).not.toHaveProperty("focusTurnId");
    notifySpatialChange?.();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood,
    ).toHaveBeenCalledTimes(2);
    await waitFor(() => document.body.querySelector(".spatial-reader-domain-record-card") !== null);
    const field = document.body.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Missing spatial field.");
    field.getBoundingClientRect = () => rect(0, 0, 560, 600);
    readerRoot.getBoundingClientRect = () => rect(560, 0, 560, 600);
    message.getBoundingClientRect = () => rect(620, 120, 400, 120);
    composerRoot.getBoundingClientRect = () => rect(600, 500, 480, 80);
    window.dispatchEvent(new Event("resize"));
    await new Promise((resolve) => setTimeout(resolve, 0));
    resolveOldLineage = false;
    notifySpatialChange?.();
    window.dispatchEvent(new Event("resize"));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(
      document.body.querySelector<HTMLButtonElement>(
        '[data-spatial-brane-id="message-brane-related"]',
      )?.hidden,
    ).toBe(false);
    expect(
      document.body.querySelector<HTMLElement>(
        ".spatial-reader-domain-record-card",
      )?.hidden,
    ).toBe(false);
    const anchorlessProjection = rendererState.projections.at(-1);
    expect(
      anchorlessProjection?.satellites?.some((item) =>
        item.id === "message-brane-related" ||
        item.id.startsWith("domain-record:")
      ),
    ).toBe(false);
    expect(
      anchorlessProjection?.relations?.some((item) =>
        item.satelliteId === "message-brane-related" ||
        item.satelliteId.startsWith("domain-record:")
      ),
    ).toBe(false);
    resolveOldLineage = true;
    notifySpatialChange?.();
    await new Promise((resolve) => setTimeout(resolve, 0));
    const loadMore = document.body.querySelector<HTMLButtonElement>(
      ".spatial-reader-semantic-more",
    );
    expect(loadMore?.dataset.action).toBe("load");
    loadMore?.click();
    await waitFor(() =>
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock.calls
        .length === 3
    );
    expect(
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock
        .calls[2]?.[0],
    ).toMatchObject({
      focusSessionId: "session-1",
      cursor: "record-page-2",
    });
    expect(
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock
        .calls[2]?.[0],
    ).not.toHaveProperty("pageSize");
    expect(loadMoreMessages).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      document.body.querySelectorAll(".spatial-reader-domain-record-card").length ===
        2
    );
    const card = document.body.querySelector<HTMLButtonElement>(
      ".spatial-reader-domain-record-card",
    );
    expect(card?.inert).toBe(false);
    expect(card?.textContent).toContain("Example record");
    expect(document.body.querySelector(".spatial-alternative")?.textContent)
      .toContain("Example record");
    expect(rendererState.projections.some((projection) =>
      projection.satellites?.some((item) => item.id.startsWith("domain-record:"))))
      .toBe(true);
    expect(rendererState.projections.some((projection) =>
      projection.satellites?.some((item) =>
        item.id === "message-brane-related" && item.sourceTitle === "Project notes")))
      .toBe(true);
    expect(rendererState.projections.some((projection) =>
      projection.satellites?.some((item) =>
        item.id.startsWith("domain-record:") &&
        item.sourceId === "module:ai.example.records" &&
        item.sourceTitle === "Research archive" &&
        item.sourceKind === "module"
      )))
      .toBe(true);
    expect(rendererState.projections.some((projection) =>
      projection.relations?.some((item) => item.satelliteId.startsWith("domain-record:"))))
      .toBe(true);
    expect(surface.getItems).toHaveBeenCalledWith(["message-brane-old"]);
    expect(rendererState.projections.some((projection) =>
      projection.relations?.some((item) =>
        item.anchorId === "message-old" &&
        item.satelliteId.startsWith("domain-record:")
      )))
      .toBe(true);

    const interactive = card?.querySelector<HTMLButtonElement>(".spatial-reader-domain-record-card__interactive");
    expect(interactive?.hidden).toBe(false);
    expect(interactive?.getAttribute("aria-label")).toBe("Open interactive view: Example record");
    interactive?.click();
    await waitFor(() => openInteractive.mock.calls.length === 1);
    expect(openInteractive.mock.calls[0]?.[0]).toMatchObject({
      reference: { declaringPluginId: "ai.example.records", recordTypeId: "example.record.v1" },
      recordId: RECORD_ID, observedRevision: 2, versionBraneId: "record-version-brane-2",
    });
    expect(domainRecords.readDomainRecord).not.toHaveBeenCalled();

    card?.click();
    await waitFor(() => domainRecords.readDomainRecord.mock.calls.length === 1);
    expect(document.body.querySelector(".domain-record-dialog")?.textContent)
      .toContain("Record details");

    const mode = [...container.querySelectorAll<HTMLButtonElement>("button")]
      .find((item) => item.textContent === "Enter spatial");
    mode?.click();
    expect(document.body.querySelector(".spatial-enhancement")?.classList)
      .toContain("spatial-enhancement--full");

    semanticRecords.queryPagedSpatialSemanticRecordNeighborhood
      .mockResolvedValue({ ...relevanceProjection("partial"), sourceDiagnostics: [
        { sourcePluginId: "example.customers", state: "failed", failureCode: "relevance.scoped_grant_unavailable" },
        { sourcePluginId: "example.inventory", state: "failed", failureCode: "relevance.ranking_unavailable" },
      ] });
    turnId = "turn-3";
    notifySpatialChange?.();
    await waitFor(() =>
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock.calls
        .length === 4
    );
    await waitFor(() =>
      document.body.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
        .domainRecordRelevanceState === "partial"
    );
    expect(
      document.body.querySelector<HTMLElement>(
        ".spatial-reader-domain-record-card",
      )?.inert,
    ).toBe(false);
    expect(document.body.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(false);
    expect(document.body.querySelector(".spatial-status")?.textContent)
      .toContain("Permission to search Customer records could not be confirmed.");
    const indexingDetails = document.body.querySelector<HTMLButtonElement>(".related-read-status-button")!;
    expect(indexingDetails.hidden).toBe(false);
    indexingDetails.click();
    expect(document.body.querySelector(".related-read-status-details")?.textContent)
      .toContain("Indexing needs attention for Inventory.");
    expect(document.body.querySelector(".spatial-status")?.textContent).not.toContain("example.");
    document.body.querySelector<HTMLButtonElement>(".spatial-relevance-permissions")?.click();
    expect(onOpenRelevancePermissions).toHaveBeenCalledExactlyOnceWith("query");
    document.body.querySelector<HTMLButtonElement>(".spatial-indexing-setup")?.click();
    expect(onOpenIndexing).toHaveBeenCalledTimes(1);
    expect(semanticRecords.queryPagedSpatialSemanticRecordNeighborhood).toHaveBeenCalledTimes(4);
    onOpenRelevancePermissions.mockClear();

    semanticRecords.queryPagedSpatialSemanticRecordNeighborhood
      .mockRejectedValue(new SpatialRelevanceQueryError(
        "permission_needed",
        "Permission needed.",
      ));
    turnId = "turn-4";
    notifySpatialChange?.();
    await waitFor(() =>
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock.calls
        .length === 5
    );
    await waitFor(() =>
      document.body.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
        .domainRecordRelevanceState === "permission_needed"
    );
    expect(document.body.querySelector(".spatial-status")?.textContent)
      .toContain("Settings → Permissions");
    const permissionsButton = document.body.querySelector<HTMLButtonElement>(
      ".spatial-relevance-permissions",
    );
    expect(permissionsButton?.hidden).toBe(false);
    permissionsButton?.click();
    expect(onOpenRelevancePermissions).toHaveBeenCalledTimes(1);

    semanticRecords.queryPagedSpatialSemanticRecordNeighborhood
      .mockResolvedValueOnce(relevanceProjection("complete"));
    notifyRelevanceAuthorizationChange?.();
    await waitFor(() =>
      semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mock.calls
        .length === 6
    );
    await waitFor(() =>
      document.body.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
        .domainRecordRelevanceState === "complete"
    );
    expect(permissionsButton?.hidden).toBe(true);

    semanticRecords.queryPagedSpatialSemanticRecordNeighborhood
      .mockRejectedValueOnce(new SpatialRelevanceQueryError("no_routes", "No sources configured."));
    turnId = "turn-5";
    notifySpatialChange?.();
    await waitFor(() => document.body.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
      .domainRecordRelevanceState === "idle");
    expect(document.body.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(true);

    semanticRecords.queryPagedSpatialSemanticRecordNeighborhood
      .mockRejectedValueOnce(new SpatialRelevanceQueryError("unavailable", "Source unavailable."));
    vi.useFakeTimers();
    turnId = "turn-6";
    messageFreshness = "refreshing";
    notifySpatialChange?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(semanticRecords.queryPagedSpatialSemanticRecordNeighborhood).toHaveBeenCalledTimes(8);
    expect(document.body.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(true);
    try {
      messageFreshness = "current";
      notifySpatialChange?.();
      await vi.advanceTimersByTimeAsync(0);
      expect(document.body.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
        .domainRecordRelevanceState).toBe("unavailable");
      expect(document.body.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(true);
      await vi.advanceTimersByTimeAsync(5_000);
      const icon = document.body.querySelector<HTMLButtonElement>(".related-read-status-button")!;
      expect(icon.hidden).toBe(false);
      expect(icon.getAttribute("aria-label")).toBe("Related records unavailable");
      icon.click();
      expect(document.body.querySelector(".related-read-status-details")?.textContent)
        .toContain("Related records could not be checked.");
    } finally { vi.useRealTimers(); }
    semanticRecords.queryPagedSpatialSemanticRecordNeighborhood
      .mockResolvedValueOnce(relevanceProjection("complete"));
    const refreshRecords = [...document.body.querySelectorAll<HTMLButtonElement>(".related-read-status-details button")]
      .find(button => button.textContent === "Refresh related records" && !button.hidden);
    expect(refreshRecords).toBeDefined();
    refreshRecords!.click();
    await waitFor(() => document.body.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
      .domainRecordRelevanceState === "complete");
    expect(semanticRecords.queryPagedSpatialSemanticRecordNeighborhood).toHaveBeenCalledTimes(9);
    expect(document.body.querySelector<HTMLElement>(".spatial-status")?.hidden).toBe(true);

    semanticRecords.queryPagedSpatialSemanticRecordNeighborhood
      .mockRejectedValueOnce(new SpatialRelevanceQueryError(
        "indexing_needs_attention", "Indexing paused.",
      ));
    turnId = "turn-7";
    notifySpatialChange?.();
    await waitFor(() => document.body.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
      .domainRecordRelevanceState === "indexing_needs_attention");
    expect(indexingDetails.hidden).toBe(false);
    indexingDetails.click();
    expect(document.body.querySelector(".related-read-status-details")?.textContent)
      .toContain("Operational status explains the cause");
    expect(document.body.querySelector(".spatial-retrieval-retry")).toBeNull();
    expect(semanticRecords.queryPagedSpatialSemanticRecordNeighborhood).toHaveBeenCalledTimes(10);

    let finishRead: ((value: ReturnType<typeof relevanceProjection>) => void) | undefined;
    semanticRecords.queryPagedSpatialSemanticRecordNeighborhood.mockImplementationOnce(() =>
      new Promise(resolve => { finishRead = resolve; }));
    turnId = "turn-8";
    notifySpatialChange?.();
    expect(indexingDetails.hidden).toBe(false);
    expect(document.body.querySelector(".related-read-status-details .spatial-relevance-permissions")?.textContent)
      .toBe("Operational status");
    finishRead!(relevanceProjection("complete"));
    await waitFor(() => document.body.querySelector<HTMLElement>(".spatial-status")?.hidden === true);

    if (originalShowModal === undefined) {
      Reflect.deleteProperty(HTMLDivElement.prototype, "showModal");
    } else {
      Object.defineProperty(
        HTMLDivElement.prototype,
        "showModal",
        originalShowModal,
      );
    }
  });
});

function domainRecordOperations() {
  const operations = {
    listDomainRecordTypes: vi.fn().mockResolvedValue({
      schemaVersion: 1,
      recordTypes: [{
        declaringPluginId: "ai.example.records",
        recordTypeId: "example.record.v1",
        declarationDigest:
          "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        stableBraneType: "example.record",
        versionBraneType: "example.record.version",
        hasVersionRelationType: "example.record.has_version",
        recordSchemaId: "example.record.schema.v1",
        fields: [
          { fieldId: "label", valueKind: "text", required: true, minLength: 1, maxLength: 160 },
        ],
        presentations: [
          {
            id: "example.create.v1",
            operation: "create",
            title: "Create example",
            description: "Add one record.",
            fields: [{ name: "label", label: "Label", control: "text" }],
            actionLabel: "Create record",
          },
          {
            id: "example.read.v1",
            operation: "read",
            title: "Record details",
            description: "Inspect this record.",
            fields: [{ name: "label", label: "Label", control: "text" }],
          },
          {
            id: "example.update.v1",
            operation: "update",
            title: "Update example",
            description: "Update this record.",
            fields: [{ name: "label", label: "Label", control: "text" }],
            actionLabel: "Save record",
          },
          {
            id: "example.delete.v1",
            operation: "delete",
            title: "Remove example",
            description: "Remove this record.",
            fields: [],
            actionLabel: "Remove record",
            confirmation: "Confirm removal.",
          },
        ],
      }],
    }),
    queryDomainRecords: vi.fn(),
    readDomainRecord: vi.fn().mockResolvedValue({
      declaringPluginId: "ai.example.records",
      recordTypeId: "example.record.v1",
      declarationDigest:
        "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      recordId: RECORD_ID,
      versionBraneId: "record-version-brane-2",
      revision: 2,
      lifecycleState: "active",
      label: "Example record",
      summary: "Related data",
      createdEventSequence: 1,
      createdAt: "2026-08-29T10:00:00Z",
      changedEventSequence: 2,
      changedAt: "2026-08-29T10:05:00Z",
      corpusRevision: 2,
      document: { label: "Example record" },
    }),
    createDomainRecord: vi.fn(),
    replaceDomainRecord: vi.fn(),
    tombstoneDomainRecord: vi.fn(),
  };
  return operations as typeof operations & DomainRecordOperations;
}

function semanticRecordOperations(sourceBraneId = "message-brane-1") {
  const first = {
    schemaId: "spatial.semantic_record_neighborhood.v2" as const,
    state: "ready" as const,
    focusSessionId: "session-1",
    focusTurnId: null,
    conversationWatermark: 2,
    domainRecordCorpusWatermark: `sha256:${"2".repeat(64)}`,
    providerId:
      "ai.branespace.spatial.local_lexical.semantic_record_v2" as const,
    providerPluginId: "ai.branespace.spatial.local_lexical" as const,
    providerCapabilityName:
      "spatial.semantic_record_neighborhood.rank" as const,
    candidateSnapshotTruncated: false,
    nextCursor: "record-page-2",
    records: [{
      recordTypeId: "example.record.v1",
      recordId: RECORD_ID,
      revision: 2,
      versionBraneId: "record-version-brane-2",
      label: "Example record",
      summary: "Related data",
      updatedAt: "2026-08-29T10:05:00Z",
      sourceEventSequence: 2,
    }],
    edges: [{
      sourceBraneId,
      targetRecordTypeId: "example.record.v1",
      targetRecordId: RECORD_ID,
      targetRevision: 2,
      kind: "semantic_similarity" as const,
      score: 0.91,
      rank: 1,
    }],
  };
  const operations = {
    querySpatialSemanticRecordNeighborhood: vi.fn(),
    queryPagedSpatialSemanticRecordNeighborhood: vi
      .fn<SpatialSemanticRecordOperations["queryPagedSpatialSemanticRecordNeighborhood"]>()
      .mockImplementation(
      async (options: { readonly cursor?: string }) => options.cursor === undefined
        ? first
        : {
            ...first,
            nextCursor: null,
            records: [{
              ...first.records[0]!,
              recordId: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
              versionBraneId: "record-version-brane-3",
              label: "Second record",
              sourceEventSequence: 3,
            }],
            edges: [{
              ...first.edges[0]!,
              targetRecordId: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
              rank: 2,
            }],
          },
    ),
  };
  return operations as typeof operations & SpatialSemanticRecordOperations;
}

function relevanceProjection(
  federationState: "complete" | "partial" | "unavailable",
) {
  return {
    schemaId: "spatial.relevance_record_neighborhood.v1" as const,
    state: "ready" as const,
    federationState,
    focusSessionId: "session-1",
    focusTurnId: null,
    projectionIdentity: `projection-${federationState}`,
    providerId: "relevance.federation.ordinal_rrf_k60.v1" as const,
    providerPluginId: "ai.branespace.core.relevance" as const,
    providerCapabilityName: "relevance.query" as const,
    candidateSnapshotTruncated: false as const,
    nextCursor: null,
    records: [{
      recordTypeId: "example.record.v1",
      recordId: RECORD_ID,
      revision: 2,
      versionBraneId: "record-version-brane-2",
      label: "Example record",
      summary: "Related data",
      updatedAt: "2026-08-29T10:05:00Z",
      sourceEventSequence: 2,
      relevance: {
        sourcePluginId: "ai.example.records",
        authorityId: "ai.example.records/local",
        facetId: "example.record.label.text.v1",
        facetDeclarationDigest: `sha256:${"c".repeat(64)}`,
        federatedRank: 1,
        providers: [{
          routeCoordinateDigest: `sha256:${"d".repeat(64)}`,
          providerId: "ai.example.relevance",
          providerPluginId: "ai.example.relevance",
          providerRuntimeArtifactDigest: `sha256:${"e".repeat(64)}`,
          providerRank: 1,
          algorithmDigest: `sha256:${"f".repeat(64)}`,
          rankingSpaceDigest: `sha256:${"1".repeat(64)}`,
          evidenceTypeId: "example.relevance.evidence.v1",
          evidenceDigest: `sha256:${"2".repeat(64)}`,
        }],
      },
    }],
    edges: [{
      sourceBraneId: "message-brane-old",
      targetRecordTypeId: "example.record.v1",
      targetRecordId: RECORD_ID,
      targetRevision: 2,
      kind: "semantic_similarity" as const,
      score: 1,
      rank: 1,
    }],
  };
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

function mediaQuery(matches: boolean): MediaQueryList {
  return {
    media: "(prefers-reduced-motion: reduce)",
    matches,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(() => true),
  };
}

async function waitFor(predicate: () => boolean): Promise<void> {
  const deadline = Date.now() + 1_000;
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error("Timed out waiting for condition.");
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}
