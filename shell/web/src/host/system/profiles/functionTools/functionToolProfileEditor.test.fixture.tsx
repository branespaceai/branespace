import { profileButton, profileStep, profileOptions, profileValue, changeProfileControl } from "../configuration/profileTestControls";
export { profileOptions, profileValue } from "../configuration/profileTestControls";
import { createRemoteCatalogLoading } from "../../../../bridge/connections/remoteCatalogLoading";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { expect, vi } from "vitest";

import {
  CHOICES,
  CONNECTION,
  DRAFT,
  OPTIONS,
  SOURCE,
  TOOL_OPTIONS,
  UUID,
  fixtureProfile,
} from "../../../../../test-support/functionTools";
import type { SequentialCompositionPresetV5 } from "../../../../contracts/onboarding/onboarding";
import type { ConnectionOperations } from "../../../../contracts/connections/connections";
import type { RemoteToolOperations } from "../../../../contracts/connections/remoteTools";
import {
  CONTEXTUAL_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  type FunctionToolProfile,
  type FunctionToolProfileOperations,
} from "../../../../contracts/functionTools/functionTools";
import { FunctionToolProfileEditor } from "./FunctionToolProfileEditor";
import type { FunctionToolProfileServices } from "./functionToolProfilesController";
import type { ModelCheckOperations } from "../modelCheck/FunctionModelCheck";

export const COMPACTION_PROVIDER = {
  providerId: "fixture.compaction.default", providerPluginId: "fixture.compaction",
  capabilityName: "context.compact" as const, riskClass: "high",
};
export const COMPACTION_CATALOG = {
  runtimeStarted: true, lifecycleError: null, activationError: null,
  agentProviders: [], modelProviders: [], embeddingProviders: [],
  memoryRecallProviders: [], memoryObserveProviders: [], compactionProviders: [COMPACTION_PROVIDER],
};
export const COMPACTION_SELECTION = {
  compactionProviderId: COMPACTION_PROVIDER.providerId,
  compactionProviderPluginId: COMPACTION_PROVIDER.providerPluginId,
};

export const disposers: (() => void)[] = [];

