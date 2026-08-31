import { afterEach, describe, expect, test, vi } from "vitest";

const rendererState = vi.hoisted(() => ({
  projections: [] as Array<{
    readonly satellites?: readonly { readonly id: string }[];
    readonly relations?: readonly { readonly satelliteId: string }[];
  }>,
}));

vi.mock("./threeRenderer", () => ({
  mountThreeSpatialRenderer: vi.fn(async () => ({
    backend: "webgl" as const,
    syncProjection(projection: (typeof rendererState.projections)[number]) {
      rendererState.projections.push(projection);
    },
    captureReaderTransition() {},
    setMode() {},
    setInteraction() {},
    focus: () => true,
    clearFocus() {},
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
} from "../../composition/contracts";
import type { DomainRecordOperations } from "../../contracts/domainRecords";
import type {
  AgenticSpatialSurfaceV2,
  SpatialSemanticRecordOperations,
} from "../../contracts/spatial";
import { createSpatialModule } from "./module";

const disposables: Disposable[] = [];
const RECORD_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

describe("generic record spatial projection", () => {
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
    vi.stubGlobal("matchMedia", vi.fn(() => mediaQuery(false)));
    const originalShowModal = Object.getOwnPropertyDescriptor(
      HTMLDialogElement.prototype,
      "showModal",
    );
    Object.defineProperty(HTMLDialogElement.prototype, "showModal", {
      configurable: true,
      value(this: HTMLDialogElement) {
        this.setAttribute("open", "");
      },
    });

    const domainRecords = domainRecordOperations();
    const semanticRecords = semanticRecordOperations();
    let contribution: ExtensionContribution<AgenticSpatialSurfaceV2> | undefined;
    const module = createSpatialModule({
      domainRecords: () => domainRecords,
      semanticRecords: () => semanticRecords,
      catalogRevision: () => 1,
    });
    const runtime = await module.activate({
      moduleId: "ai.branespace.shell.spatial",
      abortSignal: new AbortController().signal,
      extensions: {
        contribute(candidate) {
          contribution = candidate as ExtensionContribution<AgenticSpatialSurfaceV2>;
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
    const message = document.createElement("article");
    readerRoot.append(message);
    document.body.append(readerRoot, composerRoot);
    let turnId = "turn-1";
    let notifySpatialChange: (() => void) | undefined;
    const surface: AgenticSpatialSurfaceV2 = {
      apiVersion: 2,
      viewId: "view-1",
      readerRoot,
      composerRoot,
      getItems: () => [{
        id: "message-1",
        braneId: "message-brane-1",
        type: "conversation.message",
        role: "user",
        title: "Current question",
        summary: "Show the related record.",
        element: message,
      }],
      getSemanticNeighborhood: () => null,
      getSemanticNeighborhoodFreshness: () => "unavailable",
      getSemanticFocus: () => ({
        sessionId: "session-1",
        turnId,
      }),
      resolveMessageMedia: async () => [],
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

    await waitFor(() => semanticRecords.querySpatialSemanticRecordNeighborhood.mock.calls.length === 1);
    expect(
      semanticRecords.querySpatialSemanticRecordNeighborhood.mock.calls[0]?.[0],
    ).toMatchObject({
      focusSessionId: "session-1",
      maxNeighbors: 24,
    });
    expect(
      semanticRecords.querySpatialSemanticRecordNeighborhood.mock.calls[0]?.[0],
    ).not.toHaveProperty("focusTurnId");
    turnId = "turn-2";
    notifySpatialChange?.();
    await waitFor(() => semanticRecords.querySpatialSemanticRecordNeighborhood.mock.calls.length === 2);
    expect(
      semanticRecords.querySpatialSemanticRecordNeighborhood.mock.calls[1]?.[0],
    ).not.toHaveProperty("focusTurnId");
    notifySpatialChange?.();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(
      semanticRecords.querySpatialSemanticRecordNeighborhood,
    ).toHaveBeenCalledTimes(2);
    await waitFor(() => container.querySelector(".spatial-reader-domain-record-card") !== null);
    const card = container.querySelector<HTMLButtonElement>(
      ".spatial-reader-domain-record-card",
    );
    expect(card?.disabled).toBe(false);
    expect(card?.textContent).toContain("Example record");
    expect(container.querySelector(".spatial-alternative")?.textContent)
      .toContain("Example record");
    expect(rendererState.projections.some((projection) =>
      projection.satellites?.some((item) => item.id.startsWith("domain-record:"))))
      .toBe(true);
    expect(rendererState.projections.some((projection) =>
      projection.relations?.some((item) => item.satelliteId.startsWith("domain-record:"))))
      .toBe(true);

    card?.click();
    await waitFor(() => domainRecords.readDomainRecord.mock.calls.length === 1);
    expect(container.querySelector(".domain-record-dialog")?.textContent)
      .toContain("Record details");

    const mode = [...container.querySelectorAll<HTMLButtonElement>("button")]
      .find((item) => item.textContent === "Enter spatial");
    mode?.click();
    expect(container.querySelector(".spatial-enhancement")?.classList)
      .toContain("spatial-enhancement--full");

    if (originalShowModal === undefined) {
      Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
    } else {
      Object.defineProperty(
        HTMLDialogElement.prototype,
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

function semanticRecordOperations() {
  const operations = {
    querySpatialSemanticRecordNeighborhood: vi.fn().mockResolvedValue({
      schemaId: "spatial.semantic_record_neighborhood.v1",
      state: "ready",
      focusSessionId: "session-1",
      focusTurnId: null,
      conversationWatermark: 2,
      domainRecordCorpusWatermark: `sha256:${"2".repeat(64)}`,
      providerId: "ai.example.semantic.default",
      providerPluginId: "ai.example.semantic",
      providerCapabilityName: "spatial.semantic_record_neighborhood.rank",
      truncated: false,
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
        sourceBraneId: "message-brane-1",
        targetRecordTypeId: "example.record.v1",
        targetRecordId: RECORD_ID,
        targetRevision: 2,
        kind: "semantic_similarity",
        score: 0.91,
        rank: 1,
      }],
    }),
  };
  return operations as typeof operations & SpatialSemanticRecordOperations;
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
