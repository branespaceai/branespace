export interface AgenticRunDefaults {
  readonly computerAllowance: number;
  readonly delegationLifetimeSeconds: number;
  readonly responseOperators: readonly string[] | null;
}

export interface AgenticRunDefaultsSnapshot {
  readonly revision: number | null;
  readonly defaults: AgenticRunDefaults;
}

export interface AgenticRunDefaultsSource {
  getSnapshot(): AgenticRunDefaultsSnapshot | undefined;
  refresh(options?: { readonly signal?: AbortSignal }): Promise<AgenticRunDefaultsSnapshot>;
  subscribe(listener: () => void): { dispose(): void };
}

export class AgenticRunDefaultsMutationError extends Error {
  constructor(readonly state: "refused" | "conflict" | "unavailable" | "outcome_unknown") {
    super({
      refused: "Run defaults could not be saved. Check the values and reload current settings.",
      conflict: "Run defaults changed. Reload current settings before saving.",
      unavailable: "Run defaults are unavailable. Reload current settings before saving.",
      outcome_unknown: "The save result is unknown. Reload current settings before making another change.",
    }[state]);
    this.name = "AgenticRunDefaultsMutationError";
  }
}

export interface AgenticRunDefaultsOperations {
  inspectAgenticRunDefaults(options?: { readonly signal?: AbortSignal }): Promise<AgenticRunDefaultsSnapshot>;
  replaceAgenticRunDefaults(options: {
    readonly expectedRevision: number | null;
    readonly defaults: AgenticRunDefaults;
    readonly signal?: AbortSignal;
  }): Promise<AgenticRunDefaultsSnapshot>;
}
