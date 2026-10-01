import type { IndexingNoticeSource } from "../../contracts/relevance/recovery";
import { ApiClientError } from "../../bridge/transport/apiClient";
import { createEffect, createMemo, createSignal, onCleanup, untrack } from "solid-js";
import type { RelevanceIndexOperations, RelevanceIndex } from "../../contracts/relevance/reindex";
import type { MemoryRebuildOperations, MemoryRebuildRequest, MemoryRebuildPreview } from "../../contracts/memory/memoryRebuild";
import type { PluginSettingsOperations } from "../../contracts/plugins/pluginSettings";
import type { OnboardingOperations } from "../../contracts/onboarding/onboarding";
import type { AgenticProvider } from "../../contracts/agents/agentic";

export interface IndexEntry {
  id: string; ownerPluginId: string | null; source: string; model: string | null; provider: string | null;
  state: string; needsReindex: boolean; targetKey: string | null; canStart: boolean; external: boolean;
  jobId: string | null; completed: number | null; total: number | null;
  relevance?: RelevanceIndex;
  memory?: { request: MemoryRebuildRequest; preview: MemoryRebuildPreview };
  inspectionUnavailable?: boolean;
}
const LIVE = new Set(["preparing", "indexing", "finalizing", "settling"]);
const INVENTORY_POLL_MS = 30_000;
const PROGRESS_POLL_MS = 4_000;
export const indexRunning = (entry: IndexEntry) => LIVE.has(entry.state);
class IndexReviewChanged extends Error {}

