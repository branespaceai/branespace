/** Presentation of an existing permission review, never authority for a Run. */
export interface ProfileAccessReview {
  readonly presetId: string;
  readonly presetRevision: string;
  readonly state: "not_reviewed" | "checking" | "allowed" | "needs_permission" | "unavailable";
  readonly scope: "text" | "text_and_files" | "profile";
}
