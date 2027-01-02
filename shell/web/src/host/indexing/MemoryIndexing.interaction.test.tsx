import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import type { MemoryRebuildPreview } from "../../contracts/memory/memoryRebuild";
import type { SequentialCompositionPresetV1 } from "../../contracts/onboarding/onboarding";
import { createIndexingController, type IndexingController } from "./controller";
import { IndexingDialog } from "./IndexingDialog";
import { indexCheckFailed, reviewRebuilds, startReviewedRebuild } from "../system/updateSetup/rebuildReview";
import type { AgenticProvider } from "../../contracts/agents/agentic";

const digest = `sha256:${"a".repeat(64)}`;
const profile: SequentialCompositionPresetV1 = {
  family: "agent.run.composition_preset.sequential_trusted_host.v1",
  executionProfile: "agent.run.sequential.trusted_host.v1",
  presetId: "p1", displayName: "Agent", revision: "p1-r1", availability: "available", availabilityReason: null,
  agentProviderId: "engine", agentProviderPluginId: "example.engine",
  modelProviderId: "inference", modelProviderPluginId: "example.models", modelId: "chat-a",
  memoryMode: "bound", memoryPluginId: "example.memory", memoryRecallProviderId: "recall",
  memoryObserveProviderId: "observe", memoryScopeId: "personal", computerResourceReference: "computer",
  imageGenerationProviderId: null, imageGenerationProviderPluginId: null, imageGenerationModelId: null,
  webSearchProviderId: null, webSearchProviderPluginId: null, webSearchModelId: null,
};
const compatible: MemoryRebuildPreview = { resultState: "compatible", approvalDigest: digest,
  sourceModelId: "embed-a", targetProviderId: "example.embed", targetModelId: "embed-a",
  externalEgress: true, latestJobId: null, jobId: null, jobState: null };
let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); document.body.replaceChildren(); vi.restoreAllMocks(); vi.useRealTimers(); });

async function setup() {
  let preview = compatible, revision = "settings-1";
  const memory = {
    previewMemoryRebuild: vi.fn(async (_request: { memoryScopeId: string }) => preview),
    startMemoryRebuild: vi.fn(async (): Promise<MemoryRebuildPreview> => {
      preview = { ...preview, latestJobId: "memory-job" };
      return { ...preview, resultState: "queued", jobId: "memory-job", jobState: "queued" };
    }),
    memoryRebuildStatus: vi.fn(async () => ({ jobId: "memory-job", jobState: "running", authorizationState: "active" })),
    cancelMemoryRebuild: vi.fn(async () => {}),
  };
  const profiles = { listSequentialCompositionPresets: vi.fn(async (_options?: { signal?: AbortSignal }) => ({ defaultPresetId: profile.presetId,
    presets: [profile, { ...profile, presetId: "p2", modelId: "chat-b" }] })) };
  const settings = { listPluginSettings: vi.fn(async () => ({ limit: 100, returnedCount: 1,
    snapshots: [{ pluginId: "example.memory", pluginVersion: "1", manifestDigest: digest, revision,
      createdAt: "now", updatedAt: "now", settings: { opaque_plugin_owned_value: "not interpreted" } }] })) };
  const relevance = { inspectRelevanceIndexes: vi.fn(async () => []), startRelevanceReindex: vi.fn() };
  const providers = vi.fn(async (): Promise<readonly AgenticProvider[]> => [
    { providerId: "example.revectorize", providerPluginId: "example.memory", capabilityName: "memory.revectorize", riskClass: "local_mutation" },
    { providerId: "example.embed", providerPluginId: "example.embedding", capabilityName: "model.embed", riskClass: "high" },
  ]);
  let controller!: IndexingController;
  const container = document.createElement("div"); document.body.append(container);
  dispose = render(() => {
    controller = createIndexingController({ relevance: () => relevance, memory: () => memory,
      settings: () => settings, profiles: () => profiles, enabled: () => true,
      providers });
    return <IndexingDialog controller={controller} name={value => value} onPermissions={() => {}} onOperationalStatus={() => {}} />;
  }, container);
  await vi.waitFor(() => expect(controller.entries()).toHaveLength(1));
  return { controller, memory, relevance, profiles, settings, providers,
    saved(value: MemoryRebuildPreview, version = revision) { preview = value; revision = version; } };
}

