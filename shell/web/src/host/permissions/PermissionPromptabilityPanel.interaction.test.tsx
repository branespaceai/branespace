import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { TrustedCommandOperations } from "../../bridge/governance/authority/trustedShellSession";
import type { PermissionPromptabilityResponse } from "../../contracts/governance/permissions/permissionPromptability";
import type { PermissionRecoveryResponse } from "../../contracts/governance/permissions/permissionRecovery";
import { PermissionPromptabilityPanel } from "./PermissionPromptabilityPanel";

const fetchPromptability = vi.fn<TrustedCommandOperations["fetchPermissionPromptability"]>();
const recoverGate = vi.fn<TrustedCommandOperations["recoverPermissionGate"]>();
const commands: TrustedCommandOperations = {
  scheduler: { snapshot: vi.fn(), save: vi.fn(), control: vi.fn(), profiles: vi.fn() },
  updateSetup: { inspectUpdateSetup: vi.fn() },
  routingProfiles: { listProfiles: vi.fn(), inspectProfile: vi.fn(), createProfile: vi.fn(), replaceProfile: vi.fn(), deleteProfile: vi.fn(), listChoices: vi.fn(), review: vi.fn(), authorize: vi.fn() },
  listChannelSetup: vi.fn(),
  channelSetupCommand: vi.fn(),
  listNotifications: vi.fn(),
  changeNotificationAttention: vi.fn(),
  changeNotificationAttentionBatch: vi.fn(),
  listBackgroundWork: vi.fn(),
  inspectRelevanceIndexes: vi.fn(),
  startRelevanceReindex: vi.fn(),
  acknowledgeReportingGap: vi.fn(), readOperationalStatus: vi.fn(),
  readOperationalFailureHistory: vi.fn(),
  requestOperationalRecovery: vi.fn(),
  inspectPolicy: vi.fn(),
  replacePolicy: vi.fn(),
  inspectAgentPolicy: vi.fn(),
  replaceAgentPolicy: vi.fn(),
  inspectSelection: vi.fn(),
  replaceSelection: vi.fn(),
  inspectFeedback: vi.fn(),
  setFeedback: vi.fn(),
  refreshFunctionToolCatalogs: vi.fn().mockResolvedValue(undefined),
  listRememberedToolConsents: vi.fn().mockResolvedValue({ approvals: [], nextCursor: null }),
  revokeRememberedToolConsent: vi.fn(),
  inspectPluginInventory: vi.fn(),
  readPluginPreview: vi.fn(),
  installPlugin: vi.fn(),
  enablePlugin: vi.fn(),
  disablePlugin: vi.fn(),
  uninstallPlugin: vi.fn(),
  activatePlugin: vi.fn(),
  listPluginRegistries: vi.fn(),
  inspectPluginRegistry: vi.fn(),
  probePluginRegistry: vi.fn(),
  addPluginRegistry: vi.fn(),
  updatePluginRegistry: vi.fn(),
  deletePluginRegistry: vi.fn(),
  listPluginRegistryCatalog: vi.fn(),
  sessionWorkspace: {
    readAgentSessionCreationReceipt: async () => null,
    waitForAgentSessionCorpusRevision: vi.fn(),
    listAgentSessions: vi.fn(),
    createAgentSession: vi.fn(),
    renameAgentSession: vi.fn(),
    archiveAgentSession: vi.fn(),
    restoreAgentSession: vi.fn(),
    deleteAgentSessionPermanently: vi.fn(),
  },
  bindAgenticView: vi.fn(),
  preflightSystemProviderProbe: vi.fn(),
  invokeSystemProviderProbe: vi.fn(),
  fetchPermissionPromptability: fetchPromptability,
  recoverPermissionGate: recoverGate,
  previewMemoryRebuild: vi.fn(),
  startMemoryRebuild: vi.fn(),
  memoryRebuildStatus: vi.fn(),
  cancelMemoryRebuild: vi.fn(),
  queryMemoryItems: vi.fn(),
  forgetMemoryItem: vi.fn(),
  listDomainRecordTypes: vi.fn(),
  queryDomainRecords: vi.fn(),
  readDomainRecord: vi.fn(),
  createDomainRecord: vi.fn(),
  replaceDomainRecord: vi.fn(),
  tombstoneDomainRecord: vi.fn(),
  querySpatialSemanticRecordNeighborhood: vi.fn(),
  queryPagedSpatialSemanticRecordNeighborhood: vi.fn(),
  listPluginViewTypes: vi.fn(),
  readPluginViewAsset: vi.fn(),
  inspectDefaultConnectionCredential: vi.fn(),
  configureDefaultConnectionCredential: vi.fn(),
  listConnections: vi.fn(),
  createConnection: vi.fn(),
  updateConnection: vi.fn(),
  setDefaultConnection: vi.fn(),
  disableConnection: vi.fn(),
  deleteConnection: vi.fn(),
  listRemoteSources: vi.fn(),
  inspectRemoteSource: vi.fn(),
  createRemoteSource: vi.fn(),
  updateRemoteSource: vi.fn(),
  disableRemoteSource: vi.fn(),
  deleteRemoteSource: vi.fn(),
  listRemoteClientOptions: vi.fn(),
  inspectRemoteClientSelection: vi.fn(),
  saveRemoteClientSelection: vi.fn(),
  clearRemoteClientSelection: vi.fn(),
  reviewRemoteCatalogAccess: vi.fn(),
  authorizeRemoteCatalog: vi.fn(),
  revokeRemoteCatalog: vi.fn(),
  discoverRemoteCatalog: vi.fn(), loadRemoteCatalog: vi.fn(),
  inspectLatestRemoteCatalog: vi.fn(),
  inspectRemoteCatalogOperation: vi.fn(),
  listFunctionToolProfiles: vi.fn(),
  inspectFunctionToolProfile: vi.fn(),
  createFunctionToolProfile: vi.fn(),
  replaceFunctionToolProfile: vi.fn(),
  deleteFunctionToolProfile: vi.fn(),
  listFunctionToolCompositionOptions: vi.fn(),
  listFunctionToolOptions: vi.fn(),
  listFunctionToolLeafDependents: vi.fn(),
  inspectFunctionToolGrants: vi.fn(),
  authorizeFunctionToolGrants: vi.fn(),
  revokeFunctionToolGrant: vi.fn(),
  listDomainRecordAuthorities: vi.fn(),
  inspectDomainRecordAuthority: vi.fn(),
  selectExternalDomainRecordAuthority: vi.fn(),
  selectLocalDomainRecordAuthority: vi.fn(),
  inspectRelevanceAuthorizations: vi.fn(),
  grantRelevanceAuthorization: vi.fn(),
  revokeRelevanceAuthorization: vi.fn(),
  inspectRelevanceMaintenanceAuthorizations: vi.fn(),
  grantRelevanceMaintenanceAuthorization: vi.fn(),
  grantRelevanceEmbeddingAuthorization: vi.fn(),
  revokeRelevanceMaintenanceAuthorization: vi.fn(),
  listPluginSettings: vi.fn(),
      replacePluginSettings: vi.fn(),
      inspectOnboarding: vi.fn(),
      prepareProvider: vi.fn(),
      applyOnboarding: vi.fn(),
      applyChatOnlyOnboarding: vi.fn(),
      onboardConnection: vi.fn(),
      listCompositionPresets: vi.fn(),
      createCompositionPreset: vi.fn(),
      setDefaultCompositionPreset: vi.fn(),
      replaceCompositionPreset: vi.fn(),
      deleteCompositionPreset: vi.fn(),
      clearDefaultCompositionPreset: vi.fn(),
      listSequentialCompositionPresets: vi.fn(),
      createSequentialCompositionPreset: vi.fn(),
      setDefaultSequentialCompositionPreset: vi.fn(),
      replaceSequentialCompositionPreset: vi.fn(),
      deleteSequentialCompositionPreset: vi.fn(),
      clearDefaultSequentialCompositionPreset: vi.fn(),
      listSequentialCompositionOptions: vi.fn(),
      listEmbeddingTargetPresets: vi.fn(),
      createEmbeddingTargetPreset: vi.fn(),
      setDefaultEmbeddingTargetPreset: vi.fn(),
      replaceEmbeddingTargetPreset: vi.fn(),
      deleteEmbeddingTargetPreset: vi.fn(),
      clearDefaultEmbeddingTargetPreset: vi.fn(),
};
const activeDisposers: Array<() => void> = [];

