import { createMemo, createSignal, onCleanup } from "solid-js";
import { withDeadline } from "../../../composition/lifecycle";
import { UpdatePermissionAuthorizationError, type RenewedDestination, type UpdatePermissionEntry, type UpdatePermissionOperations,
  type UpdatePermissionReview, type UpdateSetupContext } from "../../../contracts/plugins/updateSetup";
import { FUNCTION_TOOL_FAMILY } from "../../../contracts/functionTools/functionTools";
import { RemoteCatalogAccessReviewError } from "../../../contracts/connections/remoteTools";
import { checkedRenewals } from "./renewalPermissions";
import { applyProfileRenewal, type CatalogReceipt, renewsProfileAccess, unconfirmedGatewayAccess, changesSelectedTools, inspectProfileRenewal, needsProfileRenewal, requiresToolChoice, UpdatedCatalogNeedsReview, type ProfileRenewal, type ProfileRenewalServices } from "./profileRenewal";
import { applySettingsRenewal, inspectSettingsRenewal, SettingsReleaseReviewError, type SettingsRenewal, type SettingsRenewalServices } from "./settingsRenewal";
import { applyConnectionRenewal, inspectConnectionRenewals, type ConnectionRenewal, type ConnectionRenewalServices } from "./connectionRenewal";
import { indexCheckFailed, reviewRebuilds, reviewedRebuildStatus, startReviewedRebuild, type ReviewedRebuild, type UpdateIndexes } from "./rebuildReview";

type Phase = "idle" | "reviewing" | "review" | "applying" | "complete" | "stopped";
export type PermissionResult = "pending" | "applying" | "authorized" | "already_active" | "renewed" | "rejected" | "unknown" | "started" | "running" | "current";

