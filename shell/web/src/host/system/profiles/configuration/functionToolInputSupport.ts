import {
  CONTEXTUAL_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
  type FunctionToolExecutionProfile,
} from "../../../../contracts/functionTools/functionTools";
import type { ProfileOption } from "./ProfileControls";

const labels: Readonly<Record<FunctionToolExecutionProfile, string>> = {
  [UNIFIED_FUNCTION_TOOLS]: "Unified tools, text and files",
  [INSTRUCTION_CONTEXT_FUNCTION_TOOLS]: "Text and files · separate agent instructions",
  [TEXT_FUNCTION_TOOLS]: "Text conversation",
  [OPTIONAL_CONTEXT_FUNCTION_TOOLS]: "Text and files",
  [CONTEXTUAL_FUNCTION_TOOLS]: "Files required",
};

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