describe("PermissionPromptabilityPanel interaction boundary", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    fetchPromptability.mockReset();
    recoverGate.mockReset();
  });

  afterEach(() => {
    disposeActivePanels();
    document.body.replaceChildren();
  });

  test("hides the recovery action when command authority is unavailable", async () => {
    const { host, dispose } = renderUnavailablePanel();
    await waitFor(() => host.textContent?.includes("Command authority unavailable."));

    expect(queryRecoveryAction(host)).toBeUndefined();
    expect(fetchPromptability).not.toHaveBeenCalled();
    expect(recoverGate).not.toHaveBeenCalled();

    dispose();
  });

  test("renders the shared loading indicator while promptability is pending", async () => {
    const pendingPromptability = deferred<PermissionPromptabilityResponse>();
    fetchPromptability.mockReturnValueOnce(pendingPromptability.promise);

    const { host, dispose } = renderRedeemedPanel();
    await waitFor(() => fetchPromptability.mock.calls.length === 1);
    const indicator = host.querySelector<HTMLElement>(".ui-loading-indicator");
    expect(indicator?.getAttribute("role")).toBe("status");
    expect(indicator?.textContent).toBe("Reading permission promptability…");

    pendingPromptability.resolve(promptabilitySnapshot("not_promptable"));
    await waitFor(() => host.textContent?.includes("not_promptable"));
    expect(host.querySelector(".ui-loading-indicator")).toBeNull();
    dispose();
  });

  test("hides the recovery action when the snapshot is not promptable", async () => {
    fetchPromptability.mockResolvedValueOnce(promptabilitySnapshot("not_promptable"));

    const { host, dispose } = renderRedeemedPanel();
    await waitFor(() => host.textContent?.includes("not_promptable"));

    expect(queryRecoveryAction(host)).toBeUndefined();
    expect(fetchPromptability).toHaveBeenCalledTimes(1);
    expect(recoverGate).not.toHaveBeenCalled();

    dispose();
  });

  test("invokes fixed recovery once and refreshes promptability after recovery", async () => {
    const pendingRecovery = deferred<PermissionRecoveryResponse>();
    fetchPromptability
      .mockResolvedValueOnce(promptabilitySnapshot("promptable"))
      .mockResolvedValueOnce(promptabilitySnapshot("not_promptable"));
    recoverGate.mockReturnValueOnce(pendingRecovery.promise);

    const { host, dispose } = renderRedeemedPanel();
    await waitFor(() => queryRecoveryAction(host) !== undefined);

    const recoveryAction = queryRecoveryAction(host);
    expect(recoveryAction).toBeDefined();
    recoveryAction?.click();

    await waitFor(() => recoverGate.mock.calls.length === 1);
    expect(
      host.querySelector<HTMLElement>(".ui-loading-indicator")?.textContent,
    ).toBe("Enabling system gate permission…");
    pendingRecovery.resolve(recoveryResponse());
    await waitFor(() => fetchPromptability.mock.calls.length === 2);

    expect(recoverGate).toHaveBeenCalledTimes(1);
    expect(recoverGate).toHaveBeenCalledWith();
    expect(fetchPromptability).toHaveBeenCalledTimes(2);
    expect(host.textContent).toContain("not_promptable");

    dispose();
  });
});

