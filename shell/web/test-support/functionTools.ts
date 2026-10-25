import {
  FUNCTION_TOOL_FAMILY,
  TEXT_FUNCTION_TOOLS,
  type FunctionToolCompositionOptions,
  type FunctionToolLeafDependents,
  type FunctionToolOption,
  type FunctionToolOptions,
  type FunctionToolProfile,
  type FunctionToolProfileWrite,
} from "../src/contracts/functionTools/functionTools";

export const UUID = (digit: string) =>
  `${digit.repeat(8)}-${digit.repeat(4)}-4${digit.repeat(3)}-8${digit.repeat(3)}-${digit.repeat(12)}`;
export const PRESET_ID = `preset_${"1".repeat(32)}`;
export const REVISION = `rev_${"2".repeat(32)}`;
export const DIGEST = `sha256:${"a".repeat(64)}`;
export const CONNECTION = `conn_${"b".repeat(32)}`;
export const SOURCE = UUID("8");
export const TOOL_OPTIONS: readonly FunctionToolOption[] = [
  {
    bindingId: UUID("3"),
    selectionKey: `sha256:${"3".repeat(64)}`,
    reviewDigest: `sha256:${"5".repeat(64)}`,
    sourceClass: "typed_capability",
    sourceId: "fixture.notes.read",
    providerId: "fixture.notes.default",
    projectionId: "fixture.notes.read.selected",
    remoteToolId: null,
    catalogOperationId: null,
    connectionId: null,
    publicName: "Read notes",
    publicDescription: "Read the selected notes.",
    riskClass: "low",
    effectClass: "read_only",
    dataEgressClass: "none",
  },
  {
    bindingId: UUID("4"),
    selectionKey: `sha256:${"4".repeat(64)}`,
    reviewDigest: `sha256:${"6".repeat(64)}`,
    sourceClass: "remote_mcp",
    sourceId: SOURCE,
    providerId: "fixture.mcp.default",
    projectionId: null,
    remoteToolId: "lookup",
    catalogOperationId: UUID("9"),
    connectionId: CONNECTION,
    publicName: "Remote lookup",
    publicDescription: "<script>untrusted description</script>",
    riskClass: "critical",
    effectClass: "unclassified_external",
    dataEgressClass: "external_provider",
  },
];
export const OPTIONS: FunctionToolOptions = {
  snapshotId: UUID("5"),
  modelProviderId: "fixture.model.default",
  modelId: "fixture.tools",
  modelContractId: "model.infer.tools.v1",
  presetId: null,
  presetRevision: null,
  options: TOOL_OPTIONS,
  expiresInSeconds: 60,
};
export const CHOICES: FunctionToolCompositionOptions = {
  executionProfile: TEXT_FUNCTION_TOOLS,
  hostGenerationId: UUID("6"),
  agentOptions: [
    { providerId: "fixture.agent.default", providerPluginId: "fixture.agent" },
  ],
  modelOptions: [
    {
      providerId: OPTIONS.modelProviderId,
      providerPluginId: "fixture.model",
      modelId: OPTIONS.modelId,
      providerClass: "local",
      dataEgressClass: "none",
    },
  ],
  computerOptions: [
    {
      resourceReference: UUID("7"),
      computerSelectionId: DIGEST,
      displayLabel: "Fixture computer",
      targetKind: "local_host",
      trustClass: "trusted_host",
      containment: "none",
    },
  ],
};
export const DRAFT: FunctionToolProfileWrite = {
  displayName: "Research tools",
  executionProfile: TEXT_FUNCTION_TOOLS,
  agentProviderId: "fixture.agent.default",
  agentProviderPluginId: "fixture.agent",
  modelProviderId: OPTIONS.modelProviderId,
  modelProviderPluginId: "fixture.model",
  modelId: OPTIONS.modelId,
  compactionProviderId: null,
  compactionProviderPluginId: null,
  memoryMode: "disabled",
  memoryPluginId: null,
  memoryRecallProviderId: null,
  memoryObserveProviderId: null,
  memoryScopeId: null,
  computerResourceReference: UUID("7"),
  imageGenerationProviderId: null,
  imageGenerationProviderPluginId: null,
  imageGenerationModelId: null,
  webSearchProviderId: null,
  webSearchProviderPluginId: null,
  webSearchModelId: null,
  snapshotId: OPTIONS.snapshotId,
  bindingIds: TOOL_OPTIONS.map((item) => item.bindingId),
};
export function fixtureProfile(
  overrides: Partial<FunctionToolProfile> = {},
): FunctionToolProfile {
  const {
    computerResourceReference: _computer,
    bindingIds: _bindings,
    snapshotId: _snapshot,
    ...base
  } = DRAFT;
  return {
    ...base,
    family: FUNCTION_TOOL_FAMILY,
    presetId: PRESET_ID,
    revision: REVISION,
    computerSelectionId: DIGEST,
    availability: "unavailable",
    availabilityReason: "function_tool_runtime_unavailable",
    status: "active",
    createdAt: "2026-09-07T00:00:00Z",
    updatedAt: "2026-09-07T00:00:00Z",
    deletedAt: null,
    functionToolBindings: TOOL_OPTIONS.map((item, index) => ({
      ...item,
      catalogOperationId: null,
      connectionId: null,
      ordinal: index + 1,
    })),
    functionToolBindingSetDigest: DIGEST,
    ...overrides,
  };
}

export const DEPENDENCIES: FunctionToolLeafDependents = {
  presetId: PRESET_ID,
  presetRevision: REVISION,
  presetStatus: "active",
  toolBindingId: TOOL_OPTIONS[1]!.bindingId,
  grant: {
    callerPluginId: DRAFT.agentProviderPluginId,
    capabilityName: "mcp.tool.invoke",
    riskClass: "critical",
    authorityScopeSchemaId: "mcp.tool.invoke.authority_scope.v1",
    authorityScopeDigest: DIGEST,
  },
  profiles: [
    {
      presetId: PRESET_ID,
      presetRevision: REVISION,
      displayName: DRAFT.displayName,
      selections: [
        {
          bindingId: TOOL_OPTIONS[1]!.bindingId,
          publicName: TOOL_OPTIONS[1]!.publicName,
        },
      ],
    },
  ],
  limit: 50,
  examinedProfileCount: 1,
  nextAfterPresetId: null,
  coverage: "active_saved_function_tool_profiles",
  otherPathsMayDepend: true,
};

export function wire(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(wire);
  if (typeof value !== "object" || value === null) return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => [
      key === "snapshotId"
        ? "tool_options_snapshot_id"
        : key === "bindingIds"
          ? "tool_binding_ids"
          : key.replace(/[A-Z]/g, (letter) => `_${letter.toLowerCase()}`),
      wire(item),
    ]),
  );
}
export const wireOptions = (overrides: Partial<FunctionToolOptions> = {}) => ({
  ...(wire({ ...OPTIONS, ...overrides }) as object),
  schema_id: "agent.tool.options_snapshot.v1",
});
