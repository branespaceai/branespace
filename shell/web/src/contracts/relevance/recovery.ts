import type { Disposable } from "../../composition/contracts";

/** Disposable Shell presentation; index owners still decide readiness and consent. */
export interface IndexingNoticeSource {
  neededCount(): number;
  subscribe(listener: () => void): Disposable;
  /** Include related-context inspection even when its indexes do not need rebuilding. */
  review(includeRelatedContext?: boolean): void;
}

/** Same-realm conversation outlet. Actions are UI controls, never authority. */
export interface ConversationRecoveryOutlet {
  readonly element: HTMLElement;
  updateRelatedContext(message: string, error: boolean, actions: readonly HTMLButtonElement[]): void;
}
