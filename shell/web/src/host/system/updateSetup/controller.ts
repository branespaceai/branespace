import { createEffect, createMemo, createSignal, on, onCleanup } from "solid-js";
import { withDeadline } from "../../../composition/lifecycle";
import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import type { UpdatePermissionEntry, UpdatePermissionReview, UpdateSetupItem, UpdateSetupOperations, UpdateSetupSnapshot } from "../../../contracts/plugins/updateSetup";
import { affectedProfileScope, readUpdateScope, updatePluginIds, updateScopeKey, writeUpdateScope } from "./scopePreference";
import { createUpdatePermissionsController } from "./permissionsController";
import { affectedIndexes, indexCheckFailed, type UpdateIndexes } from "./rebuildReview";
import type { ProfileRenewalServices } from "./profileRenewal";
import type { SettingsRenewalServices } from "./settingsRenewal";
import type { ConnectionRenewalServices } from "./connectionRenewal";
import type { IndexEntry } from "../../indexing/controller";

// Keep a scoped readiness GET small enough for ordinary HTTP request-line limits.
const AFFECTED_PROFILES_PER_REVIEW = 64;

/** Presentation only. Every completion check comes from the existing owners. */
export function createUpdateSetupController(options: {
  operations(): UpdateSetupOperations | undefined;
  preferenceScope?(): string | undefined;
  controls(): RunRequestControlsSource | undefined;
  renewalServices?(): ProfileRenewalServices | undefined;
  settingsServices?(): SettingsRenewalServices | undefined;
  connectionServices?(): ConnectionRenewalServices | undefined;
  indexes?: UpdateIndexes;
  onProfilesChanged?(): void;
  enabled(): boolean;
  focus(): { sessionId: string; turnId?: string } | undefined;
  onOpen(item: UpdateSetupItem): Promise<void>;
}) {
  // A workspace publication is not an authority change. Memoize each value
  // before observing it so unrelated status updates cannot restart this read.
  const inspectionOperations = createMemo(options.operations);
  const runControls = createMemo(options.controls);
  const renewalServices = createMemo(() => options.renewalServices?.());
  const settingsServices = createMemo(() => options.settingsServices?.());
  const connectionServices = createMemo(() => options.connectionServices?.());
  const enabled = createMemo(options.enabled);
  const preferenceKey = createMemo(() => {
    try { return updateScopeKey(options.preferenceScope?.()); }
    catch { return undefined; }
  });
  const [opened, setOpened] = createSignal(false);
  const [navigating, setNavigating] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [snapshot, setSnapshot] = createSignal<UpdateSetupSnapshot>();
  const [error, setError] = createSignal<string>();
  const [scope, setScope] = createSignal<"update" | "all" | "choose">("choose");
  const [updatedPluginIds, setUpdatedPluginIds] = createSignal<readonly string[]>([]);
  const [rememberedIds, setRememberedIds] = createSignal<readonly string[]>(readUpdateScope(preferenceKey()));
  const affectedProfiles = affectedProfileScope(preferenceKey);
  function reviewScope(ids: readonly string[] | undefined) {
    const profiles = ids ? affectedProfiles.ids(ids).slice(0, AFFECTED_PROFILES_PER_REVIEW) : [];
    return { updatedPluginIds: ids, ...(profiles.length ? { affectedProfileIds: profiles } : {}) };
  }
  const hasPendingUpdate = createMemo(() => rememberedIds().length > 0);
  const deferredIndexTargets = new Map<string, string | null>();
  let rememberedKey = preferenceKey();
  let rememberedOperations = inspectionOperations();
  let hintRevision = 0;
  let settledReview: UpdatePermissionReview | undefined;
  let settledIndexAuthority: number | undefined;
  let request: AbortController | undefined;
  let generation = 0;
  let viewRevision = 0;
  let disposed = false;
  const needsReview = createMemo(() => (snapshot()?.items ?? [])
    .filter(item => item.state !== "ready" && item.state !== "unavailable").sort((a, b) => stage(a) - stage(b)));
  const unavailable = createMemo(() => (snapshot()?.items ?? [])
    .filter(item => item.state === "unavailable").sort((a, b) => stage(a) - stage(b)));
  const pending = createMemo(() => [...needsReview(), ...unavailable()]);
  const pendingIndexes = createMemo(() => options.indexes && snapshot() ? affectedIndexes(options.indexes, snapshot()!.items,
    scope() === "update" ? updatedPluginIds() : undefined) : []);
  const indexCheckIncomplete = createMemo(() => !!options.indexes && !!snapshot() && indexCheckFailed(options.indexes, snapshot()!.items,
    scope() === "update" ? updatedPluginIds() : undefined));
  const permissions = createUpdatePermissionsController({
    operations: () => inspectionOperations()?.permissions,
    renewalServices,
    settingsServices,
    connectionServices,
    indexes: options.indexes,
    onProfilesChanged: options.onProfilesChanged,
    onToolRemoval: profileId => {
      if (scope() === "update") affectedProfiles.remember(updatedPluginIds(), profileId);
    },
    enabled: () => opened() && enabled() && scope() !== "choose",
    async context(signal) {
      settledReview = undefined;
      const ids = scope() === "update" ? [...updatedPluginIds()] : undefined;
      if (ids && !ids.length) throw new Error("Choose the updated plugins before reviewing permissions.");
      const controls = runControls();
      const saved = controls ? await withDeadline(controls.refresh({ signal }), 8_000, "Read Run controls").catch(() => undefined) : undefined;
      const inspected = reviewScope(ids), revision = hintRevision, focus = options.focus();
      return {
        request: { ...inspected, computerAllowance: saved?.controls.computerAllowance,
          delegationLifetimeSeconds: saved?.controls.delegationLifetimeSeconds, focus },
        onSetupReady(review) {
          const now = options.focus();
          if (revision !== hintRevision || focus?.sessionId !== now?.sessionId || focus?.turnId !== now?.turnId) return;
          // Retire this navigation hint when its owners answer. Done then only dismisses the review.
          if (!ids || retireCheckedUpdate(ids, inspected.affectedProfileIds)) {
            settledReview = review;
            settledIndexAuthority = options.indexes?.authorityRevision();
          }
        },
      };
    },
  });

  function retireCheckedUpdate(ids: readonly string[], profiles: readonly string[] = []) {
    affectedProfiles.forget(ids, profiles);
    if (affectedProfiles.ids(ids).length) return false;
    deferredIndexTargets.clear();
    const key = preferenceKey();
    const remaining = updatePluginIds([...new Set([...rememberedIds(), ...readUpdateScope(key)])]
      .filter(id => !ids.includes(id)));
    setRememberedIds(remaining); writeUpdateScope(key, remaining);
    return true;
  }

  function reviewSettled() {
    if (!settledReview || permissions.phase() !== "review" || permissions.review() !== settledReview) return false;
    const ids = scope() === "update" ? updatedPluginIds() : undefined;
    const indexes = options.indexes, owners = settledReview.entries;
    const pendingProfiles = ids && affectedProfiles.ids(ids).length > 0;
    const indexChanged = indexes && (settledIndexAuthority !== indexes.authorityRevision() ||
      affectedIndexes(indexes, owners, ids).length > 0 || indexCheckFailed(indexes, owners, ids));
    if (!pendingProfiles && !indexChanged) return true;
    // Newly reported index work or a profile removed in another window still belongs to this update.
    settledReview = undefined;
    if (ids) rememberUpdate(ids);
    return false;
  }

  async function refresh(hideIfReady = false, openCombined = false) {
    if (disposed) return;
    syncNamespace();
    const current = ++generation;
    request?.abort(); request = undefined;
    setSnapshot(undefined); setError(undefined);
    if (scope() === "choose") { setBusy(false); return; }
    const operations = inspectionOperations(), controls = runControls();
    const keyAtStart = preferenceKey(), hintAtStart = hintRevision, scopeAtStart = scope();
    const ids = scopeAtStart === "update" ? [...updatedPluginIds()] : undefined;
    // An empty update selection must never become an unfiltered Core request.
    if (ids && !ids.length) { setScope("choose"); setBusy(false); return; }
    if (!operations || !enabled()) {
      setBusy(false); setError("Reconnect to check the current setup. No permissions have been changed."); return;
    }
    const active = request = new AbortController();
    setBusy(true);
    const currentRequest = () => !disposed && opened() && generation === current &&
      operations === inspectionOperations() && keyAtStart === preferenceKey() && controls === runControls() && enabled() && !active.signal.aborted;
    try {
      if (openCombined && ids && operations.permissions) {
        await permissions.startReview();
        if (!currentRequest() || permissions.phase() !== "review" || permissions.indexReadFailed() || permissions.rebuilds().length ||
          !permissions.review()?.entries.every(row => row.state === "ready")) return;
        if (reviewSettled()) {
          if (hideIfReady && !hasPendingUpdate()) close();
          return;
        }
      }
      // Missing controls prevent an exact Agent review, but must not hide
      // independently inspectable settings and Basic profiles.
      const saved = controls ? await withDeadline(controls.refresh({ signal: active.signal }), 8_000, "Read Run controls").catch(() => undefined) : undefined;
      if (!currentRequest()) return;
      const inspectedScope = reviewScope(ids);
      const result = await withDeadline(operations.inspectUpdateSetup({
        ...inspectedScope, computerAllowance: saved?.controls.computerAllowance,
        delegationLifetimeSeconds: saved?.controls.delegationLifetimeSeconds,
        focus: options.focus(), signal: active.signal,
      }), 30_000, "Check update setup");
      if (!currentRequest()) return;
      // Readiness covers permissions and settings. A declined rebuild must still be resumable.
      const indexes = options.indexes;
      if (indexes && result.complete && !openCombined) {
        await withDeadline(indexes.refreshForReview(), 30_000, "Check affected indexes");
        if (!currentRequest()) return;
      }
      setSnapshot(result);
      const indexWork = pendingIndexes().length || indexCheckIncomplete();
      if (result.complete && !indexWork && ids && hintAtStart === hintRevision &&
        !retireCheckedUpdate(ids, inspectedScope.affectedProfileIds)) {
        await refresh(hideIfReady, openCombined);
        return;
      }
      if (hideIfReady && result.complete && !indexWork && !hasPendingUpdate()) {
        permissions.close(); setOpened(false);
      }
    } catch {
      active.abort();
      if (!disposed && opened() && generation === current && keyAtStart === preferenceKey()
        && operations === inspectionOperations()) {
        setError("Setup could not be checked. Refresh to read current settings and permissions; no changes will be repeated.");
      }
    } finally {
      if (!disposed && generation === current) setBusy(false);
    }
  }

  function syncNamespace() {
    const nextKey = preferenceKey(), nextOperations = inspectionOperations();
    if (rememberedKey === nextKey && (nextKey !== undefined || rememberedOperations === nextOperations)) return;
    deferredIndexTargets.clear();
    affectedProfiles.reset();
    rememberedKey = nextKey; rememberedOperations = nextOperations; hintRevision += 1;
    const ids = readUpdateScope(nextKey);
    setRememberedIds(ids); setUpdatedPluginIds(ids); setScope(ids.length ? "update" : "choose");
  }
  function rememberUpdate(ids: readonly string[]) {
    if (disposed) return false;
    syncNamespace();
    try {
      const merged = updatePluginIds([...new Set([...rememberedIds(), ...readUpdateScope(preferenceKey()), ...updatePluginIds(ids)])]);
      hintRevision += 1; setRememberedIds(merged); writeUpdateScope(preferenceKey(), merged);
      return true;
    } catch {
      setError("The update selection could not be remembered. Choose the updated plugins again; no permissions have changed.");
      return false;
    }
  }
  function open(ids?: readonly string[]) {
    openUpdate(ids, ids !== undefined);
  }
  function openUpdate(ids: readonly string[] | undefined, hideIfReady: boolean) {
    if (!permissions.close()) return;
    syncNamespace();
    if (!rememberUpdate(ids ?? [])) return;
    viewRevision += 1;
    setUpdatedPluginIds([...rememberedIds()]);
    setScope(rememberedIds().length ? "update" : "choose");
    setOpened(true);
    void refresh(hideIfReady, true);
  }
  function openAll() {
    if (disposed) return;
    if (!permissions.close()) return;
    viewRevision += 1;
    syncNamespace(); setScope("all"); setUpdatedPluginIds([]);
    setOpened(true); void refresh();
  }
  function close() {
    const rows = permissions.opened() ? permissions.rebuilds().map(row => row.entry) : pendingIndexes();
    if (!permissions.close()) return;
    if (scope() === "update" && hasPendingUpdate()) {
      for (const entry of rows) deferredIndexTargets.set(entry.id, entry.targetKey);
    }
    settledReview = undefined;
    viewRevision += 1;
    generation += 1; request?.abort(); request = undefined;
    setOpened(false); setSnapshot(undefined); setError(undefined); setBusy(false);
  }
  function coversIndexReview(entry: IndexEntry) {
    return opened() || hasPendingUpdate() && !!entry.targetKey && deferredIndexTargets.get(entry.id) === entry.targetKey;
  }
  async function review(item: UpdateSetupItem) {
    if (disposed || !pending().includes(item) || busy() || navigating() || !enabled() || !canReview(item)) return;
    setNavigating(true); setError(undefined);
    const navigationView = viewRevision;
    const navigationKey = preferenceKey(), navigationOperations = inspectionOperations();
    let navigationFailed = false;
    try { await options.onOpen(item); }
    catch { navigationFailed = true; }
    finally {
      if (!disposed) {
        setNavigating(false);
        // Closing, saving or allowing in a child is not proof of readiness.
        if (opened() && viewRevision === navigationView && navigationKey === preferenceKey()
          && (navigationKey !== undefined || navigationOperations === inspectionOperations())) {
          await refresh(false, scope() === "update");
          if (navigationFailed && opened()) setError("This setup step could not be opened. Refresh and try again.");
        }
      }
    }
  }
  function backFromPermissions() { if (permissions.close()) void refresh(); }
  async function finishReview() {
    const revision = viewRevision;
    if (permissions.busy() || busy()) return;
    if (reviewSettled()) { close(); return; }
    await refresh();
    if (viewRevision === revision) {
      if (error() || pending().some(item => item.ownerKind === "agent_profile" || item.ownerKind === "routing_profile")) permissions.close();
      else close();
    }
  }
  async function reviewPermissionAttention(entry: UpdatePermissionEntry) {
    const revision = viewRevision;
    if (!permissions.close()) return;
    await refresh();
    if (viewRevision !== revision || !opened()) return;
    const target = entry.target;
    const item = pending().find(item => item.ownerKind === entry.ownerKind &&
      item.target.profileId === target.profileId && item.target.pluginId === target.pluginId &&
      item.target.profileRevision === target.profileRevision && item.target.family === target.family &&
      item.target.connectionId === target.connectionId && item.target.connectionTypeId === target.connectionTypeId &&
      item.target.sourcePluginId === target.sourcePluginId);
    if (item) await review(item);
    else if (snapshot() && !snapshot()!.complete) await permissions.startReview();
  }
  createEffect(on([inspectionOperations, runControls, renewalServices, settingsServices, connectionServices, enabled, preferenceKey], () => {
    settledReview = undefined;
    permissions.invalidate();
    syncNamespace();
    generation += 1; request?.abort(); request = undefined;
    setSnapshot(undefined); setBusy(false);
    if (opened() && !navigating()) void refresh();
  }, { defer: true }));
  onCleanup(() => { disposed = true; generation += 1; request?.abort(); });
  return { opened, navigating, busy, snapshot, error, pending, needsReview, unavailable, pendingIndexes, indexCheckIncomplete,
    scope, updatedPluginIds, hasPendingUpdate, rememberUpdate, open, openAll,
    chooseUpdate: (ids: readonly string[]) => openUpdate(ids, false), close, refresh, review,
    permissions, backFromPermissions, finishReview, reviewPermissionAttention, coversIndexReview };
}

function stage(item: UpdateSetupItem): number {
  if (item.ownerKind === "plugin_settings") return 0;
  if (item.ownerKind === "connection") return 1;
  if (item.ownerKind === "routing_profile") return 4;
  if (item.ownerKind === "basic_profile" || item.ownerKind === "agent_profile") return 2;
  return 3;
}
export type UpdateSetupController = ReturnType<typeof createUpdateSetupController>;

export function canReview(item: UpdateSetupItem): boolean {
  return item.state !== "unavailable" || item.reasonCodes.includes("review_required");
}
