/** Mutable fixtures let tests verify ownership of the received schema and values. */
export function createPolicySchema() {
  return {
    type: "object" as const,
    title: "Computer delegation",
    description: "Policy-defined limits for delegated computer access.",
    additionalProperties: false as const,
    required: ["maximum_computer_allowance", "maximum_delegation_lifetime_seconds"],
    properties: {
      maximum_computer_allowance: {
        type: "integer" as const, title: "Computer actions permitted",
        description: "Maximum computer actions authorized by this delegation.", minimum: 1,
      },
      maximum_delegation_lifetime_seconds: {
        type: "integer" as const, title: "Delegation validity (seconds)",
        description: "Maximum duration of delegated computer authority.", minimum: 1,
      },
    },
  };
}

export function createPolicySnapshot(revision: number | null = 7, policy: Record<string, number> = {
  maximum_computer_allowance: 8, maximum_delegation_lifetime_seconds: 900,
}) {
  return { revision, policySchema: createPolicySchema(), policy: { ...policy } };
}