export function fixture(preset?: FunctionToolProfile, oauth = false, fromConnection = false, modelCheck?: ModelCheckOperations) {
  const profiles = {
    listFunctionToolLeafDependents: vi.fn(),
    listFunctionToolProfiles: vi.fn(),
    inspectFunctionToolProfile: vi.fn(),
    deleteFunctionToolProfile: vi.fn(),
    listFunctionToolCompositionOptions: vi.fn().mockImplementation(async (query) => ({ ...CHOICES, executionProfile: query.executionProfile })),
    listFunctionToolOptions: vi.fn().mockImplementation(async (query) => ({
      ...OPTIONS,
      modelContractId: query.executionProfile === TEXT_FUNCTION_TOOLS ? "model.infer.tools.v1"
        : query.executionProfile === CONTEXTUAL_FUNCTION_TOOLS ? "model.infer.contextual_tools.v1"
        : query.executionProfile === INSTRUCTION_CONTEXT_FUNCTION_TOOLS ? "model.infer.contextual_tools.v3" : "model.infer.contextual_tools.v2",
      presetId: query.presetId ?? null,
      presetRevision: query.presetRevision ?? null,
      options: query.remoteCatalogOperationIds?.length
        ? TOOL_OPTIONS
        : [TOOL_OPTIONS[0]],
    })),
    createFunctionToolProfile: vi
      .fn()
      .mockResolvedValue({ preset: fixtureProfile(), changed: true }),
    replaceFunctionToolProfile: vi
      .fn()
      .mockResolvedValue({ preset: fixtureProfile(), changed: true }),
  } satisfies FunctionToolProfileOperations;
  const remote = {
    listRemoteSources: vi.fn().mockResolvedValue({
      sources: [
        {
          sourceId: SOURCE,
          publicName: "Fixture MCP",
          state: "active",
          originClass: "custom_brane",
          revision: 1,
          connectionId: CONNECTION,
          connectionTypeId: "fixture.mcp.public",
          endpointSettingField: "endpoint",
          authenticationClass: oauth ? "oauth_bearer" : "none",
          ownerPluginId: null,
        },
      ],
      limit: 50,
      returnedCount: 1,
      nextAfterSourceId: null,
    }),
    inspectLatestRemoteCatalog: vi.fn().mockResolvedValue({
      sourceId: SOURCE,
      connectionId: CONNECTION,
      operation: {
        sourceId: SOURCE,
        connectionId: CONNECTION,
        operationId: UUID("9"),
        status: "observed",
        dispatchStatus: "started",
        diagnosticCode: null,
        expiresAtEpochMs: Date.now() + 60_000,
        catalogAvailable: true,
        duplicate: false,
      },
    }),
    inspectRemoteClientSelection: vi.fn().mockResolvedValue({
      sourceId: SOURCE,
      connectionId: CONNECTION,
      selectionId: UUID("a"),
      state: "selected",
      revision: 1,
      clientId: "fixture.gateway",
      providerPluginId: "fixture.provider",
    }),
    listRemoteClientOptions: vi.fn().mockResolvedValue({
      sourceId: SOURCE,
      connectionId: CONNECTION,
      snapshotId: UUID("b"),
      sourcePublicName: "Fixture MCP",
      authenticationClass: "none",
      options: [],
      selectionRevision: 1,
      expiresInSeconds: 60,
    }),
    reviewRemoteCatalogAccess: vi.fn().mockResolvedValue({
      sourceId: SOURCE,
      connectionId: CONNECTION,
      requirementId: UUID("c"),
      clientId: "fixture.gateway",
      endpoint: "https://mcp.example/tools",
      authenticationClass: "none",
      selectionRevision: 1,
      grantRevision: 1,
      grantStatus: "active",
      callerPluginId: "ai.branespace.core.remote_tool_catalog_caller",
      capabilityName: "mcp.catalog.read",
      riskClass: "high",
      authorityScopeDigest: `sha256:${"a".repeat(64)}`,
      providerId: "fixture.catalog",
      providerPluginId: "fixture.provider",
      networkPolicyClass: "remote_mcp_strict",
      dataEgressClass: "external_provider",
      expiresInSeconds: 60,
    }),
    discoverRemoteCatalog: vi.fn(),
    authorizeRemoteCatalog: vi.fn(),
    saveRemoteClientSelection: vi.fn(),
  };
  const connections = {
    inspectOAuthAuthorization: vi.fn().mockResolvedValue({
      connectionId: CONNECTION, authorizationId: UUID("8"), lifecycleState: "ready",
      authorizationRevision: 1, leaseGeneration: 1, operationId: UUID("8"),
      operationStage: "settled", operationDeadlineEpochMs: null, outcome: null,
      disconnectPending: false, generation: 1, credentialRevision: 1,
      expiresAtEpochMs: Date.now() + 60_000, refreshAvailable: false,
    }),
    listConnections: vi.fn().mockResolvedValue({
      connections: [
        {
          connectionId: CONNECTION,
          displayName: "Fixture connection",
          connectionTypeId: "fixture.mcp.public",
          status: "active",
        },
      ],
    }),
  };
  const initial: FunctionToolProfileServices = {
    profiles,
    remoteTools: Object.assign(remote, createRemoteCatalogLoading(remote as unknown as RemoteToolOperations)) as unknown as RemoteToolOperations,
    connections: connections as unknown as ConnectionOperations,
  };
  const [services, setServices] = createSignal<
    FunctionToolProfileServices | undefined
  >(initial);
  const saved = vi.fn(),
    inspect = vi.fn(),
    busy = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <FunctionToolProfileEditor
          preset={preset ? { ...preset, ...COMPACTION_SELECTION } : undefined}
          initialStep={fromConnection ? "tools" : undefined}
          toolConnection={fromConnection ? { sourceId: SOURCE, connectionId: CONNECTION } : undefined}
          reviewPermissionsAfterSave={fromConnection}
          services={services()}
          nativeToolOperations={modelCheck}
          providers={modelCheck ? { ...COMPACTION_CATALOG, modelProviders: CHOICES.modelOptions.map(p =>
            ({ providerId: p.providerId, providerPluginId: p.providerPluginId, capabilityName: "model.infer", riskClass: "high" })) } : COMPACTION_CATALOG}
          onSaved={saved}
          onInspectSaved={inspect}
          onBusyChange={busy}
          onCancel={vi.fn()}
        />
      ),
      host,
    ),
  );
  return {
    host,
    profiles,
    remote,
    connections,
    saved,
    inspect,
    busy,
    setServices,
    services: initial,
  };
}