test("Memory owners determine compatibility; profiles sharing a collection produce one reindex", async () => {
  const state = await setup();
  expect(state.memory.previewMemoryRebuild).toHaveBeenCalledTimes(1);
  expect(state.controller.opened()).toBe(false);
  const needed = { ...compatible, resultState: "ready", targetModelId: "embed-b" };
  state.saved(needed, "settings-2");
  await state.controller.refresh();
  expect(state.controller.opened()).toBe(true);
  expect(state.controller.needed()).toHaveLength(1);
  expect(state.memory.startMemoryRebuild).not.toHaveBeenCalled();
  state.controller.close();
  // Unrelated plugin settings and inference-only profile edits do not repeat the offer.
  state.saved(needed, "settings-3");
  state.profiles.listSequentialCompositionPresets.mockResolvedValue({ defaultPresetId: "p1",
    presets: [{ ...profile, modelId: "chat-c" }] });
  await state.controller.refresh();
  expect(state.controller.opened()).toBe(false);
  state.controller.open("example.memory");
  await state.controller.start(state.controller.selected()[0]!);
  expect(state.memory.startMemoryRebuild).toHaveBeenCalledWith({ memoryProviderId: "example.revectorize",
    memoryScopeId: "personal", expectedSettingsRevision: "settings-3", approvalDigest: digest,
    actionId: expect.any(String) });
  expect(state.relevance.startRelevanceReindex).not.toHaveBeenCalled();
  const progress = document.querySelector('[role="progressbar"]');
  expect(progress).not.toBeNull();
  expect(progress!.hasAttribute("aria-valuenow")).toBe(false);
});

test("idle reconciliation reads the full inventory every thirty seconds, not every four", async () => {
  vi.useFakeTimers();
  const state = await setup();
  await vi.advanceTimersByTimeAsync(4_000);
  expect(state.profiles.listSequentialCompositionPresets).toHaveBeenCalledOnce();
  expect(state.settings.listPluginSettings).toHaveBeenCalledOnce();
  expect(state.providers).toHaveBeenCalledOnce();
  expect(state.memory.previewMemoryRebuild).toHaveBeenCalledOnce();
  state.saved({ ...compatible, resultState: "ready", targetModelId: "external-change" }, "settings-2");
  await vi.advanceTimersByTimeAsync(26_000);
  expect(state.profiles.listSequentialCompositionPresets).toHaveBeenCalledTimes(2);
  expect(state.controller.needed()).toHaveLength(1);
  expect(state.memory.startMemoryRebuild).not.toHaveBeenCalled();
});

test("update approval binds a shared Memory collection to its registered embedding plugin and saved revision", async () => {
  const state = await setup();
  const changed = { ...compatible, resultState: "ready", targetModelId: "different-vector-space" };
  state.saved(changed, "revision-1");
  await state.controller.refresh();
  expect(reviewRebuilds(state.controller, [], ["example.models"])).toEqual([]);
  const rows = reviewRebuilds(state.controller, [], ["example.embedding"]);
  expect(rows).toHaveLength(1);
  expect(rows[0]).toMatchObject({ selectable: true, entry: { source: "Memory · personal", external: true, total: null } });
  state.saved(changed, "revision-2");
  expect(await startReviewedRebuild(state.controller, rows[0]!, () => true)).toBe("changed");
  expect(state.memory.startMemoryRebuild).not.toHaveBeenCalled();
  const [fresh] = reviewRebuilds(state.controller, [], ["example.embedding"]);
  expect(await startReviewedRebuild(state.controller, fresh!, () => true)).toBe("started");
  expect(state.memory.startMemoryRebuild).toHaveBeenCalledExactlyOnceWith({
    memoryProviderId: "example.revectorize", memoryScopeId: "personal", expectedSettingsRevision: "revision-2",
    approvalDigest: digest, actionId: expect.any(String),
  });
});

