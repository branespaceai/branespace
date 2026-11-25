import {
  CONTEXTUAL_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
  type FunctionToolCompositionOptions,
  type FunctionToolExecutionProfile,
} from "../../../../contracts/functionTools/functionTools";
import type { ProfileOption } from "./ProfileControls";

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

export function toolModelsForAgent(choices: FunctionToolCompositionOptions, agentId: string) {
  const agent = choices.agentOptions.find(item => item.providerId === agentId);
  return agent ? choices.modelOptions.filter(item => item.providerPluginId !== agent.providerPluginId) : [];
}

export function functionToolInputLabel(profile: FunctionToolExecutionProfile | ""): string {
  return profile ? labels[profile] : "Not selected";
}

/** Keep exact saved modes selectable; the files-required mode is edit-only. */
export function functionToolInputOptions(savedProfile?: FunctionToolExecutionProfile): readonly ProfileOption[] {
  const profiles: FunctionToolExecutionProfile[] = [UNIFIED_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
    TEXT_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS];
  if (savedProfile === CONTEXTUAL_FUNCTION_TOOLS) profiles.push(savedProfile);
  return profiles.map(value => ({ value, label: functionToolInputLabel(value) }));
}