/** Disposable consent presentation. Existing owners validate and issue every grant. */
export function createUpdatePermissionsController(options: {
  operations(): UpdatePermissionOperations | undefined;
  renewalServices?(): ProfileRenewalServices | undefined;
  settingsServices?(): SettingsRenewalServices | undefined;
  connectionServices?(): ConnectionRenewalServices | undefined;
  indexes?: UpdateIndexes;
  onProfilesChanged?(): void;
  onToolRemoval?(profileId: string): void;
  enabled(): boolean;
  context(signal: AbortSignal): Promise<{
    request: UpdateSetupContext;
    onSetupReady(review: UpdatePermissionReview): void;
  }>;
}) {
  const [opened, setOpened] = createSignal(false);
  const [phase, setPhase] = createSignal<Phase>("idle");
  const [review, setReview] = createSignal<UpdatePermissionReview>();
  const [selectedKeys, setSelected] = createSignal<readonly string[]>([]);
  const [results, setResults] = createSignal<Readonly<Record<string, PermissionResult>>>({});
  const [message, setMessage] = createSignal<string>();
  const [plans, setPlans] = createSignal<ReadonlyMap<string, ProfileRenewal>>(new Map());
  const [issues, setIssues] = createSignal<ReadonlyMap<string, string>>(new Map());
  const hasRevoked = (row: UpdatePermissionEntry) => row.requirements.some(r => r.grantStatus === "revoked") ||
    plans().get(row.ownerKey)?.catalogs.some(catalog => catalog.access.grantStatus === "revoked") === true;
  const [settingsPlans, setSettingsPlans] = createSignal<ReadonlyMap<string, SettingsRenewal>>(new Map());
  const [connectionPlans, setConnectionPlans] = createSignal<ReadonlyMap<string, ConnectionRenewal>>(new Map());
  const [activeLabel, setActiveLabel] = createSignal("");
  const [rebuilds, setRebuilds] = createSignal<readonly ReviewedRebuild[]>([]);
  const [indexReadFailed, setIndexReadFailed] = createSignal(false);
  const [stopRequested, setStopRequested] = createSignal(false);
  const destinationPlans = (row: UpdatePermissionEntry) => row.ownerKind !== "routing_profile" ? [] :
    [...plans()].filter(([, plan]) => row.routingDestinations?.some(target =>
      target.family === plan.profile.family && target.profileId === plan.profile.presetId && target.profileRevision === plan.profile.revision));
  const renewingDestinations = (row: UpdatePermissionEntry) => destinationPlans(row).filter(([, plan]) => !changesSelectedTools(plan));
  const waitsForToolChanges = (row: UpdatePermissionEntry) => destinationPlans(row).some(([key, plan]) =>
    selectedKeys().includes(key) && changesSelectedTools(plan));
  const waitsForDestination = (row: UpdatePermissionEntry) => waitsForToolChanges(row) ||
    row.state === "ready" && !renewingDestinations(row).some(([key]) => selectedKeys().includes(key));
  const isEligible = (row: UpdatePermissionEntry) => row.state === "eligible" || plans().has(row.ownerKey) ||
    settingsPlans().has(row.ownerKey) || connectionPlans().has(row.ownerKey) || renewingDestinations(row).length > 0;
  const eligible = createMemo(() => review()?.entries.filter(isEligible) ?? []);
  const rebuildStatus = (row: ReviewedRebuild) => options.indexes && reviewedRebuildStatus(options.indexes, row);
  const canSelectRebuild = (row: ReviewedRebuild) => {
    const status = rebuildStatus(row);
    return status === "ready" || status === "after_grant";
  };
  const rebuildsChanged = () => phase() === "review" && rebuilds().some(row => rebuildStatus(row) === "changed");
  const selected = createMemo(() => phase() === "review" ? selectedKeys().filter(key =>
    !eligible().some(row => row.ownerKey === key && waitsForDestination(row)) &&
    !rebuilds().some(row => row.entry.id === key && !canSelectRebuild(row))) : selectedKeys());
  const eligibleCount = () => eligible().filter(row => !waitsForDestination(row)).length +
    rebuilds().filter(row => phase() === "review" ? canSelectRebuild(row) : row.selectable).length;
  const attention = createMemo(() => review()?.entries.filter(row => row.state === "needs_attention" && !isEligible(row)) ?? []);
  const readyCount = createMemo(() => review()?.entries.filter(row => row.state === "ready" && waitsForDestination(row) && !waitsForToolChanges(row)).length ?? 0);
  const completedCount = createMemo(() => Object.values(results()).filter(value =>
    ["authorized", "already_active", "renewed", "started", "running", "current"].includes(value)).length);
  const excludedOwners = new Set<string>();
  let generation = 0, expiresAt = 0;
  let reviewedContext: UpdateSetupContext | undefined;
  let request: AbortController | undefined;
  let expiryTimer: ReturnType<typeof setTimeout> | undefined;
  let disposed = false;
  const available = () => !!options.operations() && options.enabled();
  const busy = () => phase() === "reviewing" || phase() === "applying";
  const canAllow = () => available() && phase() === "review" && selected().length > 0;
  function result(ownerKey: string, value: PermissionResult) { setResults(previous => ({ ...previous, [ownerKey]: value })); }
  function clearExpiry() { if (expiryTimer !== undefined) clearTimeout(expiryTimer); expiryTimer = undefined; }

  async function startReview(completed?: number) {
    if (disposed || busy() || !available()) return;
    const operations = options.operations()!, services = options.renewalServices?.(), current = ++generation;
    const settings = options.settingsServices?.();
    const connections = options.connectionServices?.();
    request?.abort(); clearExpiry();
    const active = request = new AbortController(), startedAt = performance.now();
    setOpened(true); setPhase("reviewing"); setReview(undefined); setSelected([]); setResults({}); setMessage(undefined); setStopRequested(false);
    reviewedContext = undefined; setIssues(new Map()); setPlans(new Map()); setSettingsPlans(new Map()); setConnectionPlans(new Map()); setActiveLabel("");
    setRebuilds([]); setIndexReadFailed(false);
    const currentRequest = () => !disposed && generation === current && !active.signal.aborted && available() &&
      operations === options.operations() && services === options.renewalServices?.() && settings === options.settingsServices?.() &&
      connections === options.connectionServices?.();
    try {
      const { request: context, onSetupReady } = await options.context(active.signal);
      if (!currentRequest()) return;
      const value = await withDeadline(operations.review({ ...context, signal: active.signal }), 30_000, "Review current permissions");
      if (!currentRequest()) return;
      const reviewed = new Map<string, ProfileRenewal>();
      const problems = new Map<string, string>();
      const modules = new Map<string, SettingsRenewal>();
      if (connections) {
        const accounts = await withDeadline(inspectConnectionRenewals(value.entries, connections, active.signal), 30_000, "Read connection definitions")
          .catch(() => new Map<string, ConnectionRenewal>());
        if (!currentRequest()) return;
        setConnectionPlans(accounts);
      }
      for (const row of value.entries) {
        if (settings && row.state === "needs_attention" && row.reasonCode === "settings_release_changed") {
          try {
            const plan = await withDeadline(inspectSettingsRenewal(row, settings, active.signal), 8_000, "Read saved module settings");
            if (plan) modules.set(row.ownerKey, plan);
          } catch { /* The settings form remains available if the saved release cannot be read. */ }
          if (!currentRequest()) return;
        }
        if (!services || row.state !== "needs_attention" || row.ownerKind !== "agent_profile" || row.target.family !== FUNCTION_TOOL_FAMILY) continue;
        const canInspect = row.reasonCode === "profile_binding_changed" || row.reasonCode === "profile_catalog_expired" ||
          (row.reasonCode === "review_required" && context.computerAllowance !== undefined && context.delegationLifetimeSeconds !== undefined);
        if (!canInspect) continue;
        try {
          const previews = [...reviewed.values()].flatMap(plan => plan.catalogs);
          const plan = await withDeadline(inspectProfileRenewal(row, services, active.signal, false, previews), 30_000, "Read saved profile choices");
          if (needsProfileRenewal(plan)) reviewed.set(row.ownerKey, plan);
        } catch (error) {
          problems.set(row.ownerKey, error instanceof RemoteCatalogAccessReviewError ? error.message :
            "Branespace could not verify the saved model, computer or tools. Check the profile before approving access.");
        }
        if (!currentRequest()) return;
      }
      const indexAuthority = options.indexes?.authorityRevision();
      if (options.indexes) {
        try {
          await withDeadline(options.indexes.refreshForReview(), 30_000, "Check affected indexes");
          if (!currentRequest()) return;
          setRebuilds(reviewRebuilds(options.indexes, value.entries, context.updatedPluginIds));
          setIndexReadFailed(indexCheckFailed(options.indexes, value.entries, context.updatedPluginIds));
        } catch {
          if (!currentRequest()) return;
          setIndexReadFailed(true);
        }
      }
      reviewedContext = context; setIssues(problems); setPlans(reviewed); setSettingsPlans(modules); setReview(value);
      expiresAt = startedAt + value.expiresInSeconds * 1_000;
      const permissions = value.entries.filter(row => isEligible(row) && !hasRevoked(row) &&
        !(reviewed.has(row.ownerKey) && requiresToolChoice(reviewed.get(row.ownerKey)!)) &&
        !excludedOwners.has(row.ownerKey)).map(row => row.ownerKey);
      setSelected([...permissions, ...rebuilds().filter(row => row.selectable && !excludedOwners.has(row.entry.id) &&
        (!row.permission || permissions.includes(row.permission.ownerKey))).map(row => row.entry.id)]);
      if (performance.now() >= expiresAt) { stopExpired(); return; }
      if (value.setupComplete && value.entries.every(row => row.state === "ready") && !rebuilds().length &&
        !indexReadFailed() && options.indexes?.authorityRevision() === indexAuthority) onSetupReady(value);
      if (completed !== undefined) {
        const summary = `${completed} ${completed === 1 ? "change" : "changes"} completed.`;
        setMessage(eligibleCount() ? `${summary} Review the changes requested by the updated setup.` : summary);
      }
      setPhase("review");
      expiryTimer = setTimeout(() => {
        if (generation === current && phase() === "review") stopExpired();
      }, expiresAt - performance.now());
    } catch {
      active.abort();
      if (!disposed && generation === current) {
        setPhase("stopped"); setMessage("Permissions could not be reviewed. Check the current setup, then review again. No access was changed by this review.");
      }
    } finally { if (request === active) request = undefined; }
  }
  function stopExpired() {
    setPhase("stopped"); setMessage("This permission review expired. Review the current access again before allowing it.");
  }
  async function allow() {
    if (!canAllow()) return;
    let profilesChanged = false;
    const authority = options.operations();
    try {
      await applySelected(() => { profilesChanged = true; });
    } finally {
      if (profilesChanged && !disposed && authority === options.operations()) options.onProfilesChanged?.();
    }
  }
  async function applySelected(profileChanged: () => void) {
    if (performance.now() >= expiresAt) { stopExpired(); return; }
    const value = review()!, operations = options.operations()!, services = options.renewalServices?.(), current = generation;
    const settings = options.settingsServices?.();
    const connections = options.connectionServices?.();
    const choices = selected();
    // Dependent routers consume the exact versions returned by the selected profile saves.
    const order = (row: UpdatePermissionEntry) => renewingDestinations(row).length ? 2 : row.state === "eligible" ? 0 : 1;
    const permissions = eligible().filter(row => choices.includes(row.ownerKey)).sort((a, b) => order(a) - order(b));
    const receipts: CatalogReceipt[] = [];
    const checks = new Set<string>();
    const renewals = permissions.filter(row => {
      const plan = plans().get(row.ownerKey);
      return plan && renewsProfileAccess(plan) && !unconfirmedGatewayAccess(plan) && !changesSelectedTools(plan);
    });
    const routers = permissions.filter(row => renewingDestinations(row).some(([key]) => renewals.some(p => key === p.ownerKey)));
    const confirmations = [...renewals, ...routers];
    let confirmed: UpdatePermissionReview | undefined;
    const savedVersions = new Map<string, RenewedDestination>();
    const indexes = rebuilds().filter(row => row.selectable && choices.includes(row.entry.id));
    const queue = [
      ...permissions.filter(row => !routers.includes(row)).map(entry => ({ key: entry.ownerKey, label: entry.displayName, entry })),
      ...confirmations.map(entry => ({ key: entry.ownerKey, label: entry.displayName, confirm: entry })),
      ...indexes.map(rebuild => ({ key: rebuild.entry.id, label: rebuild.label, rebuild })),
    ];
    clearExpiry(); setSelected(choices); setPhase("applying"); setStopRequested(false); setMessage(undefined);
    setResults(Object.fromEntries(queue.map(row => [row.key, "pending"])));
    for (const item of queue) {
      if (disposed || generation !== current) return;
      if (stopRequested() || !available() || operations !== options.operations()) break;
      if (performance.now() >= expiresAt) { stopExpired(); return; }
      const active = request = new AbortController();
      const requireCurrent = () => {
        if (disposed || generation !== current || active.signal.aborted || !available() || operations !== options.operations() ||
          services !== options.renewalServices?.() || performance.now() >= expiresAt) throw new UpdatePermissionAuthorizationError("rejected");
      };
      result(item.key, "applying");
      setActiveLabel(item.label);
      try {
        if ("rebuild" in item) {
          const owner = options.indexes!;
          const outcome = await withDeadline(startReviewedRebuild(owner, item.rebuild, () =>
            generation === current && !disposed && available() && !active.signal.aborted &&
            performance.now() < expiresAt && operations === options.operations()), 30_000, "Start reviewed index rebuild");
          if (disposed || generation !== current) return;
          if (outcome === "changed" || outcome === "unknown") throw new UpdatePermissionAuthorizationError(outcome === "changed" ? "rejected" : "unknown");
          result(item.key, outcome);
          continue;
        }
        if ("confirm" in item) {
          // A profile save changes its revision. Verify all new scopes together
          // before using fresh owner handles, still within the original deadline.
          requireCurrent();
          if (!confirmed) {
            if (!reviewedContext) throw new UpdatePermissionAuthorizationError("rejected");
            const fresh = await withDeadline(operations.review({ ...reviewedContext, signal: active.signal }), 30_000, "Verify updated permissions");
            requireCurrent();
            if (stopRequested()) { result(item.key, "pending"); break; }
            if (!checkedRenewals(confirmations, fresh, plans(), savedVersions)) throw new UpdatedCatalogNeedsReview();
            confirmed = fresh;
          }
          const row = confirmed.entries.find(row => row.ownerKey === item.key)!;
          if (row.state === "eligible") {
            const response = await withDeadline(operations.authorize({ reviewId: confirmed.reviewId, ownerKey: item.key,
              idempotencyKey: crypto.randomUUID(), signal: active.signal }), 30_000, "Renew reviewed profile permissions");
            if (disposed || generation !== current) return;
            if (response.ownerKey !== item.key) throw new Error("Permission result owner changed.");
            if (response.state === "authorized") profileChanged();
          }
          result(item.key, "renewed");
          continue;
        }
        const entry = item.entry;
        const plan = plans().get(entry.ownerKey);
        const module = settingsPlans().get(entry.ownerKey);
        const account = connectionPlans().get(entry.ownerKey);
        if (account && connections && connections === options.connectionServices?.()) {
          await withDeadline(applyConnectionRenewal(account, connections, active.signal), 30_000, "Renew saved connection");
          if (disposed || generation !== current) return;
          result(entry.ownerKey, "renewed");
        } else if (module && settings && settings === options.settingsServices?.()) {
          await withDeadline(applySettingsRenewal(module, settings, active.signal), 30_000, "Renew saved module settings");
          if (disposed || generation !== current) return;
          result(entry.ownerKey, "renewed");
        } else if (plan && services) {
          if (plan.selection.includes(null)) options.onToolRemoval?.(plan.profile.presetId);
          const saved = await withDeadline(applyProfileRenewal(entry, plan, services, active.signal, label => {
            if (generation === current && !disposed) setActiveLabel(label);
          }, requireCurrent, receipts, checks), 330_000, "Renew saved profile choices");
          if (disposed || generation !== current) return;
          if (saved) {
            savedVersions.set(entry.ownerKey, {
              profileId: saved.presetId, previousRevision: plan.profile.revision, revision: saved.revision,
            });
            profileChanged();
          }
          result(entry.ownerKey, renewals.includes(entry) ? "pending" : "renewed");
        } else {
          if (plan || module || account) throw new UpdatePermissionAuthorizationError("rejected");
          const renewedDestinations = renewingDestinations(entry).flatMap(([key]) => savedVersions.get(key) ?? []);
          if (entry.state === "ready" && !renewedDestinations.length) {
            result(entry.ownerKey, "current");
            continue;
          }
          const response = await withDeadline(operations.authorize({ reviewId: value.reviewId, ownerKey: entry.ownerKey,
            ...(renewedDestinations.length ? { renewedDestinations } : {}),
            idempotencyKey: crypto.randomUUID(), signal: active.signal }), 30_000, "Allow reviewed permissions");
          if (disposed || generation !== current) return;
          if (response.ownerKey !== entry.ownerKey) throw new Error("Permission result owner changed.");
          result(entry.ownerKey, entry.reasonCode === "routing_profile_renewal" || renewedDestinations.length ? "renewed" : response.state);
          if (response.state === "authorized" && entry.ownerKind.endsWith("_profile")) profileChanged();
        }
      } catch (error) {
        active.abort();
        if (disposed || generation !== current) return;
        const rejected = error instanceof RemoteCatalogAccessReviewError ||
          error instanceof UpdatePermissionAuthorizationError && error.disposition === "rejected";
        result(item.key, rejected ? "rejected" : "unknown"); setPhase("stopped");
        if (error instanceof UpdatedCatalogNeedsReview && !stopRequested()) {
          await startReview(completedCount());
          if (phase() === "review") setMessage("confirm" in item
            ? "The updated profiles need different permissions. Review the changes before continuing."
            : `The tool list for ${item.label} changed. Review its changes before continuing. Check the profile to accept the updated tools.`);
          return;
        }
        setMessage(error instanceof SettingsReleaseReviewError
          ? `Core could not verify the saved settings for this version of ${item.label}. Your settings are intact. Check the module’s upgrade instructions.`
          : rejected ? `${item.label} could not be applied as reviewed. Review its current details.`
          : `The request for ${item.label} has an unconfirmed result. Check current setup before continuing. Completed changes are retained.`);
        return;
      } finally { if (request === active) request = undefined; }
    }
    if (disposed || generation !== current) return;
    const remaining = Object.values(results()).some(value => value === "pending");
    setPhase(remaining ? "stopped" : "complete");
    setMessage(remaining ? "Stopped after the current item. Completed changes are retained."
      : Object.values(results()).includes("started") ? "Selected changes applied. Index rebuilds continue in the background."
      : "The selected changes are complete.");
    const verifyAll = value.setupComplete !== undefined && !indexes.length && !attention().length &&
      permissions.length === eligibleCount();
    if (!remaining && !stopRequested() && (verifyAll || Object.values(results()).includes("renewed") ||
      options.indexes && permissions.some(row => row.ownerKind === "semantic_indexing" && !indexes.some(index => index.permission === row)))) {
      await startReview(completedCount());
    }
  }
  function cancelRemaining() { if (phase() === "applying") setStopRequested(true); }
  function close(): boolean {
    if (phase() === "applying") { cancelRemaining(); return false; }
    generation += 1; clearExpiry(); request?.abort(); request = undefined;
    excludedOwners.clear();
    setOpened(false); setPhase("idle"); setReview(undefined); setResults({}); setSelected([]); setMessage(undefined);
    reviewedContext = undefined; setIssues(new Map()); setPlans(new Map()); setSettingsPlans(new Map()); setConnectionPlans(new Map()); setActiveLabel("");
    setRebuilds([]); setIndexReadFailed(false);
    return true;
  }
  function invalidate() {
    if (!opened()) return;
    generation += 1; clearExpiry(); request?.abort(); request = undefined;
    setResults(previous => Object.fromEntries(Object.entries(previous).map(([key, value]) => [key, value === "applying" ? "unknown" : value])));
    setPhase("stopped"); setStopRequested(true);
    setMessage("Branespace access changed. Check current setup, then review permissions again. Completed results are retained; no request will resume automatically.");
  }
  function select(entry: UpdatePermissionEntry, checked: boolean) {
    if (phase() !== "review" || !isEligible(entry) || waitsForDestination(entry)) return;
    const dependent = rebuilds().filter(row => row.permission === entry).map(row => row.entry.id);
    if (checked) excludedOwners.delete(entry.ownerKey);
    else for (const key of [entry.ownerKey, ...dependent]) excludedOwners.add(key);
    setSelected(previous => checked ? [...new Set([...previous, entry.ownerKey])] : previous.filter(key => key !== entry.ownerKey && !dependent.includes(key)));
  }
  function selectRebuild(row: ReviewedRebuild, checked: boolean) {
    if (phase() !== "review" || !canSelectRebuild(row) || row.permission && !selected().includes(row.permission.ownerKey)) return;
    if (checked) excludedOwners.delete(row.entry.id);
    else excludedOwners.add(row.entry.id);
    setSelected(previous => checked ? [...new Set([...previous, row.entry.id])] : previous.filter(key => key !== row.entry.id));
  }
  onCleanup(() => { disposed = true; generation += 1; clearExpiry(); request?.abort(); });
  return { opened, phase, review, eligible, isEligible, plans, issues, hasRevoked, settingsPlans, connectionPlans, renewingDestinations, waitsForDestination, waitsForToolChanges, attention, readyCount, selected, results, message, completedCount, activeLabel,
    indexes: options.indexes, rebuilds, indexReadFailed, rebuildsChanged, eligibleCount, selectRebuild, canSelectRebuild,
    available, busy, canAllow, stopRequested, startReview, allow, select, close, invalidate, cancelRemaining };
}
export type UpdatePermissionsController = ReturnType<typeof createUpdatePermissionsController>;
