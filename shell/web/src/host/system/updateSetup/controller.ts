import { createEffect, createMemo, createSignal, on, onCleanup } from "solid-js";
import { withDeadline } from "../../../composition/lifecycle";
import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import type { UpdatePermissionEntry, UpdateSetupItem, UpdateSetupOperations, UpdateSetupSnapshot } from "../../../contracts/plugins/updateSetup";
import { readUpdateScope, updatePluginIds, updateScopeKey, writeUpdateScope } from "./scopePreference";
import { createUpdatePermissionsController } from "./permissionsController";

/** Presentation only. Every completion check comes from the existing owners. */
export function createUpdateSetupController(options: {
  operations(): UpdateSetupOperations | undefined;
  preferenceScope?(): string | undefined;
  controls(): RunRequestControlsSource | undefined;
  enabled(): boolean;
  focus(): { sessionId: string; turnId?: string } | undefined;
  onOpen(item: UpdateSetupItem): Promise<void>;
}) {
  // A workspace publication is not an authority change. Memoize each value
  // before observing it so unrelated status updates cannot restart this read.
  const inspectionOperations = createMemo(options.operations);
  const runControls = createMemo(options.controls);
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
  const [selectedKey, setSelectedKey] = createSignal<string>();
  const [scope, setScope] = createSignal<"update" | "all" | "choose">("choose");
  const [updatedPluginIds, setUpdatedPluginIds] = createSignal<readonly string[]>([]);
  const [rememberedIds, setRememberedIds] = createSignal<readonly string[]>(readUpdateScope(preferenceKey()));
  const hasPendingUpdate = createMemo(() => rememberedIds().length > 0);
  let rememberedKey = preferenceKey();
  let rememberedOperations = inspectionOperations();
  let hintRevision = 0;
  let request: AbortController | undefined;
  let generation = 0;
  let viewRevision = 0;
  let disposed = false;
  const needsReview = createMemo(() => (snapshot()?.items ?? [])
    .filter(item => item.state !== "ready" && item.state !== "unavailable").sort((a, b) => stage(a) - stage(b)));
  const unavailable = createMemo(() => (snapshot()?.items ?? [])
    .filter(item => item.state === "unavailable").sort((a, b) => stage(a) - stage(b)));
  const pending = createMemo(() => [...needsReview(), ...unavailable()]);
  const selected = createMemo(() => pending().find(item => key(item) === selectedKey()) ?? pending()[0]);
  const permissions = createUpdatePermissionsController({
    operations: () => inspectionOperations()?.permissions,
    enabled: () => opened() && enabled() && scope() !== "choose",
    async context(signal) {
      const ids = scope() === "update" ? [...updatedPluginIds()] : undefined;
      if (ids && !ids.length) throw new Error("Choose the updated plugins before reviewing permissions.");
      const controls = runControls();
      const saved = controls ? await withDeadline(controls.refresh({ signal }), 8_000, "Read Run controls").catch(() => undefined) : undefined;
      return { updatedPluginIds: ids, computerAllowance: saved?.controls.computerAllowance,
        delegationLifetimeSeconds: saved?.controls.delegationLifetimeSeconds, focus: options.focus() };
    },
  });

  async function refresh(hideIfReady = false) {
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
      // Missing controls prevent an exact Agent review, but must not hide
      // independently inspectable settings and Basic profiles.
      const saved = controls ? await withDeadline(controls.refresh({ signal: active.signal }), 8_000, "Read Run controls").catch(() => undefined) : undefined;
      if (!currentRequest()) return;
      const result = await withDeadline(operations.inspectUpdateSetup({
        updatedPluginIds: ids, computerAllowance: saved?.controls.computerAllowance,
        delegationLifetimeSeconds: saved?.controls.delegationLifetimeSeconds,
        focus: options.focus(), signal: active.signal,
      }), 30_000, "Check update setup");
      if (!currentRequest()) return;
      setSnapshot(result);
      if (result.complete && ids && hintAtStart === hintRevision) {
        // Clear only this confirmed hint, preserving any other window's IDs.
        const remaining = updatePluginIds([...new Set([...rememberedIds(), ...readUpdateScope(keyAtStart)])]
          .filter(id => !ids.includes(id)));
        setRememberedIds(remaining); writeUpdateScope(keyAtStart, remaining);
      }
      if (hideIfReady && result.complete && !hasPendingUpdate()) setOpened(false);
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
    rememberedKey = nextKey; rememberedOperations = nextOperations; hintRevision += 1;
    const ids = readUpdateScope(nextKey);
    setRememberedIds(ids); setUpdatedPluginIds(ids); setScope(ids.length ? "update" : "choose");
    setSelectedKey(undefined);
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
    setSelectedKey(undefined); setOpened(true);
    void refresh(hideIfReady);
  }
  function openAll() {
    if (disposed) return;
    if (!permissions.close()) return;
    viewRevision += 1;
    syncNamespace(); setScope("all"); setUpdatedPluginIds([]);
    setSelectedKey(undefined); setOpened(true); void refresh();
  }
  function close() {
    if (!permissions.close()) return;
    viewRevision += 1;
    generation += 1; request?.abort(); request = undefined;
    setOpened(false); setSnapshot(undefined); setError(undefined); setBusy(false);
  }
  async function review() {
    const item = selected();
    if (disposed || !item || busy() || navigating() || !enabled() || !canReview(item)) return;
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
          await refresh();
          if (navigationFailed && opened()) setError("This setup step could not be opened. Refresh and try again.");
        }
      }
    }
  }
  function backFromPermissions() { if (permissions.close()) void refresh(); }
  async function reviewPermissionAttention(entry: UpdatePermissionEntry) {
    if (!permissions.close()) return;
    await refresh();
    const target = entry.target;
    const item = pending().find(item => item.ownerKind === entry.ownerKind &&
      item.target.profileId === target.profileId && item.target.pluginId === target.pluginId &&
      item.target.connectionId === target.connectionId && item.target.sourcePluginId === target.sourcePluginId);
    if (item) { setSelectedKey(key(item)); await review(); }
  }
  createEffect(on([inspectionOperations, runControls, enabled, preferenceKey], () => {
    permissions.invalidate();
    syncNamespace();
    generation += 1; request?.abort(); request = undefined;
    setSnapshot(undefined); setBusy(false);
    if (opened() && !navigating()) void refresh();
  }, { defer: true }));
  onCleanup(() => { disposed = true; generation += 1; request?.abort(); });
  return { opened, navigating, busy, snapshot, error, pending, needsReview, unavailable, selected,
    scope, updatedPluginIds, hasPendingUpdate, rememberUpdate, open, openAll,
    chooseUpdate: (ids: readonly string[]) => openUpdate(ids, false), close, refresh, review,
    permissions, backFromPermissions, reviewPermissionAttention,
    select: (item: UpdateSetupItem) => setSelectedKey(key(item)) };
}

const key = (item: UpdateSetupItem) => `${item.ownerKind}:${item.ownerId}`;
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
