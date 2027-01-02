import { render } from "solid-js/web";
import { createSignal } from "solid-js";
import { afterEach, expect, test, vi } from "vitest";
import { createIndexingController, type IndexingController } from "./controller";
import { IndexingDialog } from "./IndexingDialog";
import type { RelevanceIndex } from "../../contracts/relevance/reindex";
import { ApiClientError } from "../../bridge/transport/apiClient";
import { reviewRebuilds, startReviewedRebuild } from "../system/updateSetup/rebuildReview";

const D = (value: string) => `sha256:${value.repeat(64)}`;
const ready: RelevanceIndex = { sourcePluginId: "example.conversations", ownerPluginId: "example.relevance",
  embeddingProviderId: "example.models", embeddingModelId: "model-a", externalEgress: false,
  state: "ready", needsReindex: false, targetKey: D("a"), confirmationDigest: D("b"),
  jobId: "old-job", completedRevisions: null, totalRevisions: null, canReindex: true };
const changed: RelevanceIndex = { ...ready, state: "needs_reindex", needsReindex: true,
  targetKey: D("c"), confirmationDigest: D("d"), embeddingModelId: "model-b", externalEgress: true };
let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); document.body.replaceChildren(); vi.restoreAllMocks(); vi.useRealTimers(); });

async function mount(initial = ready) {
  let reply = initial;
  const ops = { inspectRelevanceIndexes: vi.fn(async () => [reply]),
    startRelevanceReindex: vi.fn(async () => {
      reply = { ...reply, state: "preparing", jobId: "new-job", needsReindex: false, canReindex: false,
        completedRevisions: 0, totalRevisions: 10 };
      return reply;
    }) };
  let controller!: IndexingController;
  let setEnabled!: (value: boolean) => boolean;
  const permissions = vi.fn(), recovery = vi.fn();
  const root = document.createElement("div"); document.body.append(root);
  dispose = render(() => {
    const [enabled, update] = createSignal(true); setEnabled = update;
    controller = createIndexingController({ relevance: () => ops, memory: () => undefined,
      settings: () => undefined, profiles: () => undefined, providers: async () => [], enabled });
    return <IndexingDialog controller={controller} name={value => value} onPermissions={permissions} onOperationalStatus={recovery} />;
  }, root);
  await vi.waitFor(() => expect(controller.entries().length).toBe(1));
  return { ops, controller, permissions, recovery, setEnabled, reply: (value: RelevanceIndex) => { reply = value; } };
}
const button = (label: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent === label)!;

test("mixed frozen and eligible indexes name the rebuild subset and preserve uncertain recovery", async () => {
  const frozen: RelevanceIndex = { ...ready, state: "outcome_unknown", canReindex: false };
  const eligible: RelevanceIndex = { ...changed, sourcePluginId: "example.records" };
  const state = await mount(frozen);
  state.ops.inspectRelevanceIndexes.mockResolvedValue([frozen, eligible]);
  await state.controller.refresh();
  state.controller.openRelevance();
  expect(button("Reindex now")).toBeUndefined();
  expect(button("Reindex 1 eligible index")).toBeDefined();
  expect(document.body.textContent).toContain("This action rebuilds example.records");
  expect(document.body.textContent).toContain("An earlier indexing attempt remains unconfirmed");
  expect(document.body.textContent).not.toContain("Resolve it before rebuilding");
  expect(document.querySelector('[role="progressbar"]')).toBeNull();
  expect(state.ops.startRelevanceReindex).not.toHaveBeenCalled();
  button("Reindex 1 eligible index").click();
  await vi.waitFor(() => expect(state.ops.startRelevanceReindex).toHaveBeenCalledExactlyOnceWith({
    sourcePluginId: eligible.sourcePluginId, confirmationDigest: eligible.confirmationDigest, confirmed: true,
  }));
  button("Operational status").click();
  expect(state.recovery).toHaveBeenCalledOnce();
  expect(state.controller.opened()).toBe(false);
});

test("saved target changes offer reindex; Later remains visible without starting or reopening", async () => {
  const state = await mount();
  expect(state.controller.opened()).toBe(false);
  await state.controller.refresh(); // Reading an unchanged/inference-only change does nothing.
  expect(state.controller.opened()).toBe(false);
  state.reply(changed);
  await state.controller.refresh();
  expect(state.controller.opened()).toBe(true);
  expect(document.body.textContent).toContain("Provider usage charges may apply");
  button("Later").click();
  await state.controller.refresh();
  expect(state.controller.opened()).toBe(false);
  expect(state.controller.needed()).toHaveLength(1);
  expect(state.ops.startRelevanceReindex).not.toHaveBeenCalled();
  state.reply({ ...changed, targetKey: D("e") });
  await state.controller.refresh();
  expect(state.controller.opened()).toBe(true);
});