function renderUnavailablePanel() {
  const host = document.createElement("div");
  document.body.append(host);
  const disposeSolid = render(
    () => <PermissionPromptabilityPanel commands={undefined} />,
    host,
  );
  const dispose = trackDisposer(() => {
    disposeSolid();
    host.remove();
  });
  return {
    host,
    dispose,
  };
}

function renderRedeemedPanel() {
  const host = document.createElement("div");
  document.body.append(host);
  const disposeSolid = render(
    () => <PermissionPromptabilityPanel commands={commands} />,
    host,
  );
  const dispose = trackDisposer(() => {
    disposeSolid();
    host.remove();
  });
  return {
    host,
    dispose,
  };
}

function trackDisposer(disposePanel: () => void): () => void {
  let disposed = false;
  const trackedDispose = () => {
    if (disposed) {
      return;
    }
    disposed = true;
    const index = activeDisposers.indexOf(trackedDispose);
    if (index !== -1) {
      activeDisposers.splice(index, 1);
    }
    disposePanel();
  };
  activeDisposers.push(trackedDispose);
  return trackedDispose;
}

function disposeActivePanels(): void {
  for (const disposePanel of activeDisposers.splice(0)) {
    disposePanel();
  }
}

function queryRecoveryAction(root: ParentNode): HTMLButtonElement | undefined {
  return Array.from(root.querySelectorAll("button")).find(
    (button) => button.textContent?.trim() === "Enable system gate",
  );
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T | PromiseLike<T>) => void;
} {
  let resolve!: (value: T | PromiseLike<T>) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 25; attempt += 1) {
    if (assertion()) {
      return;
    }
    await new Promise((resolve) => {
      setTimeout(resolve, 0);
    });
  }
  throw new Error("Timed out waiting for interaction state.");
}