export function createIndexingController(options: {
  relevance: () => RelevanceIndexOperations | undefined;
  memory: () => MemoryRebuildOperations | undefined;
  settings: () => Pick<PluginSettingsOperations, "listPluginSettings"> | undefined;
  profiles: () => Pick<OnboardingOperations, "listSequentialCompositionPresets"> | undefined;
  providers: (signal?: AbortSignal) => Promise<readonly AgenticProvider[]>;
  enabled: () => boolean;
}) {
  const [entries, setEntries] = createSignal<readonly IndexEntry[]>([]);
  const [opened, setOpened] = createSignal(false);
  const [owner, setOwner] = createSignal<string>();
  const [reviewScope, setReviewScope] = createSignal<"affected" | "relevance" | "affected_and_relevance">("affected");
  const [reviewed, setReviewed] = createSignal<readonly string[]>([]);
  const [error, setError] = createSignal<string>();
  const [readError, setReadError] = createSignal<string>();
  const [busy, setBusy] = createSignal(false);
  const [uncertain, setUncertain] = createSignal<readonly string[]>([]);
  const pending = new Map<string, { jobId: string | null; retry: () => Promise<void> }>();
  const seen = new Map<string, string | null>();
  const previouslyNeeded = new Map<string, boolean>();
  let initialized = false, generation = 0, readRevision = 0;
  let inventoryDue = 0, fullRequested = false;
  let inflight: Promise<void> | undefined;
  let controller: AbortController | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  // Track eligibility, not every workspace summary update: ordinary session
  // rendering must not cancel a status read or reset the current review.
  const enabled = createMemo(options.enabled);

  createEffect(() => {
    options.relevance(); options.memory(); options.settings(); options.profiles();
    const isEnabled = enabled();
    generation++;
    controller?.abort(); clearTimeout(timer);
    controller = new AbortController();
    initialized = false; inflight = undefined; fullRequested = false; inventoryDue = 0; seen.clear(); previouslyNeeded.clear(); pending.clear();
    setEntries([]); setUncertain([]); setOpened(false); setError(undefined); setReadError(undefined); setBusy(false); setReviewed([]); setOwner(undefined); setReviewScope("affected");
    if (isEnabled) void refresh();
  });
  onCleanup(() => { generation++; controller?.abort(); clearTimeout(timer); });

  function refresh(): Promise<void> { return requestRead(true); }

  function requestRead(full: boolean): Promise<void> {
    // A requested refresh invalidates the previous snapshot immediately, even
    // while its transport is pending. Coalesce queued refreshes to the newest.
    const revision = ++readRevision, ticket = generation;
    fullRequested ||= full;
    if (inflight) return inflight.then(() => {
      if (ticket === generation && revision === readRevision) return requestRead(fullRequested);
    });
    const readInventory = fullRequested;
    fullRequested = false;
    const attempt = readSnapshot(revision, readInventory).finally(() => { if (inflight === attempt) inflight = undefined; });
    inflight = attempt;
    return attempt;
  }

  async function readSnapshot(revision: number, full: boolean) {
    if (!enabled()) return;
    const ticket = generation, signal = controller?.signal;
    clearTimeout(timer);
    if (full) inventoryDue = Date.now() + INVENTORY_POLL_MS;
    try {
      const previous = untrack(entries);
      const lanes = await Promise.allSettled([
        full || previous.some(item => item.relevance && indexRunning(item))
          ? options.relevance()?.inspectRelevanceIndexes({ signal }).then(items => items.map(relevanceEntry)) ?? []
          : previous.filter(item => item.relevance),
        full ? memoryEntries(options, previous, signal) : memoryProgress(options.memory(), previous, signal),
      ]);
      if (ticket !== generation || revision !== readRevision || signal?.aborted) return;
      const next = lanes.flatMap((lane, index) => lane.status === "fulfilled" ? lane.value :
        entries().filter(item => index === 0 ? !!item.relevance : item.id.startsWith("memory:"))
          .map(item => ({ ...item, canStart: false, state: "unavailable", inspectionUnavailable: true })));
      setReadError(lanes.some(lane => lane.status === "rejected") || next.some(item => item.inspectionUnavailable)
        ? "Some index owners could not be inspected. Refresh to check their saved status." : undefined);
      const changed = next.some(item => item.needsReindex && item.targetKey &&
        (seen.get(item.id) !== item.targetKey || !previouslyNeeded.get(item.id)));
      for (const item of next) {
        seen.set(item.id, item.targetKey);
        previouslyNeeded.set(item.id, item.needsReindex);
        const attempt = pending.get(item.id);
        if (attempt && item.jobId && item.jobId !== attempt.jobId) pending.delete(item.id);
      }
      setUncertain([...pending.keys()]);
      setEntries(next);
      if (!full && previous.some(item => item.memory && indexRunning(item) &&
        next.some(value => value.id === item.id && !indexRunning(value) && value.state !== "unavailable"))) {
        // Only the Memory owner can establish compatibility after completion.
        // Its saved job status is enough for progress, never for new consent.
        inventoryDue = 0;
      }
      if (initialized && changed && !opened()) { setOwner(undefined); setReviewScope("affected"); setReviewed(next.filter(item => item.needsReindex || indexRunning(item)).map(item => item.id)); setOpened(true); }
      initialized = true;
    } catch {
      if (ticket === generation && revision === readRevision) setReadError("Could not read saved index status. Refresh to check progress.");
    } finally {
      if (ticket === generation) {
        const remaining = Math.max(0, inventoryDue - Date.now());
        const delay = entries().some(indexRunning) ? Math.min(PROGRESS_POLL_MS, remaining) : remaining;
        timer = setTimeout(() => void requestRead(Date.now() >= inventoryDue), delay);
      }
    }
  }

  async function start(item: IndexEntry) {
    if (busy() || !enabled()) return;
    const ticket = generation;
    let attempt = pending.get(item.id);
    if (!attempt) {
      if (!item.canStart) return;
      if (item.relevance?.confirmationDigest && options.relevance()) {
        const request = { sourcePluginId: item.relevance.sourcePluginId,
          confirmationDigest: item.relevance.confirmationDigest, confirmed: true as const };
        const operations = options.relevance()!;
        attempt = { jobId: item.jobId, retry: async () => {
          const next = await operations.startRelevanceReindex(request);
          if (ticket === generation) setEntries(values => values.map(value => value.id === item.id ? relevanceEntry(next) : value));
        } };
      } else if (item.memory?.preview.approvalDigest && options.memory()) {
        const request = { ...item.memory.request, approvalDigest: item.memory.preview.approvalDigest, actionId: crypto.randomUUID() };
        const operations = options.memory()!;
        attempt = { jobId: item.jobId, retry: async () => {
          const result = await operations.startMemoryRebuild(request);
          if (result.resultState === "revision_conflict") throw new IndexReviewChanged();
          if (!result.jobId) throw new Error("Rebuild was not confirmed.");
        } };
      }
    }
    if (!attempt) return;
    // No earlier poll may overwrite this command's result or error state.
    readRevision++;
    pending.set(item.id, attempt);
    setBusy(true); setError(undefined);
    try {
      await attempt.retry();
      if (ticket !== generation) return;
      pending.delete(item.id); setUncertain([...pending.keys()]);
    } catch (failure) {
      if (ticket !== generation) return;
      if (failure instanceof IndexReviewChanged || (failure instanceof ApiClientError && failure.status === 409)) {
        pending.delete(item.id);
        setUncertain([...pending.keys()]);
        setError("The selected target or index changed. Review the current details before reindexing.");
        return;
      }
      setUncertain([...pending.keys()]);
      setError("The start was not confirmed. Check the previous start to reconcile it safely. A changed target needs a fresh review.");
    } finally {
      if (ticket === generation) { setBusy(false); await refresh(); }
    }
  }

  // Refresh relevance readers when readiness or the saved generation changes,
  // including work finished in another tab. Progress-only polls are not changes.
  const relevanceStatus = createMemo(() => JSON.stringify(entries().filter(item => item.relevance)
    .map(item => [item.id, item.state, item.targetKey, item.jobId])));
  const relevanceRevision = createMemo<number>(previous => { relevanceStatus(); return previous + 1; }, -1);
  const needed = createMemo(() => entries().filter(item => item.needsReindex));
  const noticeListeners = new Set<() => void>();
  createEffect(() => { needed().length; for (const listener of noticeListeners) listener(); });
  onCleanup(() => noticeListeners.clear());
  function open(pluginId?: string) {
    setReviewScope("affected"); setReviewed(entries().filter(item => item.needsReindex || indexRunning(item)).map(item => item.id));
    setOwner(pluginId); setOpened(true); void refresh();
  }
  const notice: IndexingNoticeSource = {
    neededCount: () => needed().length,
    subscribe(listener) { noticeListeners.add(listener); return { dispose: () => { noticeListeners.delete(listener); } }; },
    review(includeRelatedContext = false) { open(); if (includeRelatedContext) setReviewScope("affected_and_relevance"); },
  };
  const selected = createMemo(() => reviewScope() === "relevance" ? entries().filter(item => item.relevance) :
    owner() ? entries().filter(item => item.ownerPluginId === owner()) :
    entries().filter(item => item.needsReindex || indexRunning(item) || uncertain().includes(item.id) || reviewed().includes(item.id) ||
      (reviewScope() === "affected_and_relevance" && item.relevance)));
  return { entries, selected, opened, error: () => error() ?? readError(), busy, uncertain, refresh, start, relevanceRevision,
    needed, notice, open,
    openRelevance() { setOwner(undefined); setReviewScope("relevance"); setOpened(true); void refresh(); },
    close() { setOpened(false); },
    forOwner: (pluginId: string) => entries().filter(item => item.ownerPluginId === pluginId),
  };
}
export type IndexingController = ReturnType<typeof createIndexingController>;