test("running Memory jobs use status reads, then refresh the complete inventory on completion", async () => {
  vi.useFakeTimers();
  const state = await setup();
  state.saved({ ...compatible, resultState: "in_progress", jobId: "memory-job", jobState: "running" });
  await state.controller.refresh();
  await vi.advanceTimersByTimeAsync(8_000);
  expect(state.memory.memoryRebuildStatus).toHaveBeenCalledTimes(3);
  expect(state.profiles.listSequentialCompositionPresets).toHaveBeenCalledTimes(2);
  expect(state.settings.listPluginSettings).toHaveBeenCalledTimes(2);
  expect(state.providers).toHaveBeenCalledTimes(2);
  expect(state.memory.previewMemoryRebuild).toHaveBeenCalledTimes(2);
  expect(state.relevance.inspectRelevanceIndexes).toHaveBeenCalledTimes(2);
  state.memory.memoryRebuildStatus.mockResolvedValue({ jobId: "memory-job", jobState: "completed", authorizationState: "active" });
  state.saved(compatible);
  await vi.advanceTimersByTimeAsync(4_001);
  expect(state.profiles.listSequentialCompositionPresets).toHaveBeenCalledTimes(3);
  expect(state.controller.entries()[0]!.state).toBe("ready");
  expect(state.memory.startMemoryRebuild).not.toHaveBeenCalled();
  state.controller.close();
  await vi.advanceTimersByTimeAsync(4_000);
  expect(state.profiles.listSequentialCompositionPresets).toHaveBeenCalledTimes(3);
});

test("disposal aborts inventory reads and never starts later Memory observations", async () => {
  const state = await setup();
  let release!: () => void;
  state.providers.mockImplementationOnce(() => new Promise(resolve => { release = () => resolve([]); }));
  const reading = state.controller.refresh();
  const signal = state.profiles.listSequentialCompositionPresets.mock.calls.at(-1)?.[0]?.signal;
  expect(signal?.aborted).toBe(false);
  dispose?.(); dispose = undefined;
  expect(signal?.aborted).toBe(true);
  release();
  await reading;
  expect(state.memory.previewMemoryRebuild).toHaveBeenCalledOnce();
});

test("local refreshes coalesce behind a pending progress read and supersede its snapshot", async () => {
  vi.useFakeTimers();
  const state = await setup();
  state.saved({ ...compatible, resultState: "in_progress", jobId: "memory-job", jobState: "running" });
  await state.controller.refresh();
  let release!: () => void;
  state.memory.memoryRebuildStatus.mockImplementationOnce(() => new Promise(resolve => {
    release = () => resolve({ jobId: "memory-job", jobState: "completed", authorizationState: "active" });
  }));
  await vi.advanceTimersByTimeAsync(4_000);
  state.saved(compatible);
  const first = state.controller.refresh(), second = state.controller.refresh();
  expect(state.profiles.listSequentialCompositionPresets).toHaveBeenCalledTimes(2);
  release();
  await Promise.all([first, second]);
  expect(state.profiles.listSequentialCompositionPresets).toHaveBeenCalledTimes(3);
  expect(state.controller.entries()[0]!.state).toBe("ready");
});

test("an owner-reported compatibility change offers a rebuild even with the same model name", async () => {
  const state = await setup();
  state.saved({ ...compatible, resultState: "ready" }, "settings-2");
  await state.controller.refresh();
  expect(state.controller.opened()).toBe(true);
  expect(state.controller.needed()).toHaveLength(1);
});

