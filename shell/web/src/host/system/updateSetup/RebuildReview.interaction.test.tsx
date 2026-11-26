import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import type { UpdatePermissionEntry, UpdatePermissionOperations } from "../../../contracts/plugins/updateSetup";
import type { RelevanceIndex, RelevanceIndexOperations } from "../../../contracts/relevance/reindex";
import { createIndexingController, type IndexingController } from "../../indexing/controller";
import { IndexingDialog } from "../../indexing/IndexingDialog";
import { FinishUpdateSetup } from "./FinishUpdateSetup";
import { createUpdateSetupController, type UpdateSetupController } from "./controller";

const ready: RelevanceIndex = { sourcePluginId: "conversations", ownerPluginId: "vector", embeddingProviderId: "embed",
  embeddingModelId: "embeddings-v2", state: "ready", needsReindex: false, canReindex: true,
  targetKey: "target", confirmationDigest: "reviewed", externalEgress: false, jobId: "previous", completedRevisions: null, totalRevisions: null };
const needed: RelevanceIndex = { ...ready, sourcePluginId: "records", state: "needs_reindex", needsReindex: true, externalEgress: true, totalRevisions: 8 };
const permissionRequired: RelevanceIndex = { ...needed, state: "permission_needed", canReindex: false, jobId: null, totalRevisions: null };
function source(id: string, label: string, state: UpdatePermissionEntry["state"] = "ready"): UpdatePermissionEntry {
  return { ownerKind: "semantic_indexing", ownerKey: "semantic_indexing:" + id, displayName: label, state, reasonCode: null,
    target: { kind: "semantic_indexing", sourcePluginId: id, pluginId: null, profileId: null, profileRevision: null, family: null,
      connectionId: null, connectionTypeId: null, focusSessionId: null, focusTurnId: null }, requirements: [] };
}
const conversations = source("conversations", "Core Conversations");
const records = source("records", "Simple ERP");
const button = (name: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].find(node => node.textContent?.trim() === name);
const rebuilds = () => document.querySelector<HTMLElement>('section[aria-label="Search index rebuilds"]');
let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); document.body.replaceChildren(); localStorage.clear(); });

async function mount(initial: RelevanceIndex[], owners: UpdatePermissionEntry[]) {
  let entries = initial;
  const set = (next: RelevanceIndex) => { entries = entries.map(row => row.sourcePluginId === next.sourcePluginId ? next : row); };
  const inspectRelevanceIndexes = vi.fn(async () => entries);
  const startRelevanceReindex = vi.fn<RelevanceIndexOperations["startRelevanceReindex"]>(async ({ sourcePluginId }) => {
    const next: RelevanceIndex = { ...entries.find(row => row.sourcePluginId === sourcePluginId)!, state: "preparing", jobId: "new-job",
      canReindex: false, needsReindex: false, completedRevisions: 0, totalRevisions: 8 };
    set(next); return next;
  });
  const relevance = { inspectRelevanceIndexes, startRelevanceReindex };
  const review = vi.fn(async () => ({ reviewId: "review", expiresInSeconds: 120, setupComplete: owners.every(row => row.state === "ready"), entries: owners }));
  const authorize = vi.fn<UpdatePermissionOperations["authorize"]>(async ({ ownerKey }) => ({ ownerKey, state: "authorized" }));
  const operations = { permissions: { review, authorize }, inspectUpdateSetup: vi.fn(async () => ({ complete: true, checkedOwnerCount: owners.length,
    items: owners.map(owner => ({ ...owner, ownerId: owner.target.sourcePluginId!, state: "ready" as const, reasonCodes: [], dependencyPluginIds: ["models"] })) })) };
  let indexes!: IndexingController, setup!: UpdateSetupController;
  const host = document.createElement("div"); document.body.append(host);
  dispose = render(() => {
    indexes = createIndexingController({ relevance: () => relevance, memory: () => undefined, settings: () => undefined,
      profiles: () => undefined, providers: async () => [], enabled: () => true, reviewedWithUpdate: entry => setup.coversIndexReview(entry) });
    setup = createUpdateSetupController({ indexes, operations: () => operations, controls: () => undefined, enabled: () => true,
      preferenceScope: () => "scratch", focus: () => undefined, onOpen: async () => {} });
    return <><FinishUpdateSetup controller={setup} /><IndexingDialog controller={indexes} name={id => id} onPermissions={() => {}} onOperationalStatus={() => {}} /></>;
  }, host);
  await indexes.refresh();
  setup.open(["models"]);
  await vi.waitFor(() => expect(setup.busy()).toBe(false));
  return { setup, indexes, set, startRelevanceReindex, inspectRelevanceIndexes, authorize, review };
}

