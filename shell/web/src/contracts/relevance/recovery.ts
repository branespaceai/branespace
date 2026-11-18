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
  readonly relatedReads?: RelatedReadStatusOutlet;
  updateRelatedContext(message: string, error: boolean, actions: readonly HTMLButtonElement[]): void;
}

/** Optional background coverage, separate from actionable conversation warnings. */
export interface RelatedReadStatusOutlet {
  readonly button: HTMLButtonElement;
  update(lane: "conversations" | "records" | "view" | "indexing" | "indexes", observation: {
    readonly message: string;
    readonly refreshing: boolean;
    readonly retry?: () => void;
    /** Explicit review controls; presenting them never starts maintenance. */
    readonly actions?: readonly HTMLButtonElement[];
  } | undefined): void;
  place(anchor?: HTMLElement): void;
  dismiss(): void;
}
