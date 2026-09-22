/** Explicit request controls resolved from authority policy and response selection. */
export const COMPUTER_DELEGATION_CAPABILITY = "computer.execute";
export const COMPUTER_DELEGATION_AUTHORITY_PROFILE = "computer.execute.policy.run_delegated.v1";
export const AGENT_RUN_CAPABILITY = "agent.run";
export const AGENT_RUN_AUTHORITY_PROFILE = "agent.run.policy.execution.v1";

export interface RunRequestControls {
  readonly computerAllowance: number;
  readonly delegationLifetimeSeconds: number;
  readonly responseOperators: readonly string[] | null;
}

/** Values retain the exact keys declared by the policy owner. */
export type CapabilityPolicyValues = Readonly<Record<string, number>>;
export type ComputerDelegationPolicy = CapabilityPolicyValues;

/** The supported, closed numeric subset of the owner's JSON Schema. */
export type CapabilityPolicySchema = {
  readonly type: "object";
  readonly title: string;
  readonly description: string;
  readonly additionalProperties: false;
  readonly required: readonly string[];
  readonly properties: Readonly<Record<string, {
    readonly type: "integer";
    readonly title: string;
    readonly description: string;
    readonly minimum: number;
    readonly maximum?: number;
  }>>;
};

export interface CapabilityPolicySnapshot {
  readonly revision: number | null;
  readonly policy: CapabilityPolicyValues;
  readonly policySchema: CapabilityPolicySchema;
}
export type ComputerDelegationPolicySnapshot = CapabilityPolicySnapshot;

export interface CapabilityPolicyOperations {
  inspectPolicy(options?: { readonly signal?: AbortSignal }): Promise<CapabilityPolicySnapshot>;
  replacePolicy(options: {
    readonly expectedRevision: number | null;
    readonly policy: CapabilityPolicyValues;
    readonly signal?: AbortSignal;
  }): Promise<CapabilityPolicySnapshot>;
}

export interface ResponseConstructionSelectionSnapshot {
  readonly revision: number | null;
  readonly operatorProviderIds: readonly string[] | null;
}

export interface RunRequestControlsSnapshot {
  /** Latest canonical event revision across the two independent resources. */
  readonly revision: number | null;
  readonly policyRevision: number | null;
  readonly selectionRevision: number | null;
  readonly controls: RunRequestControls;
}

export interface RunRequestControlsSource {
  getSnapshot(): RunRequestControlsSnapshot | undefined;
  refresh(options?: { readonly signal?: AbortSignal }): Promise<RunRequestControlsSnapshot>;
  subscribe(listener: () => void): { dispose(): void };
}

export class RunControlsMutationError extends Error {
  constructor(readonly state: "refused" | "conflict" | "unavailable" | "outcome_unknown") {
    super({
      refused: "The change could not be saved. Check the values and reload current controls.",
      conflict: "These controls changed. Reload current controls before saving.",
      unavailable: "These controls are unavailable. Reload them before saving.",
      outcome_unknown: "The save result is unknown. Reload current controls before making another change.",
    }[state]);
    this.name = "RunControlsMutationError";
  }
}

export interface RunControlsOperations extends CapabilityPolicyOperations {
  inspectAgentPolicy: CapabilityPolicyOperations["inspectPolicy"];
  replaceAgentPolicy: CapabilityPolicyOperations["replacePolicy"];
  inspectSelection(options?: { readonly signal?: AbortSignal }): Promise<ResponseConstructionSelectionSnapshot>;
  replaceSelection(options: {
    readonly expectedRevision: number | null;
    readonly operatorProviderIds: readonly string[] | null;
    readonly signal?: AbortSignal;
  }): Promise<ResponseConstructionSelectionSnapshot>;
}