test("one approval starts only the affected rebuild and reports the owner's live counts", async () => {
  const state = await mount([ready, needed, { ...needed, sourcePluginId: "unrelated" }], [conversations, records]);
  expect(state.setup.opened()).toBe(true);
  expect(rebuilds()?.textContent).toContain("Rebuild Simple ERP");
  expect(rebuilds()?.textContent).toContain("8 source updates");
  expect(rebuilds()?.textContent).toContain("embeddings-v2");
  expect(rebuilds()?.textContent).toContain("Usage charges");
  expect(rebuilds()?.textContent).not.toMatch(/Core Conversations|unrelated/);
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
  const approve = button("Approve selected changes")!;
  approve.click(); approve.click();
  await vi.waitFor(() => expect(state.setup.permissions.phase()).toBe("complete"));
  expect(state.startRelevanceReindex).toHaveBeenCalledExactlyOnceWith({ sourcePluginId: "records", confirmationDigest: "reviewed", confirmed: true });
  expect(state.authorize).not.toHaveBeenCalled();
  expect(state.indexes.opened()).toBe(false);
  state.set({ ...needed, state: "indexing", needsReindex: false, canReindex: false, jobId: "new-job", completedRevisions: 3 });
  await state.indexes.refresh();
  expect(rebuilds()?.textContent).toContain("3 of 8 source updates");
  expect(rebuilds()?.querySelector('[role="progressbar"]')?.getAttribute("aria-valuenow")).toBe("3");
  button("Done")!.click();
  await vi.waitFor(() => expect(state.setup.opened()).toBe(false));
  state.setup.open();
  await vi.waitFor(() => expect(rebuilds()?.textContent).toContain("3 of 8"));
  expect(button("Approve selected changes")).toBeUndefined();
  state.set({ ...ready, sourcePluginId: "records", jobId: "new-job" });
  await state.indexes.refresh();
  expect(rebuilds()?.textContent).toContain("Complete");
  expect(state.startRelevanceReindex).toHaveBeenCalledTimes(1);
});

test("a compatible or inference-only update silently retires without rebuilding", async () => {
  const incremental = { ...ready, sourcePluginId: "records", state: "indexing" as const, canReindex: false, jobId: "ordinary-index-update" };
  const state = await mount([ready, incremental, { ...needed, sourcePluginId: "unrelated" }], [conversations, records]);
  expect(state.setup.opened()).toBe(false);
  expect(state.setup.hasPendingUpdate()).toBe(false);
  expect(state.indexes.opened()).toBe(false);
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
});

test("new index work reported while the final review is open keeps the update pending", async () => {
  const state = await mount([{ ...ready, sourcePluginId: "records" }], [records]);
  state.setup.chooseUpdate(["models"]);
  await vi.waitFor(() => expect(button("Done")).toBeDefined());
  expect(state.setup.hasPendingUpdate()).toBe(false);
  state.set(needed);
  await state.indexes.refresh();
  const reads = state.inspectRelevanceIndexes.mock.calls.length;
  await state.setup.finishReview();
  expect(state.inspectRelevanceIndexes.mock.calls.length).toBeGreaterThan(reads);
  expect(state.setup.hasPendingUpdate()).toBe(true);
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
});

test("a confirmed start releases the dialog even while progress is still loading", async () => {
  const state = await mount([needed], [records]);
  let publish!: (value: RelevanceIndex[]) => void;
  state.inspectRelevanceIndexes.mockResolvedValueOnce([needed]).mockImplementationOnce(() => new Promise(resolve => { publish = resolve; }));
  button("Approve selected changes")!.click();
  await vi.waitFor(() => expect(state.setup.permissions.phase()).toBe("complete"));
  expect(rebuilds()?.textContent).toContain("Preparing");
  expect(button("Done")).toBeDefined();
  expect(state.startRelevanceReindex).toHaveBeenCalledOnce();
  publish([{ ...ready, sourcePluginId: "records", jobId: "new-job" }]);
  await vi.waitFor(() => expect(rebuilds()?.textContent).toContain("Complete"));
});

