import { expect, test } from "vitest";
import { agentModelCaution, suggestAgentModel } from "./providerLabels";

test("breaks size ties from declared capabilities independent of names or list order", () => {
  const advice = { parameterCount: 4e9, memoryFit: "estimated" } as const;
  const first = { modelId: "a", modelAdvice: { ...advice, supportsThinking: true } };
  const last = { modelId: "z", modelAdvice: { ...advice, supportsThinking: false } };
  expect(suggestAgentModel([first, last])).toBe(last.modelId);
  expect(suggestAgentModel([last, first])).toBe(last.modelId);
  expect(suggestAgentModel([first])).toBe(first.modelId);
  expect(agentModelCaution(advice)).toBe("");
  expect(agentModelCaution({ ...advice, memoryFit: "tight" })).toContain("Memory may be tight");
});
