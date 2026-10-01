export interface FeedbackReference {
  readonly authorityId: string;
  readonly braneId: string;
  readonly versionId: string;
}

export interface FeedbackSubject {
  readonly context: FeedbackReference;
  readonly target: FeedbackReference;
  readonly kind: string;
}

export interface FeedbackAssessment {
  readonly revision: number;
  readonly direction: -1 | 0 | 1;
  readonly strength: 0 | 1 | 2 | 3;
  /** The target version actually observed by the stored assessment. */
  readonly observedTargetVersionId?: string;
}

export interface FeedbackOperations {
  inspectFeedback(subject: FeedbackSubject, signal?: AbortSignal): Promise<FeedbackAssessment | null>;
  setFeedback(command: FeedbackSubject & FeedbackAssessment & {
    readonly commandId: string;
  }, signal?: AbortSignal): Promise<FeedbackAssessment>;
}
