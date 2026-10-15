/** Presentation of an existing permission review, never authority for a Run. */
export interface ProfileAccessReview {
  readonly presetId: string;
  readonly presetRevision: string;
  readonly state: "not_reviewed" | "checking" | "allowed" | "needs_permission" | "unavailable";
  readonly scope: "text" | "text_and_files" | "agent_text" | "agent_text_and_files" | "profile";
}

export function profileAccessScopeLabel(scope: ProfileAccessReview["scope"]): string {
  if (scope === "profile") return "Profile model, context and tools";
  const input = scope === "text_and_files" || scope === "agent_text_and_files" ? "Text and selected files" : "Text";
  return `${input} · ${scope === "agent_text" || scope === "agent_text_and_files" ? "Model, context and native tools" : "Model and conversation access"}`;
}
