/** Conversation-bound review data only; presenter proofs remain in the trusted host. */
export interface ResponseConstructionReview {
  readonly reviewId: string;
  readonly rendering: string;
  readonly providers: readonly string[];
  readonly fingerprint: string;
  readonly expiresAt: string;
}
export interface ResponseConstructionObservation {
  readonly state: "waiting" | "prepared" | "finished";
  readonly review: ResponseConstructionReview | null;
}
type TurnRequest = { readonly sessionId: string; readonly turnId: string; readonly signal?: AbortSignal };
export interface ResponseConstructionOperations {
  observe(options: TurnRequest): Promise<ResponseConstructionObservation>;
  decide(options: TurnRequest & { readonly reviewId: string; readonly decision: "approve" | "deny" }): Promise<void>;
  clear(): void;
}