export function select(host: HTMLElement, label: string) {
  return host.querySelector<HTMLInputElement | HTMLButtonElement>(`[aria-label="${label}"]`)!;
}

export function input(host: HTMLElement, label: string) {
  return host.querySelector(`input[aria-label="${label}"]`) as HTMLInputElement;
}

export const button = profileButton;

export function finishButton(host: HTMLElement) {
  profileStep(host, "Review").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  return button(host, "Finish");
}

export const change = changeProfileControl;

export async function chooseComposition(host: HTMLElement) {
  await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
  change(input(host, "Profile name"), DRAFT.displayName);
  change(select(host, "Function-tool input support"), TEXT_FUNCTION_TOOLS);
  await vi.waitFor(() =>
    expect(profileOptions(select(host, "Agent provider")).length).toBe(1),
  );
  expect(profileValue(select(host, "Agent provider"))).toBe("");
  expect(profileValue(select(host, "Function-tool model"))).toBe("");
  expect(profileValue(select(host, "Function-tool computer"))).toBe("");
  change(select(host, "Agent provider"), DRAFT.agentProviderId);
  change(select(host, "Context compaction"), COMPACTION_PROVIDER.providerId);
  change(
    select(host, "Function-tool model"),
    JSON.stringify([DRAFT.modelProviderId, DRAFT.modelId]),
  );
  change(
    select(host, "Function-tool computer"),
    CHOICES.computerOptions[0]!.computerSelectionId,
  );
  browseConnectedTools(host);
  await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
}

export function browseConnectedTools(host: HTMLElement) {
  const browse = [...host.querySelectorAll<HTMLButtonElement>(".profile-tool-row__header button")].find(item => item.textContent === "Browse tools");
  if (browse) browse.click();
}

export function toolLoadButton(host: HTMLElement) {
  return [...host.querySelectorAll<HTMLButtonElement>("button")].find((item) =>
    ["Browse installed tools", "Refresh tools"].includes(item.textContent?.trim() ?? ""))!;
}

export async function loadConnection(host: HTMLElement) {
  button(host, "Load tools").click();
  await vi.waitFor(() => expect(input(host, "Select tool Remote lookup")).not.toBeNull());
  await vi.waitFor(() => expect(host.querySelector('.function-tool-selection')?.getAttribute("aria-busy")).toBe("false"));
}

export async function loadTools(host: HTMLElement) {
  await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
  browseConnectedTools(host);
  await vi.waitFor(() => expect(toolLoadButton(host).disabled).toBe(false));
  toolLoadButton(host).click();
  await vi.waitFor(() =>
    expect(input(host, "Select tool Read notes")).not.toBeNull(),
  );
  await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
}

export function connectionRows(host: HTMLElement) {
  return [...host.querySelectorAll<HTMLTableRowElement>('table[aria-label="MCP connections"] tbody tr')];
}
export function chooseConnection(host: HTMLElement, sourceId = SOURCE, connectionId = CONNECTION) {
  const row = connectionRows(host).find(row => row.dataset.sourceId === sourceId && row.dataset.connectionId === connectionId);
  const checkbox = row?.querySelector<HTMLInputElement>('input[type="checkbox"]');
  if (!checkbox) throw new Error("Connection row unavailable");
  if (!checkbox.checked) checkbox.click();
}

export function plainAgent(overrides: Partial<SequentialCompositionPresetV5> = {}): SequentialCompositionPresetV5 {
  const { functionToolBindings: _bindings, functionToolBindingSetDigest: _digest, ...preset } = fixtureProfile(COMPACTION_SELECTION);
  return fixtureFields({ ...preset, family: "agent.run.composition_preset.sequential_trusted_host.v5" as const,
    executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4" as const }, overrides);
}

function fixtureFields<T extends object>(preset: T, input: Partial<T>): T {
  return { ...preset, ...Object.fromEntries(Object.entries(input).filter(([key]) => key in preset)) };
}

export function savedToolProfile(input: Partial<FunctionToolProfile> & { readonly bindingIds?: readonly string[] }): FunctionToolProfile {
  const preset = fixtureFields(fixtureProfile(), input);
  return { ...preset, functionToolBindings: (input.bindingIds ?? preset.functionToolBindings.map((item) => item.bindingId))
    .map((bindingId, index) => ({ ...TOOL_OPTIONS.find((item) => item.bindingId === bindingId)!,
      ordinal: index + 1, catalogOperationId: null, connectionId: null })) };
}
