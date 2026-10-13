/** Human queue intent. No execution permission or credential crosses this facade. */
export interface ManagedInput {
  readonly input_id: string; readonly conversation_id: string; readonly revision: number;
  readonly state: "pending" | "dispatching" | "running" | "held" | "removed" | "completed";
  readonly position: number; readonly turn_id: string | null; readonly reason: string | null;
  readonly node_id: string; readonly enrollment_event_id: string;
}
export interface ManagedAttachmentCommand {
  readonly attachments?: readonly ManagedInputAttachment[];
  readonly attachment_egress_confirmed?: true;
  readonly attachment_recipient_digest?: string;
}
export interface ManagedInputCommand extends ManagedAttachmentCommand {
  readonly preset_id: string; readonly preset_revision: string; readonly text_blocks: readonly string[];
}
export interface ManagedInputRecipient {
  readonly conversation_id: string; readonly preset_id: string; readonly preset_revision: string;
  readonly recipient_digest: string;
  readonly model_authority_scope: {
    readonly schema_version: 1;
    readonly provider: { readonly provider_id: string; readonly provider_plugin_id: string; readonly provider_class: string };
    readonly model: { readonly model_id: string };
    readonly data_egress: { readonly class: "none" | "external_provider" | "delegated" | "local_process" | "local_network" | "user_owned_remote" };
    readonly connection: { readonly connection_type_id: string | null };
  };
}
export interface ManagedInputAttachment {
  readonly position: number; readonly artifact_id: string; readonly artifact_version_id: string;
  readonly content_object_id: string; readonly display_name: string; readonly media_type: string;
  readonly size_bytes: number;
}
export interface ManagedQueueControl {
  readonly conversation_id: string; readonly revision: number; readonly paused: boolean; readonly reviewed_turn_id: string | null;
}
export interface ManagedQueueRuntime {
  readonly armed: boolean; readonly promotion_in_flight: boolean; readonly control_revision: number | null;
}
export interface ManagedQueueItem extends ManagedInput {
  readonly operation_id: string;
  readonly local_custody: null | {
    readonly custody_id: string; readonly revision: number; readonly custody_state: "unresolved" | "settled" | "disposed";
    readonly engine_entered: boolean; readonly unknown_phases: readonly ("submission" | "model_start" | "evidence" | "engine_result")[];
    readonly turn_id: string | null;
  };
}
export interface ManagedQueuePage {
  readonly control: ManagedQueueControl; readonly active_turn_id: string | null;
  readonly inputs: readonly ManagedQueueItem[]; readonly runtime: ManagedQueueRuntime;
}
/** Only the validated display fields are retained by the Shell. */
export interface ManagedInputDetail { readonly input: ManagedInput; readonly command: ManagedInputCommand }
export interface ManagedQueueControlled {
  readonly control: ManagedQueueControl; readonly runtime: ManagedQueueRuntime;
  readonly node: null | { readonly node_id: string; readonly node_revision: number; readonly enrollment_event_id: string };
}
export interface ManagedQueueOperations {
  recipient(contextId: string, conversationId: string, request: { readonly preset_id: string; readonly preset_revision: string }, options?: { signal?: AbortSignal }): Promise<ManagedInputRecipient>;
  query(contextId: string, conversationId: string, options?: { signal?: AbortSignal }): Promise<ManagedQueuePage>;
  inspect(contextId: string, conversationId: string, inputId: string, options?: { signal?: AbortSignal }): Promise<ManagedInputDetail>;
  enqueue(contextId: string, conversationId: string, request: ManagedInputCommand & { readonly input_id: string }): Promise<{ readonly input: ManagedInput; readonly duplicate: boolean }>;
  edit(contextId: string, conversationId: string, inputId: string, request: { readonly expected_revision: number; readonly text_blocks: readonly string[] }): Promise<{ readonly input: ManagedInput }>;
  reorder(contextId: string, conversationId: string, inputId: string, request: { readonly expected_revision: number; readonly direction: "earlier" | "later" }): Promise<{ readonly input: ManagedInput }>;
  remove(contextId: string, conversationId: string, inputId: string, expectedRevision: number): Promise<{ readonly input: ManagedInput }>;
  control(contextId: string, conversationId: string, request: { readonly expected_revision: number; readonly paused: boolean }): Promise<ManagedQueueControlled>;
}
