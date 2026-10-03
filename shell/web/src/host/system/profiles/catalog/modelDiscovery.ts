import type { AgenticHostOperations, ModelOption } from "../../../../contracts/agents/agentic";
import { discoverInferenceModels, modelOptionChoice } from "../../../models/discovery";

export function profileModelChoice(option: ModelOption) {
  return modelOptionChoice(option);
}

/** Account membership is a suggestion; the provider still validates the exact target. */
export async function discoverProfileModels(
  host: AgenticHostOperations,
  providerId: string,
  signal: AbortSignal,
): Promise<{ options: readonly ModelOption[]; warning?: string }> {
  const view = host.bindAgenticView({
    moduleId: "ai.branespace.shell.system",
    viewId: "composition-preset-editor",
  });
  return discoverInferenceModels(view, providerId, signal);
}