test("module action uses the same confirmation and genuine progress; completion stays visible", async () => {
  const state = await mount();
  state.controller.open("example.relevance");
  expect(button("Reindex now")).toBeUndefined();
  button("Rebuild this index again").click();
  await vi.waitFor(() => expect(state.ops.startRelevanceReindex).toHaveBeenCalledOnce());
  expect(state.ops.startRelevanceReindex).toHaveBeenCalledWith({ sourcePluginId: ready.sourcePluginId,
    confirmationDigest: ready.confirmationDigest, confirmed: true });
  await vi.waitFor(() => expect(document.querySelector('[role="progressbar"]')).not.toBeNull());
  expect(document.body.textContent).toContain("0 of 10 source updates");
  button("Close").click();
  state.reply({ ...ready, jobId: "new-job", state: "indexing", canReindex: false, completedRevisions: 6, totalRevisions: 10 });
  await state.controller.refresh();
  state.controller.open("example.relevance");
  expect(document.body.textContent).toContain("6 of 10 source updates");
  state.reply({ ...ready, jobId: "new-job" });
  await state.controller.refresh();
  expect(document.body.textContent).toContain("Index saved");
  expect(button("Later")).toBeUndefined();
  button("Close").click();
  expect(state.controller.opened()).toBe(false);
});

test("permission and frozen outcomes link to their owners and never offer a rebuild", async () => {
  const state = await mount({ ...changed, state: "permission_needed", canReindex: false });
  state.controller.open("example.relevance");
  expect(button("Reindex now")).toBeUndefined();
  button("Open permissions").click(); expect(state.permissions).toHaveBeenCalledOnce();
  state.reply({ ...changed, state: "outcome_unknown", canReindex: false });
  await state.controller.refresh();
  expect(button("Reindex now")).toBeUndefined();
  button("Operational status").click(); expect(state.recovery).toHaveBeenCalledOnce();
});

test("a completed source beside a blocked source offers no bulk restart", async () => {
  const state = await mount();
  state.ops.inspectRelevanceIndexes.mockResolvedValue([ready, { ...changed, sourcePluginId: "erp", state: "permission_needed", canReindex: false }]);
  await state.controller.refresh();
  expect(state.controller.opened()).toBe(false);
  state.controller.openRelevance();
  expect(document.body.textContent).toContain("Index saved");
  expect(document.body.textContent).toContain("Authorization required");
  expect(button("Reindex now")).toBeUndefined();
  expect(button("Reindex 1 eligible index")).toBeUndefined();
  expect(button("Rebuild this index again")).toBeUndefined();
  expect(button("Close")).toBeDefined();
  expect(state.ops.startRelevanceReindex).not.toHaveBeenCalled();
});

test("conversation review includes blocked sources even when no reindex flag or owner is available", async () => {
  const state = await mount({ ...ready, state: "permission_needed", canReindex: false });
  state.controller.openRelevance();
  expect(button("Reindex now")).toBeUndefined();
  button("Open permissions").click();
  expect(state.permissions).toHaveBeenCalledOnce();
  state.reply({ ...ready, state: "unavailable", ownerPluginId: null, canReindex: false });
  await state.controller.refresh();
  expect(document.body.textContent).toContain("Indexing setup is unavailable");
  button("Review indexing setup").click();
  expect(state.permissions).toHaveBeenCalledTimes(2);
  expect(state.ops.startRelevanceReindex).not.toHaveBeenCalled();
});

test("readiness changes invalidate relevance reads but unchanged status and progress polls do not", async () => {
  const state = await mount(changed);
  const initial = state.controller.relevanceRevision();
  await state.controller.refresh();
  expect(state.controller.relevanceRevision()).toBe(initial);
  state.reply({ ...changed, state: "indexing", jobId: "new-job", canReindex: false,
    needsReindex: false, completedRevisions: 1, totalRevisions: 10 });
  await state.controller.refresh();
  const running = state.controller.relevanceRevision();
  expect(running).toBeGreaterThan(initial);
  state.reply({ ...changed, state: "indexing", jobId: "new-job", canReindex: false,
    needsReindex: false, completedRevisions: 8, totalRevisions: 10 });
  await state.controller.refresh();
  expect(state.controller.relevanceRevision()).toBe(running);
  state.reply({ ...ready, jobId: "new-job" });
  await state.controller.refresh();
  expect(state.controller.relevanceRevision()).toBeGreaterThan(running);
});

