import { ManagedConversationError } from "../../contracts/onboarding/managedConversations";
import type { ManagedAttachmentCommand, ManagedInput, ManagedInputCommand, ManagedInputDetail, ManagedInputRecipient, ManagedQueueControlled, ManagedQueuePage } from "../../contracts/onboarding/managedQueue";
const encoder = new TextEncoder();
export function invalid(): never { throw new ManagedConversationError("invalid_response"); }
export function record(value: unknown, fields: readonly string[]): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value) || Object.keys(value).length !== fields.length || fields.some(key => !Object.hasOwn(value, key))) return invalid();
  return value as Record<string, unknown>;
}
export function pattern(value: unknown, expression: RegExp): string { if (typeof value !== "string" || !expression.test(value)) return invalid(); return value; }
export function uuid(value: unknown): string { return pattern(value, /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/); }
const nullableId = (value: unknown) => value === null ? null : uuid(value);
export function integer(value: unknown, minimum = 1): number { if (typeof value !== "number" || !Number.isSafeInteger(value) || value < minimum) return invalid(); return value; }
export function bool(value: unknown): boolean { if (typeof value !== "boolean") return invalid(); return value; }
export function oneOf<const T extends string>(value: unknown, choices: readonly T[]): T { if (typeof value !== "string" || !choices.includes(value as T)) return invalid(); return value as T; }
export function blocks(value: unknown): readonly string[] {
  if (!Array.isArray(value) || value.length < 1 || value.length > 64 || value.some(text => typeof text !== "string" || !text.trim() || /[\uD800-\uDFFF]/u.test(text)) ||
    value.reduce((sum, text) => sum + encoder.encode(text).length, 0) > 16384) return invalid();
  return Object.freeze([...value]);
}
export function command(value: unknown): ManagedInputCommand {
  const v = record(value, ["preset_id", "preset_revision", "text_blocks", ...materialFields(value)]);
  const base = { preset_id: pattern(v.preset_id, /^preset_[0-9a-f]{32}$/), preset_revision: pattern(v.preset_revision, /^rev_[0-9a-f]{32}$/), text_blocks: blocks(v.text_blocks) };
  return Object.freeze({ ...base, ...material(v) });
}
export function materialFields(value: unknown): readonly string[] {
  const fields = ["attachments", "attachment_egress_confirmed", "attachment_recipient_digest"];
  return value && typeof value === "object" && fields.some(key => Object.hasOwn(value, key)) ? fields : [];
}
export function material(v: Record<string, unknown>): ManagedAttachmentCommand {
  if (!materialFields(v).length) return Object.freeze({});
  if (v.attachment_egress_confirmed !== true || !Array.isArray(v.attachments) || !v.attachments.length || v.attachments.length > 8) return invalid();
  const label = (value: unknown, maximum: number) => {
    if (typeof value !== "string" || !value.trim() || value !== value.trim() || /[\u0000-\u001F\u007F\uD800-\uDFFF]/u.test(value) || encoder.encode(value).length > maximum) return invalid();
    return value;
  };
  const attachments = v.attachments.map((value, index) => {
    const item = record(value, ["position", "artifact_id", "artifact_version_id", "content_object_id", "display_name", "media_type", "size_bytes"]);
    if (integer(item.position) !== index + 1) return invalid();
    return Object.freeze({ position: index + 1, artifact_id: uuid(item.artifact_id), artifact_version_id: uuid(item.artifact_version_id),
      content_object_id: pattern(item.content_object_id, /^[a-f0-9]{64}$/), display_name: label(item.display_name, 255),
      media_type: label(item.media_type, 127), size_bytes: integer(item.size_bytes, 0) });
  });
  if (new Set(attachments.map(item => item.artifact_version_id)).size !== attachments.length || attachments.reduce((sum, item) => sum + item.size_bytes, 0) > 16 * 1024 * 1024) return invalid();
  return Object.freeze({ attachments: Object.freeze(attachments), attachment_egress_confirmed: true,
    attachment_recipient_digest: pattern(v.attachment_recipient_digest, /^sha256:[a-f0-9]{64}$/) });
}
export function recipient(value: unknown, conversation: string, preset: string, revision: string): ManagedInputRecipient {
  const v = record(value, ["conversation_id", "preset_id", "preset_revision", "model_authority_scope", "recipient_digest"]);
  if (uuid(v.conversation_id) !== conversation || v.preset_id !== preset || v.preset_revision !== revision) return invalid();
  const scope = record(v.model_authority_scope, ["schema_version", "provider", "model", "data_egress", "connection"]);
  if (scope.schema_version !== 1) return invalid();
  const provider = record(scope.provider, ["provider_id", "provider_plugin_id", "provider_class"]);
  const model = record(scope.model, ["model_id"]), egress = record(scope.data_egress, ["class"]), connection = record(scope.connection, ["connection_type_id"]);
  const label = (v: unknown) => { if (typeof v !== "string" || !v || v !== v.trim() || /[\u0000-\u001f\u007f\uD800-\uDFFF]/u.test(v) || v.length > 1024) return invalid(); return v; };
  return Object.freeze({ conversation_id: conversation, preset_id: preset, preset_revision: revision,
    recipient_digest: pattern(v.recipient_digest, /^sha256:[a-f0-9]{64}$/), model_authority_scope: Object.freeze({ schema_version: 1,
      provider: Object.freeze({ provider_id: label(provider.provider_id), provider_plugin_id: label(provider.provider_plugin_id),
        provider_class: oneOf(provider.provider_class, ["deterministic_test", "cloud_api", "composite_model", "local_runtime", "user_owned_remote_runtime"]) }),
      model: Object.freeze({ model_id: label(model.model_id) }),
      data_egress: Object.freeze({ class: oneOf(egress.class, ["none", "external_provider", "delegated", "local_process", "local_network", "user_owned_remote"]) }),
      connection: Object.freeze({ connection_type_id: connection.connection_type_id === null ? null : label(connection.connection_type_id) }),
    }) });
}
const INPUT_FIELDS = ["input_id", "conversation_id", "revision", "state", "position", "turn_id", "reason", "node_id", "enrollment_event_id"];
export function metadata(value: unknown, conversationId: string, inputId?: string): ManagedInput {
  const v = record(value, INPUT_FIELDS);
  if (uuid(v.conversation_id) !== conversationId || (inputId !== undefined && uuid(v.input_id) !== inputId)) return invalid();
  if (v.reason !== null && (typeof v.reason !== "string" || !/^[a-z][a-z0-9_]{0,127}$/.test(v.reason))) return invalid();
  return Object.freeze({ input_id: uuid(v.input_id), conversation_id: conversationId, revision: integer(v.revision), position: integer(v.position),
    state: oneOf(v.state, ["pending", "dispatching", "running", "held", "removed", "completed"]), turn_id: nullableId(v.turn_id), reason: v.reason as string | null,
    node_id: uuid(v.node_id), enrollment_event_id: uuid(v.enrollment_event_id) });
}
function control(value: unknown, conversationId: string) {
  const v = record(value, ["conversation_id", "revision", "paused", "reviewed_turn_id"]);
  if (uuid(v.conversation_id) !== conversationId) return invalid();
  return Object.freeze({ conversation_id: conversationId, revision: integer(v.revision, 0), paused: bool(v.paused), reviewed_turn_id: nullableId(v.reviewed_turn_id) });
}
function runtime(value: unknown) {
  const v = record(value, ["armed", "promotion_in_flight", "control_revision"]);
  const result = { armed: bool(v.armed), promotion_in_flight: bool(v.promotion_in_flight), control_revision: v.control_revision === null ? null : integer(v.control_revision) };
  if (result.armed && result.control_revision === null) return invalid();
  return Object.freeze(result);
}
export function page(value: unknown, conversationId: string): ManagedQueuePage {
  const v = record(value, ["control", "active_turn_id", "inputs", "runtime"]);
  if (!Array.isArray(v.inputs) || v.inputs.length > 16) return invalid();
  const inputs = v.inputs.map(value => {
    const item = record(value, [...INPUT_FIELDS, "operation_id", "local_custody"]);
    const base = metadata(Object.fromEntries(INPUT_FIELDS.map(key => [key, item[key]])), conversationId);
    let custody = null;
    if (item.local_custody !== null) {
      const c = record(item.local_custody, ["custody_id", "revision", "custody_state", "engine_entered", "unknown_phases", "turn_id"]);
      if (!Array.isArray(c.unknown_phases) || c.unknown_phases.length > 4) return invalid();
      const phases = c.unknown_phases.map(phase => oneOf(phase, ["submission", "model_start", "evidence", "engine_result"]));
      if (new Set(phases).size !== phases.length) return invalid();
      custody = Object.freeze({ custody_id: uuid(c.custody_id), revision: integer(c.revision), custody_state: oneOf(c.custody_state, ["unresolved", "settled", "disposed"]),
        engine_entered: bool(c.engine_entered), unknown_phases: Object.freeze(phases), turn_id: nullableId(c.turn_id) });
    }
    return Object.freeze({ ...base, operation_id: uuid(item.operation_id), local_custody: custody });
  });
  if (new Set(inputs.map(item => item.input_id)).size !== inputs.length || new Set(inputs.map(item => item.operation_id)).size !== inputs.length) return invalid();
  return Object.freeze({ control: control(v.control, conversationId), active_turn_id: nullableId(v.active_turn_id), inputs: Object.freeze(inputs), runtime: runtime(v.runtime) });
}
export function detail(value: unknown, conversationId: string, inputId: string): ManagedInputDetail {
  const v = record(value, ["input", "command", "command_object_id", "request_digest", "event_id", "event_sequence", "capture"]);
  const item = metadata(v.input, conversationId, inputId);
  pattern(v.command_object_id, /^[a-f0-9]{64}$/); pattern(v.request_digest, /^[a-f0-9]{64}$/); uuid(v.event_id); integer(v.event_sequence);
  const c = record(v.capture, ["input_id", "session_id", "store_id", "history_id", "context_id", "principal_id", "private_space_id", "node_id", "enrollment_event_id", "source_event_id", "source_event_sequence"]);
  for (const key of ["input_id", "session_id", "store_id", "history_id", "principal_id", "private_space_id", "node_id", "enrollment_event_id", "source_event_id"]) uuid(c[key]);
  integer(c.source_event_sequence);
  if (typeof c.context_id !== "string" || c.context_id.length < 1 || c.context_id.length > 128 || c.input_id !== inputId || c.session_id !== conversationId || c.node_id !== item.node_id || c.enrollment_event_id !== item.enrollment_event_id) return invalid();
  return Object.freeze({ input: item, command: command(v.command) });
}
export function controlled(value: unknown, conversationId: string, paused: boolean): ManagedQueueControlled {
  const v = record(value, ["control", "node", "runtime"]), state = control(v.control, conversationId);
  let node = null;
  if (v.node !== null) { const n = record(v.node, ["node_id", "node_revision", "enrollment_event_id"]); node = Object.freeze({ node_id: uuid(n.node_id), node_revision: integer(n.node_revision), enrollment_event_id: uuid(n.enrollment_event_id) }); }
  if (state.paused !== paused || (node === null) !== paused) return invalid();
  return Object.freeze({ control: state, node, runtime: runtime(v.runtime) });
}
