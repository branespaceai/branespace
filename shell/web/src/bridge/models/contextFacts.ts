import type { ModelContextFacts } from "../../contracts/agents/agentic";
import { requireExactRecord, requireString } from "../agents/agenticProjectionValidation";

export function parseContextFacts(value: unknown): ModelContextFacts | null {
  if (value === null) return null;
  const record = requireExactRecord(value, [
    "revision", "model_revision", "context_window_tokens", "runtime_context_tokens",
    "input_token_limit", "output_token_limit", "requires_runtime_allocation",
  ]);
  const limit = (name: string): number | null => {
    const value = record[name];
    if (value === null) return null;
    if (typeof value !== "number" || !Number.isSafeInteger(value) || value <= 0) {
      throw new TypeError("Model context limit is invalid.");
    }
    return value;
  };
  if (typeof record.requires_runtime_allocation !== "boolean") {
    throw new TypeError("Model runtime allocation requirement is invalid.");
  }
  return {
    revision: requireString(record.revision, 1, 255, "Model facts revision"),
    modelRevision: record.model_revision === null ? null : requireString(record.model_revision, 1, 255, "Model revision"),
    contextWindowTokens: limit("context_window_tokens"),
    runtimeContextTokens: limit("runtime_context_tokens"),
    inputTokenLimit: limit("input_token_limit"),
    outputTokenLimit: limit("output_token_limit"),
    requiresRuntimeAllocation: record.requires_runtime_allocation,
  };
}
