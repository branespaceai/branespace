import type { RemoteCatalogAccess, RemoteCatalogOperation, RemoteTarget, RemoteToolOperations } from "../../../contracts/connections/remoteTools";
import { RemoteCatalogLoadError, sameCatalogAccess } from "../../../contracts/connections/remoteTools";
import { FUNCTION_TOOL_FAMILY, FunctionToolProfileMutationError, type FunctionToolOption, type FunctionToolProfile,
  type FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import type { NativeToolSelection, NativeToolOption, OnboardingOperations } from "../../../contracts/onboarding/onboarding";
import { UpdatePermissionAuthorizationError, type UpdatePermissionEntry, type UpdateSetupItem } from "../../../contracts/plugins/updateSetup";
import { nativeToolBindings, savedNativeSelections } from "../profiles/nativeTools/nativeToolSelections";

export interface ProfileRenewalServices {
  profiles: FunctionToolProfileOperations;
  remote?: Pick<RemoteToolOperations, "inspectLatestRemoteCatalog" | "reviewRemoteCatalogAccess" | "loadRemoteCatalog">;
  native?: Pick<OnboardingOperations, "listNativeToolOptions" | "checkNativeToolCompatibility">;
}
export function needsToolSelectionReview(item: UpdateSetupItem | UpdatePermissionEntry) {
  const reasons = "reasonCodes" in item ? item.reasonCodes : [item.reasonCode];
  return item.target.family === FUNCTION_TOOL_FAMILY &&
    (reasons.includes("profile_binding_changed") || reasons.includes("profile_catalog_expired"));
}
interface CatalogReview extends RemoteTarget {
  access: RemoteCatalogAccess;
  operation?: RemoteCatalogOperation;
}
export interface ProfileRenewal {
  profile: FunctionToolProfile;
  modelScope: string;
  modelEgress: string;
  computer: string;
  computerLabel: string;
  catalogs: readonly CatalogReview[];
  native: readonly NativeToolOption[];
  // The saved tool order is retained. Null is a reviewed removal. Undefined
  // means its exact connection still needs an already-authorized catalog read.
  selection: readonly (FunctionToolOption | null | undefined)[];
  snapshotId: string;
}
function changed(): never { throw new UpdatePermissionAuthorizationError("rejected"); }
export class UpdatedCatalogNeedsReview extends UpdatePermissionAuthorizationError {
  constructor() { super("rejected"); }
}
const sameTarget = (a: RemoteTarget, b: RemoteTarget) => a.connectionId === b.connectionId && a.sourceId === b.sourceId;
const sameModel = (a: NativeToolSelection, b: NativeToolSelection) => a.capabilityName === b.capabilityName && a.modelId === b.modelId &&
  a.providerId === b.providerId && a.providerPluginId === b.providerPluginId;

async function catalogReviews(profile: FunctionToolProfile, remote: ProfileRenewalServices["remote"], signal: AbortSignal) {
  const catalogs: CatalogReview[] = [];
  for (const tool of profile.functionToolBindings) {
    if (tool.sourceClass !== "remote_mcp") continue;
    if (!remote || !tool.connectionId) changed();
    const target = { sourceId: tool.sourceId, connectionId: tool.connectionId };
    if (catalogs.some(row => sameTarget(row, target))) continue;
    const latest = await remote.inspectLatestRemoteCatalog({ ...target, signal });
    const operation = latest.operation;
    if (!sameTarget(latest, target) || operation && (!sameTarget(operation, target) ||
      operation.dispatchStatus === "unknown" || !["rejected", "observed"].includes(operation.status) ||
      operation.diagnosticCode === "credential_reflection_blocked")) changed();
    const access = await remote.reviewRemoteCatalogAccess({ ...target, signal });
    if (!sameTarget(access, target) || access.grantStatus !== "active" || access.grantRevision === null) changed();
    const usable = operation?.status === "observed" && operation.catalogAvailable && (operation.expiresAtEpochMs ?? 0) > Date.now();
    catalogs.push({ ...target, access, operation: usable ? operation : undefined });
  }
  return catalogs;
}

function currentTool(saved: FunctionToolOption, options: readonly FunctionToolOption[], catalogs: readonly CatalogReview[]) {
  if (!saved.toolScopeDigest) changed();
  const catalog = saved.sourceClass === "remote_mcp" ? catalogs.find(row => row.sourceId === saved.sourceId && row.connectionId === saved.connectionId) : undefined;
  if (catalog && !catalog.operation) return undefined;
  const matches = options.filter(row => row.selectionKey === saved.selectionKey);
  if (!matches.length) return null;
  if (matches.length !== 1) changed();
  const current = matches[0]!;
  if (!current.toolScopeDigest || current.sourceClass !== saved.sourceClass || current.sourceId !== saved.sourceId ||
    current.providerId !== saved.providerId || current.connectionId !== saved.connectionId ||
    current.projectionId !== saved.projectionId || current.remoteToolId !== saved.remoteToolId ||
    (catalog && (current.catalogOperationId !== catalog.operation!.operationId || current.connectionId !== catalog.connectionId))) changed();
  return current;
}

/** Read the same saved revision and current owner options used by the editor. No provider calls. */
export async function inspectProfileRenewal(entry: UpdatePermissionEntry, services: ProfileRenewalServices, signal: AbortSignal, forSave = false): Promise<ProfileRenewal> {
  const target = entry.target;
  if (target.family !== FUNCTION_TOOL_FAMILY || !target.profileId || !target.profileRevision) changed();
  const profile = await services.profiles.inspectFunctionToolProfile({ presetId: target.profileId, signal });
  if (profile.presetId !== target.profileId || profile.revision !== target.profileRevision || profile.status !== "active" || profile.family !== target.family) changed();
  const choices = await services.profiles.listFunctionToolCompositionOptions({ executionProfile: profile.executionProfile, signal });
  const model = choices.modelOptions.find(item => item.providerId === profile.modelProviderId && item.providerPluginId === profile.modelProviderPluginId && item.modelId === profile.modelId);
  const computer = choices.computerOptions.find(item => item.computerSelectionId === profile.computerSelectionId);
  if (!model || !computer || choices.executionProfile !== profile.executionProfile ||
    !choices.agentOptions.some(item => item.providerId === profile.agentProviderId && item.providerPluginId === profile.agentProviderPluginId)) changed();
  const selections = savedNativeSelections(profile);
  const native: NativeToolOption[] = [];
  if (selections.length) {
    if (!services.native?.listNativeToolOptions) changed();
    const page = await services.native.listNativeToolOptions({ selections, signal });
    if (page.nextCursor || page.options.length !== selections.length) changed();
    for (const selected of selections) {
      const option = page.options.find(candidate => sameModel(candidate, selected));
      if (!option?.checkScopeDigest || (option.compatibility === "unverified" && !services.native.checkNativeToolCompatibility)) changed();
      native.push(option);
    }
  }
  const catalogs = await catalogReviews(profile, services.remote, signal);
  const options = await services.profiles.listFunctionToolOptions({
    previewOnly: !forSave,
    executionProfile: profile.executionProfile, modelProviderId: profile.modelProviderId, modelId: profile.modelId,
    presetId: profile.presetId, presetRevision: profile.revision, remoteCatalogOperationIds: catalogs.flatMap(row => row.operation ? [row.operation.operationId] : []), signal,
  });
  if (options.presetId !== profile.presetId || options.presetRevision !== profile.revision || !options.modelScopeDigest ||
    options.modelId !== profile.modelId || options.modelProviderId !== profile.modelProviderId) changed();
  return { profile, modelScope: options.modelScopeDigest, modelEgress: model.dataEgressClass, computer: computer.resourceReference,
    computerLabel: computer.displayLabel, catalogs, native, snapshotId: options.snapshotId,
    selection: profile.functionToolBindings.map(tool => currentTool(tool, options.options, catalogs)) };
}

function compare(before: ProfileRenewal, now: ProfileRenewal) {
  if (before.modelScope !== now.modelScope || before.modelEgress !== now.modelEgress || before.computer !== now.computer ||
    before.profile.revision !== now.profile.revision || before.profile.functionToolBindingSetDigest !== now.profile.functionToolBindingSetDigest ||
    before.native.length !== now.native.length || before.catalogs.length !== now.catalogs.length) changed();
  for (const [index, old] of before.native.entries()) {
    const current = now.native[index]!;
    if (!sameModel(old, current) || old.checkScopeDigest !== current.checkScopeDigest ||
      old.compatibility !== "unverified" && current.compatibility === "unverified") changed();
  }
  for (const [index, old] of before.catalogs.entries()) {
    const current = now.catalogs[index]!;
    if (!sameCatalogAccess(old.access, current.access) || old.operation && !current.operation) changed();
  }
  for (const [index, tool] of before.selection.entries()) {
    const current = now.selection[index];
    if (tool === null && current !== null || tool && (tool.reviewDigest !== current?.reviewDigest ||
      tool.toolScopeDigest !== current?.toolScopeDigest || tool.selectionKey !== current?.selectionKey)) changed();
    // An expired list concealed the tool at review time. Discovery can prove
    // the old scope, but a different or missing tool needs a visible new review.
    if (tool === undefined && current !== undefined &&
      (!current || current.toolScopeDigest !== before.profile.functionToolBindings[index]!.toolScopeDigest)) {
      throw new UpdatedCatalogNeedsReview();
    }
  }
}

export function changesSelectedTools(plan: ProfileRenewal) {
  return plan.selection.some((option, index) => option === null ||
    option !== undefined && option.toolScopeDigest !== plan.profile.functionToolBindings[index]!.toolScopeDigest);
}

export function requiresToolChoice(plan: ProfileRenewal) {
  return plan.selection.some((current, index) => {
    if (current === null) return true;
    if (current === undefined) return false;
    const saved = plan.profile.functionToolBindings[index]!;
    return (saved.sourceClass === "remote_mcp" && current.toolScopeDigest !== saved.toolScopeDigest) ||
      current.riskClass !== saved.riskClass || current.effectClass !== saved.effectClass ||
      current.dataEgressClass !== saved.dataEgressClass || current.publicName !== saved.publicName ||
      current.publicDescription !== saved.publicDescription;
  });
}

export function needsProfileRenewal(plan: ProfileRenewal) {
  return plan.native.some(item => item.compatibility === "unverified") ||
    plan.selection.some((tool, index) => tool?.reviewDigest !== plan.profile.functionToolBindings[index]!.reviewDigest);
}

/** Each write uses the existing owner, a fresh fenced snapshot and the user's reviewed targets. */
export async function applyProfileRenewal(entry: UpdatePermissionEntry, before: ProfileRenewal, services: ProfileRenewalServices,
  signal: AbortSignal, progress: (label: string) => void, requireCurrent: () => void) {
  requireCurrent();
  let now = await inspectProfileRenewal(entry, services, signal);
  compare(before, now);
  const expiredCatalogs = now.catalogs.filter(row => !row.operation);
  for (const catalog of expiredCatalogs) {
    requireCurrent();
    progress(`Reading tools from ${catalog.access.endpoint}`);
    const access = catalog.access;
    let result: RemoteCatalogOperation;
    try {
      result = await services.remote!.loadRemoteCatalog({ sourceId: catalog.sourceId, connectionId: catalog.connectionId,
        expectedAccess: access, signal });
    } catch (error) {
      throw new UpdatePermissionAuthorizationError(error instanceof RemoteCatalogLoadError && error.state !== "outcome_unknown" ? "rejected" : "unknown");
    }
    if (result.dispatchStatus === "unknown" || !sameTarget(catalog, result)) throw new UpdatePermissionAuthorizationError("unknown");
    if (result.status !== "observed" || !result.catalogAvailable) changed();
  }
  if (expiredCatalogs.length) {
    requireCurrent();
    now = await inspectProfileRenewal(entry, services, signal);
    compare(before, now);
    if (now.catalogs.some(row => !row.operation) || now.selection.includes(undefined)) changed();
  }
  const uncheckedModels = now.native.filter(item => item.compatibility === "unverified");
  for (const option of uncheckedModels) {
    requireCurrent();
    progress(`Checking ${option.modelId} for ${option.capabilityName === "image.generate" ? "image generation" : "web search"}`);
    const operationId = crypto.randomUUID();
    const response = await services.native!.checkNativeToolCompatibility!({ capabilityName: option.capabilityName, modelId: option.modelId,
      providerId: option.providerId, providerPluginId: option.providerPluginId, expectedScopeDigest: option.checkScopeDigest!,
      operationId, allowBillableCheck: true, signal });
    if (response.operationId !== operationId || response.state === "outcome_unknown") throw new UpdatePermissionAuthorizationError("unknown");
    if (response.state !== "supported") changed();
  }
  if (uncheckedModels.length) {
    requireCurrent();
    now = await inspectProfileRenewal(entry, services, signal);
    compare(before, now);
  }
  if (now.native.some(item => item.compatibility === "unverified") || now.selection.includes(undefined)) changed();
  if (!needsProfileRenewal(now)) return;
  requireCurrent();
  now = await inspectProfileRenewal(entry, services, signal, true);
  compare(before, now);
  if (now.native.some(item => item.compatibility === "unverified") || now.selection.includes(undefined)) changed();
  const profile = now.profile;
  const selected = now.selection.filter((tool): tool is FunctionToolOption => tool != null);
  requireCurrent();
  progress(`Saving ${profile.displayName}`);
  try {
    const result = await services.profiles.replaceFunctionToolProfile({
      presetId: profile.presetId, expectedRevision: profile.revision, executionProfile: profile.executionProfile, displayName: profile.displayName,
      agentProviderId: profile.agentProviderId, agentProviderPluginId: profile.agentProviderPluginId,
      modelProviderId: profile.modelProviderId, modelProviderPluginId: profile.modelProviderPluginId, modelId: profile.modelId,
      compactionProviderId: profile.compactionProviderId, compactionProviderPluginId: profile.compactionProviderPluginId,
      memoryMode: profile.memoryMode, memoryPluginId: profile.memoryPluginId, memoryRecallProviderId: profile.memoryRecallProviderId,
      memoryObserveProviderId: profile.memoryObserveProviderId, memoryScopeId: profile.memoryScopeId,
      ...nativeToolBindings(profile), computerResourceReference: now.computer, snapshotId: now.snapshotId,
      bindingIds: selected.map(tool => tool.bindingId), signal,
    });
    if (result.preset.presetId !== profile.presetId || result.preset.status !== "active" ||
      result.changed !== (result.preset.revision !== profile.revision) ||
      result.preset.functionToolBindings.length !== selected.length ||
      result.preset.functionToolBindings.some((tool, index) => tool.reviewDigest !== selected[index]!.reviewDigest)) {
      throw new UpdatePermissionAuthorizationError("unknown");
    }
    if (result.changed) return result.preset;
  } catch (error) {
    throw new UpdatePermissionAuthorizationError(error instanceof FunctionToolProfileMutationError && error.outcome !== "outcome_unknown" ? "rejected" : "unknown");
  }
}