function promptabilitySnapshot(
  promptability: "promptable" | "not_promptable",
): PermissionPromptabilityResponse {
  return {
    appHome: null,
    sourceSurface: "local_http",
    diagnosticSource: "local_http_capability_invocation_preflight",
    callerPluginId: "ai.branespace.system.permission_gate_probe_caller",
    capabilityName: "system.permission_gate_probe.observe",
    requestedProviderId: null,
    selectedProviderId: "system.permission_gate_probe_provider",
    selectedProviderPluginId: "ai.branespace.system.permission_gate_probe_provider",
    selectedCapabilityName: "system.permission_gate_probe.observe",
    selectedRiskClass: "high",
    preflightState: "admission_denied",
    preflightReason: "permission_required",
    admissionState: "denied",
    admissionReason: "permission_required",
    permissionAllowed: false,
    permissionReason: "missing_permission_grant",
    callerActive: true,
    callerDeclaresCapability: true,
    handlerReady: true,
    effectiveGrantState: promptability === "promptable" ? "absent" : "active",
    promptability,
    promptabilityReason:
      promptability === "promptable" ? "permission_can_be_recovered" : "already_granted",
    missingSubjectFacts: [],
    databaseError: null,
    grantReadError: null,
    runtimeLifecycleError: null,
    runtimeActivationError: null,
    runtimeFailedImportCount: 0,
    runtimeFailedEntrypointCount: 0,
    runtimeFailedProviderValidationCount: 0,
    sourceErrorCount: 0,
    sourceConflictCount: 0,
  };
}

function recoveryResponse(): PermissionRecoveryResponse {
  return {
    recoveryState: "granted",
    recoveryReason: "permission_recovered",
    callerPluginId: "ai.branespace.system.permission_gate_probe_caller",
    capabilityName: "system.permission_gate_probe.observe",
    selectedProviderId: "system.permission_gate_probe_provider",
    selectedRiskClass: "high",
    promptability: "promptable",
    promptabilityReason: "permission_can_be_recovered",
    effectiveGrantStateBefore: "absent",
    grantStatus: "active",
    grantedBy: "local.http",
    grantedAt: "2026-06-29T00:00:00Z",
    alreadyGranted: false,
    reactivated: false,
  };
}
