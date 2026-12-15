import {
  CONTEXTUAL_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
  type FunctionToolCompositionOptions,
  type FunctionToolExecutionProfile,
} from "../../../../contracts/functionTools/functionTools";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";
import type { FunctionModelTarget } from "../../../../contracts/onboarding/onboarding";
import type { ProfileOption } from "./ProfileControls";

export const modelContracts: Record<FunctionToolExecutionProfile, FunctionModelTarget["contractId"]> = {
  [TEXT_FUNCTION_TOOLS]: "model.infer.tools.v1",
  [CONTEXTUAL_FUNCTION_TOOLS]: "model.infer.contextual_tools.v1",
  [OPTIONAL_CONTEXT_FUNCTION_TOOLS]: "model.infer.contextual_tools.v2",
  [INSTRUCTION_CONTEXT_FUNCTION_TOOLS]: "model.infer.contextual_tools.v3",
  [UNIFIED_FUNCTION_TOOLS]: "model.infer.contextual_tools.v4",
};

const labels: Readonly<Record<FunctionToolExecutionProfile, string>> = {
  [UNIFIED_FUNCTION_TOOLS]: "Unified tools, text and files",
  [INSTRUCTION_CONTEXT_FUNCTION_TOOLS]: "Text and files · separate agent instructions",
  [TEXT_FUNCTION_TOOLS]: "Text only",
  [OPTIONAL_CONTEXT_FUNCTION_TOOLS]: "Text and files",
  [CONTEXTUAL_FUNCTION_TOOLS]: "Files required",
};

/** Core publishes compatible engines and models separately for each input mode. */
export const defaultToolInputModes: readonly FunctionToolExecutionProfile[] = [
  OPTIONAL_CONTEXT_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS,
];

/** Matching packages permit review. Only Core confirms a specific model. */
export function registeredToolModes(catalog: AgenticProviderCatalog | undefined, generation: string | undefined,
  agentId: string, modelProviderId: string) {
  if (!generation || catalog?.runtimeGenerationId !== generation) return;
  const agent = catalog.agentProviders.find(item => item.providerId === agentId);
  const model = catalog.modelProviders.find(item => item.providerId === modelProviderId);
  const agentIds = agent?.contractIds, modelIds = model?.contractIds;
  if (!agentIds || !modelIds) return;
  if (agent.providerPluginId === model.providerPluginId) return [];
  return (Object.keys(modelContracts) as FunctionToolExecutionProfile[]).filter(mode =>
    agentIds.includes(mode) && modelIds.includes(modelContracts[mode]));
}

export function toolModelsForAgent(choices: FunctionToolCompositionOptions, agentId: string) {
  const agent = choices.agentOptions.find(item => item.providerId === agentId);
  return agent ? choices.modelOptions.filter(item => item.providerPluginId !== agent.providerPluginId) : [];
}

export function functionToolInputLabel(profile: FunctionToolExecutionProfile | ""): string {
  return profile ? labels[profile] : "Not selected";
}

/** Keep exact saved modes selectable; the files-required mode is edit-only. */
export function functionToolInputOptions(savedProfile?: FunctionToolExecutionProfile, registered?: readonly FunctionToolExecutionProfile[]): readonly ProfileOption[] {
  const profiles: FunctionToolExecutionProfile[] = [UNIFIED_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
    TEXT_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS];
  if (savedProfile === CONTEXTUAL_FUNCTION_TOOLS) profiles.push(savedProfile);
  return profiles.filter(mode => !registered || mode === savedProfile || registered.includes(mode)).map(value => ({ value, label: functionToolInputLabel(value) }));
}
