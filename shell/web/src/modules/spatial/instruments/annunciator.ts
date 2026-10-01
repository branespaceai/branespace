import type { SpatialTurnState } from "../../../contracts/relevance/spatial";

export type SpatialLampState = "off" | "lit" | "caution";
export type SpatialLampId = "index" | "grant" | "source" | "approval" | "provider" | "outcome";

export interface SpatialLamp {
  readonly id: SpatialLampId;
  readonly label: string;
  readonly state: SpatialLampState;
  /** The plain sentence behind the lamp, for a tooltip. */
  readonly reason: string;
}

/** Facts the Shell already holds about this view; nothing here is inferred. */
export interface SpatialAnnunciatorFacts {
  readonly relevancePending: boolean;
  readonly indexingAttention: boolean;
  readonly permissionNeeded: boolean;
  readonly sourceUnavailable: boolean;
  readonly providerGrantMissing: boolean;
  readonly turns: readonly {
    readonly state: SpatialTurnState;
    readonly awaitingApproval: boolean;
    readonly providerFailureCode: string | null;
  }[];
}

/**
 * The annunciator panel: one lamp per subsystem state Core reports, in a
 * fixed order so the eye learns where to look. Work in progress is lit in
 * the hologram colour; only states that need a person are caution, and
 * those are the only amber in the scene. A lamp never invents a cause.
 */
export function annunciatorLamps(facts: SpatialAnnunciatorFacts): readonly SpatialLamp[] {
  const latest = facts.turns.at(-1);
  const lamp = (
    id: SpatialLampId,
    label: string,
    state: SpatialLampState,
    reason: string,
  ): SpatialLamp => ({ id, label, state, reason });
  return [
    facts.indexingAttention
      ? lamp("index", "INDEX", "caution", "Relevance indexing needs attention.")
      : facts.relevancePending
        ? lamp("index", "INDEX", "lit", "Relevance work is still pending for this view.")
        : lamp("index", "INDEX", "off", "Relevance index settled."),
    facts.permissionNeeded || facts.providerGrantMissing
      ? lamp("grant", "GRANT", "caution", "A permission or provider grant is needed.")
      : lamp("grant", "GRANT", "off", "Every grant in use is active."),
    facts.sourceUnavailable
      ? lamp("source", "SRC", "caution", "A related source is unavailable.")
      : lamp("source", "SRC", "off", "Every related source answered."),
    facts.turns.some((turn) => turn.awaitingApproval)
      ? lamp("approval", "APPR", "caution", "A turn is waiting for your approval.")
      : lamp("approval", "APPR", "off", "No approval is waiting."),
    latest?.providerFailureCode !== null && latest?.providerFailureCode !== undefined
      ? lamp("provider", "PROV", "caution", `The provider reported ${latest.providerFailureCode} on the latest turn.`)
      : lamp("provider", "PROV", "off", "The provider answered the latest turn."),
    facts.turns.some((turn) => turn.state === "outcome_unknown")
      ? lamp("outcome", "OUTC", "caution", "A turn's outcome is unknown; nothing was retried.")
      : lamp("outcome", "OUTC", "off", "Every turn's outcome is known."),
  ];
}

/** Master caution: any lamp that needs a person. */
export function masterCaution(lamps: readonly SpatialLamp[]): boolean {
  return lamps.some((lamp) => lamp.state === "caution");
}
