import type { CapabilityPolicySnapshot } from "../src/contracts/agents/runRequestControls";

export function createAgentPolicySchema() {
  return {
    type: "object" as const, title: "Agent execution", description: "Limits published for agent execution.",
    additionalProperties: false as const, required: ["maximum_model_rounds"],
    properties: {
      maximum_model_rounds: { type: "integer" as const, title: "Model rounds permitted",
        description: "The model-round allowance for this execution.", minimum: 1 },
    },
  };
}

export function createAgentPolicySnapshot(revision: number | null = 19, policy = { maximum_model_rounds: 80 }): CapabilityPolicySnapshot {
  return { revision, policy: { ...policy }, policySchema: createAgentPolicySchema() };
}