test("known relevance jobs retain four-second progress reads after the dialog closes", async () => {
  vi.useFakeTimers();
  const state = await mount({ ...ready, state: "indexing", completedRevisions: 1, totalRevisions: 10 });
  state.controller.openRelevance();
  await vi.advanceTimersByTimeAsync(0);
  expect(state.ops.inspectRelevanceIndexes).toHaveBeenCalledTimes(2);
  state.controller.close();
  state.reply({ ...ready, state: "indexing", completedRevisions: 7, totalRevisions: 10 });
  await vi.advanceTimersByTimeAsync(4_000);
  expect(state.ops.inspectRelevanceIndexes).toHaveBeenCalledTimes(3);
  expect(state.controller.entries()[0]!.completed).toBe(7);
  expect(state.controller.opened()).toBe(false);
  state.setEnabled(false);
  await vi.advanceTimersByTimeAsync(30_000);
  expect(state.ops.inspectRelevanceIndexes).toHaveBeenCalledTimes(3);
  expect(state.controller.entries()).toEqual([]);
});

test("a changed target waits for the previous job with indeterminate progress", async () => {
  const state = await mount({ ...changed, state: "settling", canReindex: false });
  state.controller.open("example.relevance");
  expect(document.body.textContent).toContain("Waiting for the previous job");
  expect(document.querySelector('[role="progressbar"]')!.hasAttribute("aria-valuenow")).toBe(false);
  expect(button("Reindex now")).toBeUndefined();
});

test("a lost start reply is reconciled with its original confirmation, never a new target", async () => {
  const state = await mount(changed);
  state.ops.startRelevanceReindex.mockRejectedValueOnce(new Error("lost reply"));
  state.controller.open("example.relevance");
  button("Reindex now").click();
  await vi.waitFor(() => expect(button("Check previous start")).toBeDefined());
  expect(button("Reindex now")).toBeUndefined();
  state.reply({ ...changed, confirmationDigest: D("e") });
  await state.controller.refresh();
  button("Check previous start").click();
  await vi.waitFor(() => expect(state.ops.startRelevanceReindex).toHaveBeenCalledTimes(2));
  expect(state.ops.startRelevanceReindex.mock.calls[1]).toEqual(state.ops.startRelevanceReindex.mock.calls[0]);
});

test("a stale confirmation requires fresh review; losing browser authority closes the dialog", async () => {
  const state = await mount(changed);
  state.ops.startRelevanceReindex.mockRejectedValueOnce(new ApiClientError("changed", "http", 409));
  state.controller.open("example.relevance");
  button("Reindex now").click();
  await vi.waitFor(() => expect(state.controller.error()).toContain("Review the current details"));
  expect(state.controller.uncertain()).toEqual([]);
  state.setEnabled(false);
  expect(state.controller.opened()).toBe(false);
  expect(state.controller.entries()).toEqual([]);
});

test("a pre-start status reply cannot replace the confirmed running job", async () => {
  const state = await mount(changed);
  let release!: (items: RelevanceIndex[]) => void;
  state.ops.inspectRelevanceIndexes.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
  const oldRead = state.controller.refresh();
  const start = state.controller.start(state.controller.entries()[0]!);
  await vi.waitFor(() => expect(state.controller.entries()[0]!.jobId).toBe("new-job"));
  // Hold the next read too, making any stale overwrite directly observable.
  let fresh!: (items: RelevanceIndex[]) => void;
  state.ops.inspectRelevanceIndexes.mockImplementationOnce(() => new Promise(resolve => { fresh = resolve; }));
  release([changed]);
  await oldRead;
  expect(state.controller.entries()[0]!.jobId).toBe("new-job");
  expect(state.controller.entries()[0]!.canStart).toBe(false);
  await vi.waitFor(() => expect(fresh).toBeTypeOf("function"));
  fresh([{ ...ready, jobId: "new-job", state: "indexing", canReindex: false }]);
  await start;
  expect(state.ops.startRelevanceReindex).toHaveBeenCalledOnce();
});

test("refresh after authorization discards an older pending permission read", async () => {
  const state = await mount(ready);
  let release!: (items: RelevanceIndex[]) => void;
  state.ops.inspectRelevanceIndexes.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
  const oldRead = state.controller.refresh();
  let fresh!: (items: RelevanceIndex[]) => void;
  state.ops.inspectRelevanceIndexes.mockImplementationOnce(() => new Promise(resolve => { fresh = resolve; }));
  const afterGrant = state.controller.refresh();
  release([{ ...ready, state: "permission_needed", canReindex: false }]);
  await oldRead;
  expect(state.controller.entries()[0]!.state).toBe("ready");
  await vi.waitFor(() => expect(fresh).toBeTypeOf("function"));
  fresh([ready]);
  await afterGrant;
  expect(state.ops.startRelevanceReindex).not.toHaveBeenCalled();
});

