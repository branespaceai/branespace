import { expect, test } from "vitest";
import { MODEL_PROVIDER, modelOptions } from "../agents/agenticClient.test.fixture";
import { parseModelOptions } from "../agents/agentRunProjections";

test("validates optional display advice on available local inference options", () => {
  const catalog = { ...modelOptions(), provider_class: "local_runtime", data_egress_class: "local_process" };
  const context_facts = {
    revision: "v1", model_revision: "revision", context_window_tokens: 32000,
    runtime_context_tokens: null, input_token_limit: null, output_token_limit: null, requires_runtime_allocation: true,
  };
  const row = { ...catalog.options[0]!, context_facts };
  const advice = { parameter_count: 4_000_000_000, memory_fit: "estimated" };
  const parse = (model_advice: unknown, extra = {}) => parseModelOptions({
    ...catalog, options: [{ ...row, model_advice, ...extra }],
  }, MODEL_PROVIDER);
  for (const [memoryFit, parameterCount] of [
    ["estimated", 4_000_000_000], ["tight", 1], ["unknown", null],
    ["loaded", Number.MAX_SAFE_INTEGER], ["accelerated", null],
  ] as const) {
    expect(parse({ parameter_count: parameterCount, memory_fit: memoryFit }).options[0]?.modelAdvice)
      .toStrictEqual({ parameterCount, memoryFit });
  }
  for (const supportsThinking of [true, false]) {
    expect(parse({ ...advice, supports_thinking: supportsThinking }).options[0]?.modelAdvice?.supportsThinking)
      .toBe(supportsThinking);
  }
  for (const malformed of [
    { ...advice, supports_thinking: null }, { ...advice, supports_thinking: 1 },
    null, undefined, [], {}, { memory_fit: "tight" }, { parameter_count: 3 },
    { ...advice, memory_fit: "other" }, { ...advice, extra: true },
    ...[true, "1", 0, -1, 0.1, Number.MAX_SAFE_INTEGER + 1].map(parameter_count => ({ ...advice, parameter_count })),
  ]) expect(() => parse(malformed)).toThrow(TypeError);
  expect(() => parse(advice, { availability: "unavailable" })).toThrow(TypeError);
  expect(() => parse(advice, { context_facts: null })).toThrow(TypeError);
  expect(() => parse(advice, { context_facts: { ...context_facts, model_revision: null } })).toThrow(TypeError);
  expect(() => parse(advice, { extra: true })).toThrow(TypeError);
  for (const mismatch of [
    { provider_class: "cloud_api" }, { data_egress_class: "external" }, { capability_name: "model.embed" },
  ]) expect(() => parseModelOptions({
    ...catalog, ...mismatch, options: [{ ...row, model_advice: advice }],
  }, MODEL_PROVIDER)).toThrow(TypeError);
});
