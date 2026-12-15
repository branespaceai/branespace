import type { RemoteCatalogAccess, RemoteCatalogOperation } from "../../../contracts/connections/remoteTools";
import { RemoteCatalogAccessReviewError, RemoteCatalogLoadError, sameCatalogAccess } from "../../../contracts/connections/remoteTools";
import { FUNCTION_TOOL_FAMILY, FunctionToolProfileMutationError, type FunctionToolOption, type FunctionToolProfile,
  type FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
import { modelContracts } from "../profiles/configuration/functionToolInputSupport";
import type { FunctionModelReview, NativeToolSelection, NativeToolOption, OnboardingOperations } from "../../../contracts/onboarding/onboarding";
import { UpdatePermissionAuthorizationError, type UpdatePermissionEntry, type UpdateSetupItem } from "../../../contracts/plugins/updateSetup";
import { inspectCatalog, renewCatalog, sameTarget, type CatalogServices, type CatalogReview } from "./gatewayRenewal";
import { nativeToolBindings, savedNativeSelections } from "../profiles/nativeTools/nativeToolSelections";

export interface ProfileRenewalServices {
  profiles: FunctionToolProfileOperations;
  remote?: CatalogServices;
  listModelOptions?: AgenticViewOperations["listModelOptions"];
  native?: Pick<OnboardingOperations, "reviewFunctionModel" | "checkFunctionModel" | "listNativeToolOptions" | "checkNativeToolCompatibility">;
}
export function needsToolSelectionReview(item: UpdateSetupItem | UpdatePermissionEntry) {
  const reasons = "reasonCodes" in item ? item.reasonCodes : [item.reasonCode];
  return item.target.family === FUNCTION_TOOL_FAMILY &&
    (reasons.includes("profile_binding_changed") || reasons.includes("profile_catalog_expired"));
}
export interface ProfileRenewal {
  profile: FunctionToolProfile;
  modelCheck?: FunctionModelReview;
  modelScope?: string;
  modelEgress: string;
  computer: string;
  computerLabel: string;
  catalogs: readonly CatalogReview[];
  native: readonly NativeToolOption[];
  // Null is a reviewed removal. Undefined keeps a saved choice pending
  // a model check or catalog read, never a selector for a write.
  selection: readonly (FunctionToolOption | null | undefined)[];
  snapshotId?: string;
}
function changed(): never { throw new UpdatePermissionAuthorizationError("rejected"); }
export class UpdatedCatalogNeedsReview extends UpdatePermissionAuthorizationError {
  constructor() { super("rejected"); }
}
const sameModel = (a: NativeToolSelection, b: NativeToolSelection) => a.capabilityName === b.capabilityName && a.modelId === b.modelId &&
  a.providerId === b.providerId && a.providerPluginId === b.providerPluginId;

async function catalogReviews(profile: FunctionToolProfile, remote: ProfileRenewalServices["remote"], signal: AbortSignal,
  previews: readonly CatalogReview[]) {
  const catalogs: CatalogReview[] = [];
  for (const tool of profile.functionToolBindings) {
    if (tool.sourceClass !== "remote_mcp") continue;
    if (!remote || !tool.connectionId) changed();
    const target = { sourceId: tool.sourceId, connectionId: tool.connectionId };
    if (catalogs.some(row => sameTarget(row, target))) continue;
    try {
      catalogs.push(await inspectCatalog(remote, target, signal, previews));
    } catch (error) {
      if (error instanceof RemoteCatalogAccessReviewError) throw error;
      changed();
    }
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
export async function inspectProfileRenewal(entry: UpdatePermissionEntry, services: ProfileRenewalServices, signal: AbortSignal,
  forSave = false, previews: readonly CatalogReview[] = []): Promise<ProfileRenewal> {
  const target = entry.target;
  if (target.family !== FUNCTION_TOOL_FAMILY || !target.profileId || !target.profileRevision) changed();
  const profile = await services.profiles.inspectFunctionToolProfile({ presetId: target.profileId, signal });
  if (profile.presetId !== target.profileId || profile.revision !== target.profileRevision || profile.status !== "active" || profile.family !== target.family) changed();
  const choices = await services.profiles.listFunctionToolCompositionOptions({ executionProfile: profile.executionProfile, signal });
  const model = choices.modelOptions.find(item => item.providerId === profile.modelProviderId && item.providerPluginId === profile.modelProviderPluginId && item.modelId === profile.modelId);
  const computer = choices.computerOptions.find(item => item.computerSelectionId === profile.computerSelectionId);
  if (!computer || choices.executionProfile !== profile.executionProfile ||
    !choices.agentOptions.some(item => item.providerId === profile.agentProviderId && item.providerPluginId === profile.agentProviderPluginId)) changed();
  const contractId = modelContracts[profile.executionProfile];
  let modelCheck: FunctionModelReview | undefined;
  let modelEgress = model?.dataEgressClass;
  if (!model) {
    // A provider release can invalidate a previously checked package. A full
    // choices page is inconclusive, so never suggest a charge for pagination.
    if (forSave || choices.modelOptions.length >= 256 || !services.listModelOptions ||
      !services.native?.reviewFunctionModel || !services.native.checkFunctionModel ||
      profile.functionToolBindings.some(tool => !tool.toolScopeDigest)) changed();
    const provider = await services.listModelOptions(profile.modelProviderId, { signal });
    if (provider.state !== "ready" || provider.providerId !== profile.modelProviderId ||
      provider.providerPluginId !== profile.modelProviderPluginId || provider.capabilityName !== "model.infer" ||
      provider.options.some(item => item.modelId === profile.modelId && item.availability !== "available")) changed();
    modelEgress = provider.dataEgressClass ?? undefined;
    modelCheck = await reviewModel(profile, services, signal);
  }
  if (!modelEgress) changed();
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
  const catalogs = await catalogReviews(profile, services.remote, signal, forSave ? [] : previews);
  const common = { profile, modelEgress, computer: computer.resourceReference, computerLabel: computer.displayLabel, catalogs, native };
  // No snapshot or save selectors exist until Core confirms the exact model.
  if (modelCheck) return { ...common, modelCheck, selection: profile.functionToolBindings.map(() => undefined) };
  const options = await services.profiles.listFunctionToolOptions({
    previewOnly: !forSave,
    executionProfile: profile.executionProfile, modelProviderId: profile.modelProviderId, modelId: profile.modelId,
    presetId: profile.presetId, presetRevision: profile.revision, remoteCatalogOperationIds: catalogs.flatMap(row => row.operation ? [row.operation.operationId] : []), signal,
  });
  if (options.presetId !== profile.presetId || options.presetRevision !== profile.revision || !options.modelScopeDigest ||
    options.modelContractId !== contractId || options.modelId !== profile.modelId || options.modelProviderId !== profile.modelProviderId) changed();
  return { ...common, modelScope: options.modelScopeDigest, snapshotId: options.snapshotId,
    selection: profile.functionToolBindings.map(tool => currentTool(tool, options.options, catalogs)) };
}

async function reviewModel(profile: FunctionToolProfile, services: ProfileRenewalServices, signal: AbortSignal) {
  const target = { providerId: profile.modelProviderId, providerPluginId: profile.modelProviderPluginId,
    modelId: profile.modelId, contractId: modelContracts[profile.executionProfile] };
  const check = await services.native!.reviewFunctionModel!({ ...target, signal });
  if (check.providerId !== target.providerId || check.providerPluginId !== target.providerPluginId ||
    check.modelId !== target.modelId || check.contractId !== target.contractId || !check.scopeDigest || !check.connectionId) changed();
  return check;
}

export type CatalogReceipt = { before: CatalogReview; active: RemoteCatalogAccess };

function sameGatewayScope(saved: FunctionToolOption, current: FunctionToolOption) {
  return saved.sourceClass === "remote_mcp" && current.sourceClass === "remote_mcp" &&
    !!saved.gatewayRenewalDigest && saved.gatewayRenewalDigest === current.gatewayRenewalDigest &&
    saved.selectionKey === current.selectionKey && saved.publicName === current.publicName &&
    saved.riskClass === current.riskClass &&
    saved.effectClass === current.effectClass && saved.dataEgressClass === current.dataEgressClass;
}

export function renewingGateway(plan: ProfileRenewal) {
  return plan.catalogs.some(row => row.gateway || row.access.grantStatus !== "active") ||
    plan.selection.some((tool, i) => tool && tool.toolScopeDigest !== plan.profile.functionToolBindings[i].toolScopeDigest &&
      sameGatewayScope(plan.profile.functionToolBindings[i], tool));
}

export function renewsProfileAccess(plan: ProfileRenewal) {
  // For mixed profiles Core supplies prior agent-use evidence on the saved
  // remote bindings. Other profiles need a fresh grant table after the save.
  return renewingGateway(plan) || !!plan.modelCheck && plan.profile.functionToolBindings.some(t => t.sourceClass === "remote_mcp");
}

export function unconfirmedGatewayAccess(plan: ProfileRenewal) {
  return renewsProfileAccess(plan) && plan.profile.functionToolBindings.some(tool =>
    tool.sourceClass === "remote_mcp" && !tool.gatewayRenewalDigest);
}

function compare(before: ProfileRenewal, now: ProfileRenewal, receipts: readonly CatalogReceipt[]) {
  if (before.selection.length !== now.selection.length || before.profile.executionProfile !== now.profile.executionProfile) changed();
  if (now.modelCheck && (before.modelCheck?.scopeDigest !== now.modelCheck.scopeDigest ||
    before.modelCheck.connectionId !== now.modelCheck.connectionId)) changed();
  if ((!before.modelCheck && before.modelScope !== now.modelScope) || before.modelEgress !== now.modelEgress || before.computer !== now.computer ||
    before.profile.revision !== now.profile.revision || before.profile.functionToolBindingSetDigest !== now.profile.functionToolBindingSetDigest ||
    before.native.length !== now.native.length || before.catalogs.length !== now.catalogs.length) changed();
  for (const [index, old] of before.native.entries()) {
    const current = now.native[index]!;
    if (!sameModel(old, current) || old.checkScopeDigest !== current.checkScopeDigest ||
      old.compatibility !== "unverified" && current.compatibility === "unverified") changed();
  }
  for (const [index, old] of before.catalogs.entries()) {
    const current = now.catalogs[index]!;
    const renewed = receipts.find(row => sameCatalogAccess(old.access, row.before.access));
    if (!sameCatalogAccess(renewed?.active ?? old.access, current.access) || old.operation && !current.operation ||
      !!current.gateway !== (!!old.gateway && !renewed)) changed();
  }
  for (const [index, tool] of before.selection.entries()) {
    const current = now.selection[index];
    const saved = before.profile.functionToolBindings[index]!;
    if (saved.gatewayRenewalDigest !== now.profile.functionToolBindings[index]?.gatewayRenewalDigest) changed();
    if (tool === null && current !== null || tool && (tool.reviewDigest !== current?.reviewDigest ||
      tool.toolScopeDigest !== current?.toolScopeDigest || tool.selectionKey !== current?.selectionKey)) changed();
    // The model check or an expired catalog hid this tool. Core can prove
    // the old scope, but a different or missing tool needs a visible new review.
    if (tool !== undefined || current === undefined) continue;
    if (current && current.toolScopeDigest === saved.toolScopeDigest &&
      current.publicName === saved.publicName && current.publicDescription === saved.publicDescription &&
      current.effectClass === saved.effectClass && current.riskClass === saved.riskClass && current.dataEgressClass === saved.dataEgressClass) continue;
    if (before.modelCheck) throw new UpdatedCatalogNeedsReview();
    const reviewed = before.catalogs.find(row => row.sourceId === saved.sourceId && row.connectionId === saved.connectionId);
    if (!current || !sameGatewayScope(saved, current) || current.publicDescription !== saved.publicDescription || !reviewed ||
      !receipts.some(row => sameCatalogAccess(reviewed.access, row.before.access))) throw new UpdatedCatalogNeedsReview();
  }
}

export function changesSelectedTools(plan: ProfileRenewal) {
  return plan.selection.some((option, index) => option === null ||
    option !== undefined && option.toolScopeDigest !== plan.profile.functionToolBindings[index]!.toolScopeDigest &&
      !sameGatewayScope(plan.profile.functionToolBindings[index], option));
}

export function requiresToolChoice(plan: ProfileRenewal) {
  return unconfirmedGatewayAccess(plan) || plan.selection.some((current, index) => {
    if (current === null) return true;
    if (current === undefined) return false;
    const saved = plan.profile.functionToolBindings[index]!;
    return (saved.sourceClass === "remote_mcp" && current.toolScopeDigest !== saved.toolScopeDigest && !sameGatewayScope(saved, current)) ||
      current.riskClass !== saved.riskClass || current.effectClass !== saved.effectClass ||
      current.dataEgressClass !== saved.dataEgressClass || current.publicName !== saved.publicName ||
      current.publicDescription !== saved.publicDescription;
  });
}

export function needsProfileRenewal(plan: ProfileRenewal) {
  return !!plan.modelCheck || plan.native.some(item => item.compatibility === "unverified") ||
    plan.selection.some((tool, index) => tool?.reviewDigest !== plan.profile.functionToolBindings[index]!.reviewDigest);
}

/** Each write uses the existing owner, a fresh fenced snapshot and the user's reviewed targets. */
export async function applyProfileRenewal(entry: UpdatePermissionEntry, before: ProfileRenewal, services: ProfileRenewalServices,
  signal: AbortSignal, progress: (label: string) => void, requireCurrent: () => void, receipts: CatalogReceipt[], checks: Set<string>) {
  // A second profile can reuse a confirmed receipt, never retry a paid check.
  function beginCheck(scope: string) {
    requireCurrent();
    if (checks.has(scope)) changed();
    checks.add(scope);
    return crypto.randomUUID();
  }
  requireCurrent();
  let now = before;
  // When only the save remains, its fresh snapshot below also verifies the review.
  if (before.modelCheck || !needsProfileRenewal(before) || before.native.some(item => item.compatibility !== "supported") ||
    before.catalogs.some(row => (row.operation?.expiresAtEpochMs ?? 0) <= Date.now())) {
    now = await inspectProfileRenewal(entry, services, signal);
    compare(before, now, receipts);
  }
  if (before.modelCheck) {
    const check = before.modelCheck;
    if (now.modelCheck) {
      const operationId = beginCheck(check.scopeDigest);
      progress(`Checking tool support for ${check.modelId}`);
      const response = await services.native!.checkFunctionModel!({ providerId: check.providerId, providerPluginId: check.providerPluginId,
        modelId: check.modelId, contractId: check.contractId, operationId, expectedScopeDigest: check.scopeDigest, allowBillableCheck: true, signal });
      if (response.operationId !== operationId || response.state === "outcome_unknown") throw new UpdatePermissionAuthorizationError("unknown");
      if (response.state !== "supported") changed();
      requireCurrent();
      now = await inspectProfileRenewal(entry, services, signal);
      if (now.modelCheck) changed();
      compare(before, now, receipts);
    }
    const current = await reviewModel(now.profile, services, signal);
    if (check.scopeDigest !== current.scopeDigest || check.connectionId !== current.connectionId) changed();
    // Pin the newly available editor scope separately from the paid check.
    before = now;
  }
  const expiredCatalogs = now.catalogs.filter(row => !row.operation);
  for (const catalog of expiredCatalogs) {
    requireCurrent();
    progress(`Reading tools from ${catalog.access.endpoint}`);
    let access = catalog.access;
    if (catalog.gateway || access.grantStatus !== "active") {
      access = await renewCatalog(services.remote!, catalog, signal, requireCurrent);
      receipts.push({ before: catalog, active: access });
      requireCurrent();
    }
    let result: RemoteCatalogOperation;
    try {
      result = await services.remote!.loadRemoteCatalog({ sourceId: catalog.sourceId, connectionId: catalog.connectionId,
        expectedAccess: access, signal, ...(access !== catalog.access && { refresh: true }) });
    } catch (error) {
      throw new UpdatePermissionAuthorizationError(error instanceof RemoteCatalogLoadError && error.state !== "outcome_unknown" ? "rejected" : "unknown");
    }
    if (result.dispatchStatus === "unknown" || !sameTarget(catalog, result)) throw new UpdatePermissionAuthorizationError("unknown");
    if (result.status !== "observed" || !result.catalogAvailable) changed();
  }
  if (expiredCatalogs.length) {
    requireCurrent();
    now = await inspectProfileRenewal(entry, services, signal);
    compare(before, now, receipts);
    if (now.catalogs.some(row => !row.operation) || now.selection.includes(undefined)) changed();
    // Pin the exact discovered release for every subsequent check and the final save.
    before = now;
  }
  const uncheckedModels = now.native.filter(item => item.compatibility === "unverified");
  for (const option of uncheckedModels) {
    const operationId = beginCheck(option.checkScopeDigest!);
    progress(`Checking ${option.modelId} for ${option.capabilityName === "image.generate" ? "image generation" : "web search"}`);
    const response = await services.native!.checkNativeToolCompatibility!({ capabilityName: option.capabilityName, modelId: option.modelId,
      providerId: option.providerId, providerPluginId: option.providerPluginId, expectedScopeDigest: option.checkScopeDigest!,
      operationId, allowBillableCheck: true, signal });
    if (response.operationId !== operationId || response.state === "outcome_unknown") throw new UpdatePermissionAuthorizationError("unknown");
    if (response.state !== "supported") changed();
  }
  if (uncheckedModels.length) {
    requireCurrent();
    now = await inspectProfileRenewal(entry, services, signal);
    compare(before, now, receipts);
  }
  if (now.native.some(item => item.compatibility === "unverified") || now.selection.includes(undefined)) changed();
  if (!needsProfileRenewal(now)) return;
  requireCurrent();
  now = await inspectProfileRenewal(entry, services, signal, true);
  compare(before, now, receipts);
  if (!now.snapshotId || now.native.some(item => item.compatibility === "unverified") || now.selection.includes(undefined)) changed();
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