test("consent inspection waits for the latest result if another refresh supersedes it", async () => {
  const state = await mount(ready);
  let release!: (rows: RelevanceIndex[]) => void, publish!: (rows: RelevanceIndex[]) => void;
  state.ops.inspectRelevanceIndexes
    .mockImplementationOnce(() => new Promise(resolve => { release = resolve; }))
    .mockImplementationOnce(() => new Promise(resolve => { publish = resolve; }));
  const observed = state.controller.refreshForReview().then(() => state.controller.entries()[0]!.state);
  const replacement = state.controller.refresh();
  release([ready]);
  await vi.waitFor(() => expect(publish).toBeTypeOf("function"));
  publish([changed]);
  expect(await observed).toBe("needs_reindex");
  await replacement;
});

test("a replacement index authority requires fresh consent even for an identical visible target", async () => {
  const state = await mount(changed);
  const [reviewed] = reviewRebuilds(state.controller, [], ["example.relevance"]);
  state.setEnabled(false);
  state.setEnabled(true);
  expect(await startReviewedRebuild(state.controller, reviewed!, () => true)).toBe("changed");
  expect(state.ops.startRelevanceReindex).not.toHaveBeenCalled();
});

test("workspace updates preserve pending status reads and the open review unless eligibility changes", async () => {
  const [workspace, setWorkspace] = createSignal({ safeMode: false, busy: false, sessionId: "one" });
  let release!: (items: RelevanceIndex[]) => void;
  let signal!: AbortSignal;
  const inspect = vi.fn(async (_options?: { signal?: AbortSignal }) => [ready]);
  inspect.mockImplementationOnce(options => {
    signal = options!.signal!;
    return new Promise(resolve => { release = resolve; });
  });
  const ops = { inspectRelevanceIndexes: inspect, startRelevanceReindex: vi.fn() };
  let controller!: IndexingController;
  const root = document.createElement("div"); document.body.append(root);
  dispose = render(() => {
    controller = createIndexingController({ relevance: () => ops, memory: () => undefined,
      settings: () => undefined, profiles: () => undefined, providers: async () => [],
      enabled: () => !workspace().safeMode });
    return <IndexingDialog controller={controller} name={value => value} onPermissions={() => {}} onOperationalStatus={() => {}} />;
  }, root);
  await vi.waitFor(() => expect(inspect).toHaveBeenCalledOnce());
  setWorkspace(value => ({ ...value, sessionId: "two" }));
  expect(signal.aborted).toBe(false);
  expect(inspect).toHaveBeenCalledOnce();
  release([ready]);
  await vi.waitFor(() => expect(controller.entries()).toHaveLength(1));
  controller.openRelevance();
  await vi.waitFor(() => expect(inspect).toHaveBeenCalledTimes(2));
  ops.startRelevanceReindex.mockRejectedValueOnce(new Error("lost start reply"));
  await controller.start(controller.entries()[0]!);
  expect(controller.uncertain()).toEqual([`relevance:${ready.sourcePluginId}`]);
  const readCount = inspect.mock.calls.length;
  setWorkspace(value => ({ ...value, busy: true }));
  expect(controller.opened()).toBe(true);
  expect(controller.uncertain()).toEqual([`relevance:${ready.sourcePluginId}`]);
  expect(inspect).toHaveBeenCalledTimes(readCount);
  expect(ops.startRelevanceReindex).toHaveBeenCalledOnce();
  setWorkspace(value => ({ ...value, safeMode: true }));
  expect(signal.aborted).toBe(true);
  expect(controller.opened()).toBe(false);
  expect(controller.entries()).toEqual([]);
});

test("a saved relevance index does not prove the latest job completed", async () => {
  const state = await mount();
  state.controller.openRelevance();
  expect(document.body.textContent).toContain("Index saved");
  expect(document.body.textContent).not.toContain("Complete");
  expect(button("Rebuild this index again")).toBeUndefined();
  expect(state.controller.notice.neededCount()).toBe(0);
  state.reply({ ...ready, jobId: null });
  await state.controller.refresh();
  expect(document.body.textContent).toContain("Ready");
  expect(document.body.textContent).not.toContain("Index saved");
  expect(state.ops.startRelevanceReindex).not.toHaveBeenCalled();
});
