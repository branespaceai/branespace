import type { ModelAdvice } from "../../contracts/agents/agentic";
import { requireBoolean, requireExactRecord } from "../agents/agenticProjectionValidation";
import { requireInteger, requireRecord } from "../transport/responseValues";

export const MODEL_ADVICE_ACCEPT = "application/json; profile=model-advice";

/** Separate optional display hints before validating the original closed option. */
export function splitModelAdvice(value: unknown): {
  option: Record<string, unknown>;
  modelAdvice?: ModelAdvice;
} {
  const row = requireRecord(value, "Model option");
  if (!Object.hasOwn(row, "model_advice")) return { option: row };
  const { model_advice, ...option } = row;
  const raw = requireRecord(model_advice, "Model advice");
  const declared = Object.hasOwn(raw, "supports_thinking");
  const advice = requireExactRecord(raw, declared
    ? ["parameter_count", "memory_fit", "supports_thinking"] : ["parameter_count", "memory_fit"]);
  const memoryFit = advice.memory_fit;
  if (memoryFit !== "estimated" && memoryFit !== "tight" && memoryFit !== "unknown" &&
      memoryFit !== "loaded" && memoryFit !== "accelerated") {
    throw new TypeError("Model memory fit is invalid.");
  }
  const parameterCount = advice.parameter_count === null ? null
    : requireInteger(advice.parameter_count, 1, Number.MAX_SAFE_INTEGER, "Model parameter count");
  return { option, modelAdvice: {
    parameterCount, memoryFit,
    ...(declared ? { supportsThinking: requireBoolean(advice.supports_thinking, "Model thinking capability") } : {}),
  } };
}