test("one approval starts two required rebuilds and skips a completed third source", async () => {
  const second = { ...needed, sourcePluginId: "notes", totalRevisions: null, confirmationDigest: "notes-reviewed" };
  const state = await mount([ready, needed, second], [conversations, records, source("notes", "Notes")]);
  expect(rebuilds()?.querySelectorAll('input:checked')).toHaveLength(2);
  button("Approve selected changes")!.click();
  await vi.waitFor(() => expect(state.setup.permissions.phase()).toBe("complete"));
  expect(state.startRelevanceReindex.mock.calls.map(([request]) => [request.sourcePluginId, request.confirmationDigest]))
    .toEqual([["records", "reviewed"], ["notes", "notes-reviewed"]]);
  expect(rebuilds()?.querySelectorAll('[role="progressbar"]')).toHaveLength(2);
});

test("an unavailable affected index stays in the review until its owner can report", async () => {
  const unavailable: RelevanceIndex = { ...ready, sourcePluginId: "records", state: "unavailable", targetKey: null,
    confirmationDigest: null, canReindex: false, jobId: null };
  const state = await mount([unavailable], [records]);
  expect(state.setup.opened()).toBe(true);
  expect(state.setup.hasPendingUpdate()).toBe(true);
  expect(button("Check indexes again")).toBeDefined();
  state.setup.backFromPermissions();
  await vi.waitFor(() => expect(state.setup.busy()).toBe(false));
  expect(document.body.textContent).not.toContain("Setup is ready");
  state.set(needed);
  button("Review search indexes")!.click();
  await vi.waitFor(() => expect(button("Approve selected changes")).toBeDefined());
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
});

test("a source waiting for settings has one actionable explanation and an independent outage stays visible", async () => {
  const unavailable = { ...ready, sourcePluginId: "records", state: "unavailable" as const, canReindex: false };
  const waiting = { ...records, state: "needs_attention" as const, reasonCode: "settings_review_required" };
  const state = await mount([unavailable, ready], [waiting, conversations]);
  expect(document.body.textContent).toContain("Save the reviewed module settings to check this index.");
  expect(button("Check indexes again")).toBeUndefined();
  state.set({ ...ready, state: "unavailable", canReindex: false });
  await state.setup.permissions.startReview();
  expect(button("Check indexes again")).toBeDefined();
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
});

test("a model change observed before approval replaces the stale choice in the same review", async () => {
  const state = await mount([needed], [records]);
  state.set({ ...needed, embeddingModelId: "new-target", targetKey: "new", confirmationDigest: "new-review" });
  await state.indexes.refresh();
  expect(button("Approve selected changes")).toBeUndefined();
  button("Check indexes again")!.click();
  await vi.waitFor(() => expect(rebuilds()?.textContent).toContain("new-target"));
  expect(rebuilds()?.querySelector('input:checked')).toBeTruthy();
  button("Approve selected changes")!.click();
  await vi.waitFor(() => expect(state.setup.permissions.phase()).toBe("complete"));
  expect(state.startRelevanceReindex).toHaveBeenCalledExactlyOnceWith({ sourcePluginId: "records", confirmationDigest: "new-review", confirmed: true });
});

test("a reviewed maintenance grant and its dependent rebuild share the approval", async () => {
  const state = await mount([permissionRequired], [source("records", "Simple ERP", "eligible")]);
  expect(state.setup.permissions.selected()).toHaveLength(2);
  expect(rebuilds()?.textContent).not.toContain("source updates");
  state.authorize.mockImplementationOnce(async ({ ownerKey }) => { state.set(needed); return { ownerKey, state: "authorized" }; });
  button("Approve selected changes")!.click();
  await vi.waitFor(() => expect(state.setup.permissions.phase()).toBe("complete"));
  expect(state.authorize).toHaveBeenCalledOnce();
  expect(state.startRelevanceReindex).toHaveBeenCalledOnce();
  expect(state.authorize.mock.invocationCallOrder[0]!).toBeLessThan(state.startRelevanceReindex.mock.invocationCallOrder[0]!);
  expect(state.indexes.opened()).toBe(false);
});