test("a Memory inspection failure disables stale actions without blocking relevance inspection", async () => {
  const state = await setup();
  state.memory.previewMemoryRebuild.mockRejectedValueOnce(new Error("owner unavailable"));
  await state.controller.refresh();
  expect(state.relevance.inspectRelevanceIndexes).toHaveBeenCalledTimes(2);
  expect(state.controller.entries()[0]!.canStart).toBe(false);
  expect(state.controller.entries()[0]!.state).toBe("unavailable");
  expect(state.controller.error()).toContain("could not be inspected");
  await state.controller.refresh();
  expect(state.controller.error()).toBeUndefined();
  expect(state.controller.entries()[0]!.state).toBe("ready");
});

test("a failed collection preserves healthy peers and recovers independently", async () => {
  const state = await setup();
  state.profiles.listSequentialCompositionPresets.mockResolvedValue({ defaultPresetId: profile.presetId,
    presets: [profile, { ...profile, presetId: "p2", memoryScopeId: "work" }] });
  const needed = { ...compatible, resultState: "ready", targetModelId: "embed-b" };
  state.memory.previewMemoryRebuild.mockResolvedValue(needed);
  await state.controller.refresh();
  expect(state.controller.entries().filter(item => item.canStart)).toHaveLength(2);
  state.memory.previewMemoryRebuild.mockImplementation(async (request) => {
    if (request.memoryScopeId === "work") throw new Error("work collection unavailable");
    return needed;
  });
  await state.controller.refresh();
  const entries = state.controller.entries();
  expect(entries.find(item => item.source === "Memory · personal")?.canStart).toBe(true);
  const failed = entries.find(item => item.source === "Memory · work")!;
  expect(failed.canStart).toBe(false);
  expect(failed.state).toBe("unavailable");
  expect(failed.model).toBe("embed-b");
  state.memory.previewMemoryRebuild.mockResolvedValue(needed);
  await state.controller.refresh();
  expect(state.controller.entries().filter(item => item.canStart)).toHaveLength(2);
  expect(state.controller.error()).toBeUndefined();
});

test("an unavailable collection remains identifiable on its first inspection", async () => {
  const state = await setup();
  state.profiles.listSequentialCompositionPresets.mockResolvedValue({ defaultPresetId: profile.presetId,
    presets: [{ ...profile, memoryScopeId: "new-collection" }] });
  state.memory.previewMemoryRebuild.mockRejectedValueOnce(new Error("unavailable"));
  await state.controller.refresh();
  expect(state.controller.forOwner("example.memory")).toHaveLength(1);
  const entry = state.controller.entries()[0]!;
  expect(entry.source).toBe("Memory · new-collection");
  expect(entry.state).toBe("unavailable");
  expect(entry.canStart).toBe(false);
  expect(indexCheckFailed(state.controller, [], ["example.embedding"])).toBe(true);
  expect(indexCheckFailed(state.controller, [], ["example.models"])).toBe(false);
  expect(reviewRebuilds(state.controller, [], ["example.embedding"])).toEqual([]);
});

test("a definite Memory settings conflict asks for fresh review instead of an uncertain retry", async () => {
  const state = await setup();
  state.saved({ ...compatible, resultState: "ready", targetModelId: "embed-b" });
  await state.controller.refresh();
  state.memory.startMemoryRebuild.mockResolvedValueOnce({ ...compatible,
    resultState: "revision_conflict", approvalDigest: null });
  await state.controller.start(state.controller.entries()[0]!);
  expect(state.controller.uncertain()).toEqual([]);
  expect(state.controller.error()).toContain("Review the current details");
  expect(state.memory.startMemoryRebuild).toHaveBeenCalledOnce();
});

