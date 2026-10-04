export interface PendingInput {
  readonly inputId: string;
  readonly revision: number;
  readonly mode: "queue" | "steer";
  readonly state: "pending" | "dispatching" | "running" | "applied" | "held";
  readonly text: string;
  readonly turnId: string | null;
  readonly reason: string | null;
}
export interface PendingInputSnapshot {
  readonly revision: number;
  readonly paused: boolean;
  readonly steeringTurnId: string | null;
  readonly items: readonly PendingInput[];
}
export interface PendingInputCommand {
  readonly input_id: string;
  readonly mode: "queue" | "steer";
  readonly family: "ordinary" | "function_tools" | "routing" | "steer";
  readonly submission: Readonly<Record<string, unknown>>;
  readonly target_turn_id?: string;
}
export interface PendingInputOperations {
  read(options: { sessionId: string; signal?: AbortSignal }): Promise<PendingInputSnapshot>;
  enqueue(options: { sessionId: string; command: PendingInputCommand; signal?: AbortSignal }): Promise<PendingInputSnapshot>;
  edit(options: { sessionId: string; inputId: string; revision: number; action: "edit" | "remove" | "earlier" | "later"; text?: string; signal?: AbortSignal }): Promise<PendingInputSnapshot>;
  control(options: { sessionId: string; revision: number; paused: boolean; signal?: AbortSignal }): Promise<PendingInputSnapshot>;
}