test("an index finished by another window is skipped on the final owner check", async () => {
  const state = await mount([needed], [records]);
  state.set({ ...ready, sourcePluginId: "records" });
  button("Approve selected changes")!.click();
  await vi.waitFor(() => expect(state.setup.permissions.phase()).toBe("complete"));
  expect(rebuilds()?.textContent).toContain("Complete");
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
});

test("a completed index drops out of the approval count on a live refresh", async () => {
  const state = await mount([needed], [records]);
  state.set({ ...ready, sourcePluginId: "records", externalEgress: true });
  await state.indexes.refresh();
  expect(button("Approve selected changes")).toBeUndefined();
  expect(rebuilds()?.querySelector('input[type="checkbox"]')).toBeNull();
  expect(rebuilds()?.textContent).toContain("Complete");
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
});

test("a running job awaiting permission can resume without another rebuild approval", async () => {
  const state = await mount([{ ...permissionRequired, jobId: "unfinished" }], [source("records", "Simple ERP", "eligible")]);
  expect(state.setup.permissions.selected()).toEqual([records.ownerKey]);
  expect(rebuilds()?.querySelector('input[type="checkbox"]')).toBeNull();
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
});

test("a changed confirmation requires fresh review, and an unconfirmed start is never replayed", async () => {
  const state = await mount([needed], [records]);
  state.set({ ...needed, confirmationDigest: "different" });
  button("Approve selected changes")!.click();
  await vi.waitFor(() => expect(state.setup.permissions.phase()).toBe("stopped"));
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
  await state.setup.permissions.startReview();
  state.startRelevanceReindex.mockRejectedValueOnce(new Error("lost response"));
  button("Approve selected changes")!.click();
  await vi.waitFor(() => expect(state.setup.permissions.phase()).toBe("stopped"));
  expect(rebuilds()?.textContent).toContain("Start unconfirmed");
  await state.setup.permissions.startReview();
  expect(state.setup.permissions.selected()).toEqual([]);
  expect(button("Approve selected changes")).toBeUndefined();
  expect(state.startRelevanceReindex).toHaveBeenCalledOnce();
});

test("deselecting a rebuild renews access alone and preserves the rebuild for later", async () => {
  const owners = [source("records", "Simple ERP", "eligible")];
  const state = await mount([permissionRequired], owners);
  rebuilds()!.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
  expect(state.setup.permissions.selected()).toEqual([owners[0]!.ownerKey]);
  state.authorize.mockImplementationOnce(async ({ ownerKey }) => { state.set(needed); owners[0] = records; return { ownerKey, state: "authorized" }; });
  button("Approve selected changes")!.click();
  await vi.waitFor(() => expect(state.review).toHaveBeenCalledTimes(2));
  await vi.waitFor(() => expect(state.setup.permissions.phase()).toBe("review"));
  expect(state.setup.permissions.selected()).toEqual([]);
  expect(state.indexes.opened()).toBe(false);
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
  await state.setup.finishReview();
  expect(state.setup.hasPendingUpdate()).toBe(true);
});

test("deferring an update keeps its rebuild in the same review when access becomes available", async () => {
  const unrelated = { ...permissionRequired, sourcePluginId: "notes" };
  const state = await mount([permissionRequired, unrelated], [source("records", "Simple ERP", "eligible")]);
  state.setup.close();
  state.set(needed);
  await state.indexes.refresh();
  expect(state.indexes.opened()).toBe(false);
  expect(state.setup.hasPendingUpdate()).toBe(true);
  expect(state.startRelevanceReindex).not.toHaveBeenCalled();
  state.set({ ...needed, sourcePluginId: "notes" });
  await state.indexes.refresh();
  expect(state.indexes.opened()).toBe(true);
  expect(state.indexes.selected().map(row => row.source)).toEqual(["notes"]);
});