test.each([
  ["outcome_unknown", "tentative-job", "queued", "unknown"],
  ["authority_denied", null, null, "changed"],
  ["no_generation", null, null, "current"],
  ["duplicate_completed", "saved-job", "queued", "started"],
  ["duplicate_completed", "saved-job", "completed", "current"],
] as const)("Memory start reports %s with job state %s/%s as %s", async (resultState, jobId, jobState, outcome) => {
  const state = await setup();
  state.saved({ ...compatible, resultState: "ready", targetModelId: "embed-b" });
  await state.controller.refresh();
  const [row] = reviewRebuilds(state.controller, [], ["example.embedding"]);
  state.memory.startMemoryRebuild.mockResolvedValueOnce({ ...compatible, resultState, jobId, jobState });
  expect(await startReviewedRebuild(state.controller, row!, () => true)).toBe(outcome);
  expect(state.controller.uncertain()).toEqual(outcome === "unknown" ? [row!.entry.id] : []);
  expect(state.memory.startMemoryRebuild).toHaveBeenCalledOnce();
});

test("a provisional Memory job is reconciled only by its own saved job", async () => {
  const state = await setup();
  const changed = { ...compatible, resultState: "ready", targetModelId: "embed-b" };
  state.saved(changed);
  await state.controller.refresh();
  const [row] = reviewRebuilds(state.controller, [], ["example.embedding"]);
  state.memory.startMemoryRebuild.mockResolvedValueOnce({ ...changed, resultState: "outcome_unknown", jobId: "possible", jobState: "queued" });
  expect(await startReviewedRebuild(state.controller, row!, () => true)).toBe("unknown");
  state.saved({ ...changed, latestJobId: "another" });
  await state.controller.refresh();
  expect(state.controller.uncertain()).toContain(row!.entry.id);
  state.saved({ ...changed, latestJobId: "possible" });
  await state.controller.refresh();
  expect(state.controller.uncertain()).toEqual([]);
  expect(state.memory.startMemoryRebuild).toHaveBeenCalledOnce();
});

test("a Memory owner returning unavailable keeps its last embedding destination in scope", async () => {
  const state = await setup();
  state.saved({ ...compatible, resultState: "unavailable", approvalDigest: null, targetProviderId: null, targetModelId: null });
  await state.controller.refresh();
  expect(indexCheckFailed(state.controller, [], ["example.embedding"])).toBe(true);
  expect(indexCheckFailed(state.controller, [], ["example.models"])).toBe(false);
  expect(state.controller.entries()[0]?.canStart).toBe(false);
  state.saved(compatible);
  await state.controller.refresh();
  expect(indexCheckFailed(state.controller, [], ["example.embedding"])).toBe(false);
  expect(state.memory.startMemoryRebuild).not.toHaveBeenCalled();
});

test("an empty collection on the final check needs no rebuild", async () => {
  const state = await setup();
  state.saved({ ...compatible, resultState: "ready", targetModelId: "embed-b" });
  await state.controller.refresh();
  const [row] = reviewRebuilds(state.controller, [], ["example.embedding"]);
  state.saved({ ...compatible, resultState: "no_generation", approvalDigest: null, targetProviderId: null, targetModelId: null });
  expect(await startReviewedRebuild(state.controller, row!, () => true)).toBe("current");
  expect(state.memory.startMemoryRebuild).not.toHaveBeenCalled();
});

test("Memory compatibility with a prior job keeps its existing completion and consent", async () => {
  const state = await setup();
  state.memory.memoryRebuildStatus.mockResolvedValue({
    jobId: "memory-job", jobState: "completed", authorizationState: "active",
  });
  state.saved({ ...compatible, latestJobId: "memory-job" });
  state.controller.open("example.memory");
  await state.controller.refresh();
  expect(document.body.textContent).toContain("Complete");
  expect(document.body.textContent).not.toContain("Index saved");
  expect(state.memory.startMemoryRebuild).not.toHaveBeenCalled();
  expect(state.relevance.startRelevanceReindex).not.toHaveBeenCalled();
});