function relevanceEntry(item: RelevanceIndex): IndexEntry {
  return { id: `relevance:${item.sourcePluginId}`, ownerPluginId: item.ownerPluginId,
    source: item.sourcePluginId, model: item.embeddingModelId, provider: item.embeddingProviderId,
    state: item.state, needsReindex: item.needsReindex, targetKey: item.targetKey,
    canStart: item.canReindex, external: item.externalEgress, jobId: item.jobId,
    completed: item.completedRevisions, total: item.totalRevisions, relevance: item };
}

/** Existing job observations update progress without rediscovering configuration. */
async function memoryProgress(memory: MemoryRebuildOperations | undefined, previous: readonly IndexEntry[], signal?: AbortSignal): Promise<IndexEntry[]> {
  return Promise.all(previous.filter(item => item.id.startsWith("memory:")).map(async item => {
    if (!memory || !item.jobId || !indexRunning(item)) return item;
    try {
      const status = await memory.memoryRebuildStatus(item.jobId, { signal });
      return { ...item, state: ["queued", "running"].includes(status.jobState) ? "indexing" : status.jobState,
        canStart: false, inspectionUnavailable: false };
    } catch {
      return { ...item, state: "unavailable", canStart: false, inspectionUnavailable: true };
    }
  }));
}

/** The existing Memory owner resolves compatibility and seals its own consent. */
async function memoryEntries(options: Parameters<typeof createIndexingController>[0], previous: readonly IndexEntry[], signal?: AbortSignal): Promise<IndexEntry[]> {
  const memory = options.memory(), settings = options.settings(), profiles = options.profiles();
  if (!memory || !settings || !profiles) return [];
  const [catalog, snapshots, providers] = await Promise.all([
    profiles.listSequentialCompositionPresets({ signal }), settings.listPluginSettings({ signal }), options.providers(signal),
  ]);
  if (signal?.aborted) return [];
  const collections = new Map<string, { pluginId: string; request: MemoryRebuildRequest }>();
  for (const profile of catalog.presets) {
    if (profile.memoryMode !== "bound" || !profile.memoryPluginId || !profile.memoryScopeId) continue;
    const owners = providers.filter(provider => provider.capabilityName === "memory.revectorize" &&
      provider.providerPluginId === profile.memoryPluginId);
    const saved = snapshots.snapshots.find(snapshot => snapshot.pluginId === profile.memoryPluginId);
    if (owners.length !== 1 || !saved) continue;
    const request = { memoryProviderId: owners[0]!.providerId, memoryScopeId: profile.memoryScopeId,
      expectedSettingsRevision: saved.revision };
    collections.set(JSON.stringify([request.memoryProviderId, request.memoryScopeId]), { pluginId: saved.pluginId, request });
  }
  return Promise.all([...collections.entries()].map(async ([key, { pluginId, request }]): Promise<IndexEntry> => {
    const id = `memory:${key}`;
    try {
      const preview = await memory.previewMemoryRebuild(request, { signal });
      signal?.throwIfAborted();
      const jobId = preview.jobId ?? preview.latestJobId;
      const status = jobId ? await memory.memoryRebuildStatus(jobId, { signal }) : undefined;
      const running = status && ["queued", "running"].includes(status.jobState);
      const needed = preview.resultState === "ready";
      return { id, ownerPluginId: pluginId, source: `Memory · ${request.memoryScopeId}`,
        model: preview.targetModelId, provider: preview.targetProviderId, external: preview.externalEgress,
        state: running ? "indexing" : needed ? "needs_reindex" : preview.resultState === "compatible" ? "ready" :
          preview.resultState === "no_generation" ? "not_indexed" : preview.resultState,
        needsReindex: needed && !running, canStart: needed && !running,
        targetKey: JSON.stringify([preview.targetProviderId, preview.targetModelId]),
        jobId, completed: null, total: null, memory: { request, preview } };
    } catch {
      // A collection's outage must not suppress its healthy peers or hide its
      // own identity on first load. Retained facts are display-only while down.
      const retained = previous.find(item => item.id === id);
      return { id, ownerPluginId: pluginId, source: `Memory · ${request.memoryScopeId}`,
        model: null, provider: null, needsReindex: false, targetKey: null, external: false,
        jobId: null, completed: null, total: null, ...retained,
        state: "unavailable", canStart: false, inspectionUnavailable: true };
    }
  }));
}
