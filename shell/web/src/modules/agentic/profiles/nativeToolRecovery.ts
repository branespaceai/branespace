import type { AgenticViewOperations, AgentSessionTurn } from "../../../contracts/agents/agentic";
import { CONTEXTUAL_FUNCTION_TOOLS, FUNCTION_TOOL_FAMILY, TEXT_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import type { NativeToolOption, NativeToolSelection } from "../../../contracts/onboarding/onboarding";
import { savedNativeSelections } from "../../../host/system/profiles/nativeTools/nativeToolSelections";
import { profileSupportsSequentialRun, type SelectableSequentialProfile } from "./catalog";
import { BASIC_FAMILY } from "./basicAuthority";

export type NativeTool = NativeToolSelection["capabilityName"];
type ReadTools = NonNullable<AgenticViewOperations["readSavedNativeTools"]>;
const names: Record<NativeTool, string> = { "image.generate": "image generation", "web.search": "web search" };

export function toolNames(tools: readonly NativeTool[]): string {
  return tools.map(tool => names[tool]).join(" and ");
}

export function failedNativeTools(turn: AgentSessionTurn, receiptFailures: readonly NativeTool[] = []): readonly NativeTool[] {
  if (turn.state !== "failed" || turn.providerFailureCode != null) return [];
  if (turn.reasonCode === "image_generation_failed") return ["image.generate"];
  if (turn.reasonCode === "web_search_failed") return ["web.search"];
  return turn.reasonCode === "function_tool_run_failed" ? receiptFailures : [];
}

function sameBinding(a: NativeToolSelection, b: NativeToolSelection): boolean {
  return a.capabilityName === b.capabilityName && a.providerId === b.providerId &&
    a.providerPluginId === b.providerPluginId && a.modelId === b.modelId;
}

function acceptsDraft(profile: SelectableSequentialProfile, hasFiles: boolean): boolean {
  if (profile.preset.family !== FUNCTION_TOOL_FAMILY) return profileSupportsSequentialRun(profile);
  if (profile.availability === "unavailable" || profile.preset.status !== "active") return false;
  return hasFiles ? profile.preset.executionProfile !== TEXT_FUNCTION_TOOLS : profile.preset.executionProfile !== CONTEXTUAL_FUNCTION_TOOLS;
}

/** Compares only saved native bindings against current provider metadata and local receipts. */
export async function nativeToolRecovery(
  source: SelectableSequentialProfile, choices: readonly SelectableSequentialProfile[],
  read: ReadTools, signal: AbortSignal, hasFiles: boolean, failed: readonly NativeTool[],
  onProblem?: (message: string) => void,
): Promise<{ message: string; candidate?: SelectableSequentialProfile } | undefined> {
  if (source.preset.family === BASIC_FAMILY) return undefined;
  const bindings = savedNativeSelections(source.preset);
  const required = new Set(bindings.map(binding => binding.capabilityName));
  const problems = new Set(failed);
  const details: string[] = [];
  // A failed attempt alone says nothing about model compatibility. Ask for the
  // exact saved bindings, the same read used by the profile editor.
  let options: readonly NativeToolOption[] | undefined;
  try {
    options = bindings.length ? await read(bindings, signal) : [];
  } catch {
    // The failed tool is still known when its compatibility record is unreadable.
    if (!failed.length || signal.aborted) return;
  }
  for (const binding of bindings) {
    const option = options?.find(item => sameBinding(item, binding));
    const label = names[binding.capabilityName];
    if (options && !option) {
      details.push(`“${source.preset.displayName}” can’t use ${label} with its current ${binding.modelId} setup.`);
    } else if (option && option.compatibility !== "supported") {
      details.push(`Branespace hasn’t verified ${label} with ${binding.modelId} for “${source.preset.displayName}”.`);
    } else if (problems.has(binding.capabilityName)) {
      details.push(`“${source.preset.displayName}” couldn’t complete ${label} with ${binding.modelId} on this attempt.`);
    } else continue;
    problems.add(binding.capabilityName);
  }
  for (const tool of failed) {
    if (required.has(tool)) continue;
    required.add(tool);
    details.push(`“${source.preset.displayName}” couldn’t complete ${names[tool]} on this attempt.`);
  }
  if (!problems.size || signal.aborted) return;

  const message = details.join(" ");
  onProblem?.(message);
  const tools = toolNames([...required]);
  for (const choice of choices) {
    if (signal.aborted) return;
    if (choice.preset.family === BASIC_FAMILY || choice.preset.presetId === source.preset.presetId || !acceptsDraft(choice, hasFiles)) continue;
    const selected = savedNativeSelections(choice.preset);
    if (![...required].every(tool => selected.some(item => item.capabilityName === tool))) continue;
    if (selected.some(item => problems.has(item.capabilityName) && bindings.some(original => sameBinding(item, original)))) continue;
    try {
      const options = await read(selected, signal);
      if (selected.every(binding => options.some(option => option.compatibility === "supported" && sameBinding(option, binding)))) {
        return { message: `${message} Switch to “${choice.preset.displayName}” for ${tools}?`, candidate: choice };
      }
    } catch {
      if (signal.aborted) return;
    }
  }
  return { message: `${message} No other saved profile could be confirmed for ${tools}.` };
}
