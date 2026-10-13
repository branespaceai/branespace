/** Local trusted Shell operations; remote identity credentials never enter this contract. */
import type { ManagedAttachmentCommand } from "./managedQueue";
export interface ManagedConversation {
  readonly conversation_id: string;
  readonly created_at: string;
  readonly updated_at: string;
  readonly title: string | null;
  readonly archived: boolean;
  readonly revision: number;
}
export interface ManagedConversationMutation {
  readonly conversation: ManagedConversation;
  readonly duplicate: boolean;
}
export interface ManagedConversationDeletion {
  readonly conversation_id: string;
  readonly duplicate: boolean;
  readonly content_cleanup_pending: boolean;
}
export interface ManagedConversationHistoryTurn {
  readonly turn_id: string;
  readonly accepted_event_sequence: number;
  readonly state: "completed" | "failed";
  readonly submitted_message_id: string;
  readonly submitted_text_blocks: readonly string[];
  readonly output_message_id: string | null;
  readonly output_text_blocks: readonly string[];
}
export interface ManagedConversationHistory {
  readonly conversation_id: string;
  readonly turns: readonly ManagedConversationHistoryTurn[];
  readonly truncated: boolean;
  readonly next_before_sequence: number | null;
}
export interface ManagedConversationPreset {
  readonly preset_id: string;
  readonly revision: string;
  readonly display_name: string;
}
export interface ManagedConversationPresetPage {
  readonly presets: readonly ManagedConversationPreset[];
  readonly next_after_preset_id: string | null;
}
export interface ManagedHumanAttempt {
  readonly attempt_id: string;
  readonly context_id: string;
  readonly state: "checking" | "signing_in" | "ready" | "completing" | "completed" | "cancelled" | "failed";
}
export interface ManagedHumanState {
  readonly context_id: string;
  readonly state: "signed_in" | "signed_out";
}
export type ManagedCustodyState = "unresolved" | "settled" | "disposed";
export interface ManagedOperationCustody {
  readonly custody_id: string;
  readonly revision: number;
  readonly context_id: string;
  readonly node_id: string;
  readonly attempt_id: string;
  readonly custody_state: ManagedCustodyState;
  readonly vault_confirmed: boolean;
  readonly engine_entered: boolean;
  readonly model_effect_entered: boolean;
  readonly unknown_phases: readonly ("submission" | "model_start" | "evidence" | "engine_result")[];
  readonly turn_id: string | null;
}
export interface ManagedOperationInspection {
  readonly operation_id: string;
  /** Absence does not prove that the operation never executed and never permits replay. */
  readonly custody: ManagedOperationCustody | null;
}
export type ManagedMetadataAction = "create" | "rename" | "archive" | "restore" | "delete";
export interface ManagedMetadataOperation {
  readonly action: ManagedMetadataAction;
  readonly conversation_id: string | null;
}
export interface ManagedMetadataInspection extends ManagedMetadataOperation {
  readonly operation_id: string;
  /** A missing receipt is unresolved, never evidence of no effect or permission to retry. */
  readonly state: "confirmed" | "unresolved";
}
export interface ManagedConversationSend extends ManagedAttachmentCommand {
  readonly operation_id: string;
  readonly preset_id: string;
  readonly preset_revision: string;
  readonly text_blocks: readonly string[];
}
export interface ManagedConversationSent {
  readonly turn: {
    readonly turn_id: string;
    readonly state: "completed" | "failed" | "outcome_unknown";
    readonly revision: number;
  };
  readonly custody_id: string;
  readonly custody_state: ManagedCustodyState;
}
export type ManagedConversationErrorCode = "authentication_required" | "authentication_required_before_send" | "outcome_unknown" | "inspection_required" |
  "busy" | "conflict" | "unavailable" | "invalid_response" | "invalid_request";
export class ManagedConversationError extends Error {
  constructor(readonly code: ManagedConversationErrorCode) {
    super("Managed workspace operation is unavailable.");
    this.name = "ManagedConversationError";
  }
}
export interface ManagedConversationReadOptions { readonly signal?: AbortSignal }
export interface ManagedArtifactMaterial {
  readonly artifact_id: string;
  readonly version_id: string;
  readonly content_object_id: string;
  readonly content_size_bytes: number;
}
export interface ManagedArtifactImport {
  readonly artifact: ManagedArtifactMaterial;
  readonly duplicate: boolean;
}
export interface ManagedArtifactInspection {
  readonly operation_id: string;
  readonly state: "confirmed" | "unresolved";
  readonly artifact: ManagedArtifactMaterial | null;
}
export interface ManagedConversationOperations {
  importArtifact(contextId: string, operationId: string, file: File): Promise<ManagedArtifactImport>;
  inspectArtifactImport(contextId: string, operationId: string): Promise<ManagedArtifactInspection>;
  artifactContent(contextId: string, artifactId: string, versionId: string): Promise<Blob>;
  sessionStart(contextId: string, request: { attempt_id: string; expected_revision: number }): Promise<ManagedHumanAttempt>;
  sessionState(contextId: string, options?: ManagedConversationReadOptions): Promise<ManagedHumanState>;
  sessionEnd(contextId: string): Promise<ManagedHumanState>;
  sessionInspect(contextId: string, attemptId: string, options?: ManagedConversationReadOptions): Promise<ManagedHumanAttempt>;
  sessionComplete(contextId: string, attemptId: string): Promise<ManagedHumanAttempt>;
  sessionCancel(contextId: string, attemptId: string): Promise<ManagedHumanAttempt>;
  list(contextId: string, options?: ManagedConversationReadOptions & { limit?: number; include_archived?: boolean }): Promise<readonly ManagedConversation[]>;
  create(contextId: string, operationId: string): Promise<ManagedConversationMutation>;
  get(contextId: string, conversationId: string, options?: ManagedConversationReadOptions): Promise<ManagedConversation>;
  history(contextId: string, conversationId: string, options?: ManagedConversationReadOptions & { before_sequence?: number | null }): Promise<ManagedConversationHistory>;
  presets(contextId: string, options?: ManagedConversationReadOptions & { limit?: number; after_preset_id?: string | null }): Promise<ManagedConversationPresetPage>;
  rename(contextId: string, conversationId: string, request: { title: string; operation_id: string }): Promise<ManagedConversationMutation>;
  archive(contextId: string, conversationId: string, operationId: string): Promise<ManagedConversationMutation>;
  restore(contextId: string, conversationId: string, operationId: string): Promise<ManagedConversationMutation>;
  delete(contextId: string, conversationId: string, operationId: string): Promise<ManagedConversationDeletion>;
  send(contextId: string, conversationId: string, request: ManagedConversationSend): Promise<ManagedConversationSent>;
  inspectOperation(contextId: string, operationId: string, options?: ManagedConversationReadOptions): Promise<ManagedOperationInspection>;
  inspectMetadataOperation(contextId: string, operationId: string, request: ManagedMetadataOperation, options?: ManagedConversationReadOptions): Promise<ManagedMetadataInspection>;
}
