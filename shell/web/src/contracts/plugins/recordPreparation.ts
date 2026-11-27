export interface RecordPreparationReceipt {
  readonly requestId: string;
  readonly monitorToken: string;
}

export type RecordPreparationPhase = "checking" | "preparing" | "activating" | "stopped" | "failed" | "reconnecting" | "completed";
export type RecordPreparationFailure = "storage_unavailable" | "approval_changed" | "schema_unverified";

export interface RecordPreparationStatus {
  readonly requestId: string;
  readonly phase: RecordPreparationPhase;
  readonly completed: number | null;
  readonly total: number | null;
  readonly stopRequested: boolean;
  readonly attemptId: string | null;
  readonly resumeId: string | null;
  readonly reason?: RecordPreparationFailure;
}

export interface RecordPreparationMonitor {
  read(): Promise<RecordPreparationStatus>;
  stop(attemptId: string): Promise<RecordPreparationStatus>;
  resume(resumeId: string): Promise<RecordPreparationStatus>;
}

export function newPreparationToken(): string {
  const raw = crypto.getRandomValues(new Uint8Array(32));
  return btoa(String.fromCharCode(...raw)).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}

export function validPreparationToken(token: unknown): token is string {
  return typeof token === "string" && /^[a-zA-Z0-9_-]{43}$/.test(token);
}

export function preparationReceipt(requestId: unknown, monitorToken: unknown): RecordPreparationReceipt {
  if (typeof requestId !== "string" || !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(requestId)
    || !validPreparationToken(monitorToken)) {
    throw new TypeError("Database preparation receipt is invalid.");
  }
  return { requestId, monitorToken };
}
