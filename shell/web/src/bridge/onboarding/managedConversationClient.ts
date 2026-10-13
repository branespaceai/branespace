import { ManagedConversationError } from "../../contracts/onboarding/managedConversations";
import type {
  ManagedConversation, ManagedConversationHistory, ManagedConversationHistoryTurn,
  ManagedConversationOperations, ManagedConversationPresetPage, ManagedConversationSent,
  ManagedHumanAttempt, ManagedHumanState, ManagedOperationInspection,
  ManagedMetadataInspection, ManagedMetadataOperation,
  ManagedArtifactMaterial, ManagedArtifactInspection,
} from "../../contracts/onboarding/managedConversations";
import { ApiClientError } from "../transport/apiClient";
import { encodeArtifactImport } from "../agents/artifactImportClient";
import { material, materialFields } from "./managedQueueCodec";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const CONTEXTS = "/api/v1/identity/contexts";
const ERROR_DETAILS = {
  401: ["managed_conversation.authentication_required", "managed_conversation.authentication_required_before_send"],
  409: ["managed_conversation.outcome_unknown", "managed_conversation.inspection_required", "managed_conversation.busy", "managed_context.outcome_unknown"],
  422: ["managed_context.invalid_configuration"],
  503: ["managed_conversation.unavailable", "managed_context.unavailable"],
};
const STATES = ["unresolved", "settled", "disposed"] as const;
const PHASES = ["submission", "model_start", "evidence", "engine_result"] as const;
const METADATA_ACTIONS = ["create", "rename", "archive", "restore", "delete"] as const;
const encoder = new TextEncoder();
function invalid(): never { throw new ManagedConversationError("invalid_response"); }
function artifact(value: unknown): ManagedArtifactMaterial {
  const v = record(value, ["artifact_id", "version_id", "content_object_id", "content_size_bytes"]);
  const size = v.content_size_bytes;
  if (typeof size !== "number" || !Number.isSafeInteger(size) || size < 0 || size > 16 * 1024 * 1024) return invalid();
  return Object.freeze({ artifact_id: uuid(v.artifact_id), version_id: uuid(v.version_id),
    content_object_id: pattern(v.content_object_id, /^[a-f0-9]{64}$/), content_size_bytes: size });
}
function artifactInspection(value: unknown, operationId: string): ManagedArtifactInspection {
  const v = record(value, ["operation_id", "state", "artifact"]);
  if (uuid(v.operation_id) !== operationId) return invalid();
  const state = oneOf(v.state, ["confirmed", "unresolved"]);
  const material = v.artifact === null ? null : artifact(v.artifact);
  if ((state === "confirmed") !== (material !== null)) return invalid();
  return Object.freeze({ operation_id: operationId, state, artifact: material });
}
function record(value: unknown, fields: readonly string[]): Record<string, unknown> {
  if (value === null || typeof value !== "object" || Array.isArray(value) ||
    Object.keys(value).length !== fields.length || fields.some(key => !Object.hasOwn(value, key))) return invalid();
  return value as Record<string, unknown>;
}
function pattern(value: unknown, expression: RegExp): string {
  if (typeof value !== "string" || !expression.test(value)) return invalid();
  return value;
}
function uuid(value: unknown): string { return pattern(value, /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/); }
function presetId(value: unknown): string { return pattern(value, /^preset_[0-9a-f]{32}$/); }
function presetRevision(value: unknown): string { return pattern(value, /^rev_[0-9a-f]{32}$/); }
function positive(value: unknown, maximum = Number.MAX_SAFE_INTEGER): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 1 || value > maximum) return invalid();
  return value;
}
function bool(value: unknown): boolean { if (typeof value !== "boolean") return invalid(); return value; }
function oneOf<const T extends string>(value: unknown, options: readonly T[]): T {
  if (typeof value !== "string" || !options.includes(value as T)) return invalid();
  return value as T;
}
function label(value: unknown, bytes: number): string {
  if (typeof value !== "string" || !value || value !== value.trim() ||
    encoder.encode(value).length > bytes || /[\x00-\x1f\x7f\uD800-\uDFFF]/u.test(value)) return invalid();
  return value;
}
function timestamp(value: unknown): string {
  if (typeof value !== "string" || value.length > 64 ||
    !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value) ||
    !Number.isFinite(Date.parse(value))) return invalid();
  return value;
}
function unique(values: readonly (string | number)[]): void {
  if (new Set(values).size !== values.length) invalid();
}
function conversation(value: unknown, expectedId?: string): ManagedConversation {
  const v = record(value, ["conversation_id", "created_at", "updated_at", "title", "archived", "revision"]);
  const id = uuid(v.conversation_id);
  if (expectedId !== undefined && id !== expectedId) return invalid();
  return Object.freeze({ conversation_id: id, created_at: timestamp(v.created_at), updated_at: timestamp(v.updated_at),
    title: v.title === null ? null : label(v.title, 160), archived: bool(v.archived), revision: positive(v.revision) });
}
function mutation(value: unknown, expectedId?: string, archived?: boolean, title?: string) {
  const v = record(value, ["conversation", "duplicate"]);
  const item = conversation(v.conversation, expectedId);
  const duplicate = bool(v.duplicate);
  // A duplicate receipt returns current metadata, which can reflect a later command.
  if (!duplicate && ((archived !== undefined && item.archived !== archived) || (title !== undefined && item.title !== title))) return invalid();
  return Object.freeze({ conversation: item, duplicate });
}
function attempt(value: unknown, contextId: string, attemptId: string): ManagedHumanAttempt {
  const v = record(value, ["attempt_id", "context_id", "state"]);
  if (uuid(v.context_id) !== contextId || uuid(v.attempt_id) !== attemptId) return invalid();
  return Object.freeze({ context_id: contextId, attempt_id: attemptId,
    state: oneOf(v.state, ["checking", "signing_in", "ready", "completing", "completed", "cancelled", "failed"]) });
}
function humanState(value: unknown, contextId: string): ManagedHumanState {
  const v = record(value, ["context_id", "state"]);
  if (uuid(v.context_id) !== contextId) return invalid();
  return Object.freeze({ context_id: contextId, state: oneOf(v.state, ["signed_in", "signed_out"]) });
}
function blocks(value: unknown, minimum: number): readonly string[] {
  if (!Array.isArray(value) || value.length < minimum || value.length > 12_000 ||
    value.some(item => typeof item !== "string" || item.length < 1 || /[\uD800-\uDFFF]/u.test(item) || Array.from(item).length > 12_000)) return invalid();
  return Object.freeze([...value]) as readonly string[];
}
function historyTurn(value: unknown): ManagedConversationHistoryTurn {
  const v = record(value, ["turn_id", "accepted_event_sequence", "state", "submitted_message_id", "submitted_text_blocks", "output_message_id", "output_text_blocks"]);
  const state = oneOf(v.state, ["completed", "failed"]);
  const submitted = blocks(v.submitted_text_blocks, 1), output = blocks(v.output_text_blocks, 0);
  const outputId = v.output_message_id === null ? null : uuid(v.output_message_id);
  if ((state === "completed" && (outputId === null || output.length === 0)) ||
    (state === "failed" && (outputId !== null || output.length !== 0))) return invalid();
  return Object.freeze({ turn_id: uuid(v.turn_id), accepted_event_sequence: positive(v.accepted_event_sequence), state,
    submitted_message_id: uuid(v.submitted_message_id), submitted_text_blocks: submitted,
    output_message_id: outputId, output_text_blocks: output });
}
function history(value: unknown, conversationId: string, before: number | null): ManagedConversationHistory {
  const v = record(value, ["conversation_id", "turns", "truncated", "next_before_sequence"]);
  if (uuid(v.conversation_id) !== conversationId || !Array.isArray(v.turns) || v.turns.length > 10) return invalid();
  const turns = v.turns.map(historyTurn), sequences = turns.map(turn => turn.accepted_event_sequence);
  const truncated = bool(v.truncated), next = v.next_before_sequence === null ? null : positive(v.next_before_sequence);
  unique(sequences); unique(turns.map(turn => turn.turn_id));
  unique(turns.flatMap(turn => turn.output_message_id === null ? [turn.submitted_message_id] : [turn.submitted_message_id, turn.output_message_id]));
  if (sequences.some((sequence, index) => (index > 0 && sequence <= sequences[index - 1]!) || (before !== null && sequence >= before)) ||
    next !== (sequences[0] ?? null) || (truncated && turns.length === 0) ||
    turns.flatMap(turn => [...turn.submitted_text_blocks, ...turn.output_text_blocks]).reduce((sum, text) => sum + Array.from(text).length, 0) > 12_000) return invalid();
  return Object.freeze({ conversation_id: conversationId, turns: Object.freeze(turns), truncated, next_before_sequence: next });
}
function presets(value: unknown, limit: number, after: string | null): ManagedConversationPresetPage {
  const v = record(value, ["presets", "next_after_preset_id"]);
  if (!Array.isArray(v.presets) || v.presets.length > limit) return invalid();
  const items = v.presets.map(item => {
    const p = record(item, ["preset_id", "revision", "display_name"]);
    return Object.freeze({ preset_id: presetId(p.preset_id), revision: presetRevision(p.revision), display_name: label(p.display_name, 128) });
  });
  const next = v.next_after_preset_id === null ? null : presetId(v.next_after_preset_id);
  if (items.some((item, index) => (index > 0 && item.preset_id <= items[index - 1]!.preset_id) ||
    (after !== null && item.preset_id <= after)) || (next !== null &&
      ((after !== null && next <= after) || (items.length > 0 && next < items.at(-1)!.preset_id)))) return invalid();
  return Object.freeze({ presets: Object.freeze(items), next_after_preset_id: next });
}
function sent(value: unknown): ManagedConversationSent {
  const v = record(value, ["turn", "custody_id", "custody_state"]), turn = record(v.turn, ["turn_id", "state", "revision"]);
  return Object.freeze({ turn: Object.freeze({ turn_id: uuid(turn.turn_id), state: oneOf(turn.state, ["completed", "failed", "outcome_unknown"]),
    revision: positive(turn.revision) }), custody_id: uuid(v.custody_id), custody_state: oneOf(v.custody_state, STATES) });
}
function inspection(value: unknown, contextId: string, operationId: string): ManagedOperationInspection {
  const v = record(value, ["operation_id", "custody"]);
  if (uuid(v.operation_id) !== operationId) return invalid();
  if (v.custody === null) return Object.freeze({ operation_id: operationId, custody: null });
  const c = record(v.custody, ["custody_id", "revision", "context_id", "node_id", "attempt_id", "custody_state", "vault_confirmed", "engine_entered", "model_effect_entered", "unknown_phases", "turn_id"]);
  if (uuid(c.context_id) !== contextId || !Array.isArray(c.unknown_phases) || c.unknown_phases.length > 4) return invalid();
  const phases = c.unknown_phases.map(phase => oneOf(phase, PHASES));
  if (phases.some((phase, index) => index > 0 && phase <= phases[index - 1]!)) return invalid();
  return Object.freeze({ operation_id: operationId, custody: Object.freeze({ custody_id: uuid(c.custody_id), revision: positive(c.revision),
    context_id: contextId, node_id: uuid(c.node_id), attempt_id: uuid(c.attempt_id), custody_state: oneOf(c.custody_state, STATES),
    vault_confirmed: bool(c.vault_confirmed), engine_entered: bool(c.engine_entered), model_effect_entered: bool(c.model_effect_entered),
    unknown_phases: Object.freeze(phases), turn_id: c.turn_id === null ? null : uuid(c.turn_id) }) });
}
function input<T>(validate: () => T): T {
  try { return validate(); } catch { throw new ManagedConversationError("invalid_request"); }
}
function metadataInspection(value: unknown, operationId: string, request: ManagedMetadataOperation): ManagedMetadataInspection {
  const v = record(value, ["operation_id", "action", "conversation_id", "state"]);
  if (uuid(v.operation_id) !== operationId || oneOf(v.action, METADATA_ACTIONS) !== request.action) return invalid();
  const state = oneOf(v.state, ["confirmed", "unresolved"]);
  const conversationId = v.conversation_id === null ? null : uuid(v.conversation_id);
  if (request.action === "create" ? (state === "confirmed") !== (conversationId !== null) : conversationId !== request.conversation_id) return invalid();
  return Object.freeze({ operation_id: operationId, action: request.action, conversation_id: conversationId, state });
}
function failure(error: unknown, mutating: boolean, sending: boolean): never {
  if (error instanceof ApiClientError) {
    if (sending && error.kind === "http" && error.status === 401 &&
      error.detailCode === "managed_conversation.authentication_required_before_send") {
      throw new ManagedConversationError("authentication_required_before_send");
    }
    const codes = { "managed_conversation.authentication_required": "authentication_required",
      "managed_conversation.outcome_unknown": "outcome_unknown", "managed_context.outcome_unknown": "outcome_unknown",
      "managed_conversation.inspection_required": "inspection_required", "managed_conversation.busy": "busy",
      "managed_conversation.unavailable": "unavailable", "managed_context.unavailable": "unavailable",
      "managed_context.invalid_configuration": "invalid_request" } as const;
    if (error.detailCode && Object.hasOwn(codes, error.detailCode)) {
      throw new ManagedConversationError(codes[error.detailCode as keyof typeof codes]);
    }
    if (error.kind === "invalid_request" || (error.kind === "http" && error.status === 422)) throw new ManagedConversationError("invalid_request");
    if (error.kind === "http" && error.status === 401) throw new ManagedConversationError("authentication_required");
  }
  if (mutating) throw new ManagedConversationError("outcome_unknown");
  if (error instanceof ManagedConversationError) throw error;
  throw new ManagedConversationError("unavailable");
}

export function createManagedConversationOperations(client: TrustedRouteClient): ManagedConversationOperations {
  async function post<T>(path: string, body: unknown, parse: (value: unknown) => T,
    options: { mutation?: boolean; sending?: boolean; signal?: AbortSignal; acceptedStatuses?: number[]; timeout?: number } = {}): Promise<T> {
    const deadline = AbortSignal.timeout(options.timeout ?? 30_000);
    try {
      return parse(await client.post(path, { body, maxResponseBytes: 131_072, errorDetails: ERROR_DETAILS,
        signal: options.signal ? AbortSignal.any([options.signal, deadline]) : deadline,
        ...(options.acceptedStatuses ? { acceptedStatuses: options.acceptedStatuses } : {}) }));
    } catch (error) { return failure(error, options.mutation === true, options.sending === true); }
  }
  function base(contextId: string) { return `/api/v1/managed/contexts/${input(() => uuid(contextId))}/conversations`; }
  function item(contextId: string, conversationId: string) { return `${base(contextId)}/${input(() => uuid(conversationId))}`; }
  async function sessionAttempt(contextId: string, attemptId: string, action: "inspect" | "complete" | "cancel", signal?: AbortSignal) {
    input(() => { uuid(contextId); uuid(attemptId); });
    return post(`${CONTEXTS}/session/attempts/${attemptId}/${action}`, {}, value => attempt(value, contextId, attemptId), { mutation: action !== "inspect", signal });
  }
  async function archive(contextId: string, conversationId: string, operationId: string, action: "archive" | "restore") {
    const path = item(contextId, conversationId), operation_id = input(() => uuid(operationId));
    return post(`${path}/${action}`, { operation_id }, value => mutation(value, conversationId, action === "archive"), { mutation: true });
  }
  return Object.freeze({
    async importArtifact(contextId, operationId, file) {
      input(() => { uuid(contextId); uuid(operationId); });
      const body = input(() => encodeArtifactImport({ content: file, displayName: file.name, mediaType: file.type || "application/octet-stream" }));
      try {
        const v = record(await client.postBinary(`/api/v1/managed/contexts/${contextId}/artifacts/imports/${operationId}`, {
          body, contentType: "application/vnd.branespace.artifact-import.v1", maxResponseBytes: 4096,
          errorDetails: ERROR_DETAILS, signal: AbortSignal.timeout(60_000),
        }), ["artifact", "duplicate"]);
        const material = artifact(v.artifact);
        if (material.content_size_bytes !== file.size) return invalid();
        return Object.freeze({ artifact: material, duplicate: bool(v.duplicate) });
      } catch (error) { return failure(error, true, false); }
    },
    async inspectArtifactImport(contextId, operationId) {
      input(() => { uuid(contextId); uuid(operationId); });
      return post(`/api/v1/managed/contexts/${contextId}/artifacts/imports/${operationId}/inspect`, {}, value => artifactInspection(value, operationId));
    },
    async artifactContent(contextId, artifactId, versionId) {
      input(() => { uuid(contextId); uuid(artifactId); uuid(versionId); });
      try {
        if (!client.postJsonBinary) throw new Error();
        const content = await client.postJsonBinary(`/api/v1/managed/contexts/${contextId}/artifacts/${artifactId}/versions/${versionId}/content`, {
          body: {}, maxResponseBytes: 16 * 1024 * 1024, errorDetails: ERROR_DETAILS, signal: AbortSignal.timeout(60_000),
        });
        if (!(content instanceof Blob) || content.size > 16 * 1024 * 1024 || content.type !== "application/octet-stream") return invalid();
        return content;
      } catch (error) { return failure(error, false, false); }
    },
    async sessionStart(contextId, request) {
      input(() => uuid(contextId));
      const body = input(() => { record(request, ["attempt_id", "expected_revision"]); return { attempt_id: uuid(request.attempt_id), expected_revision: positive(request.expected_revision) }; });
      return post(`${CONTEXTS}/${contextId}/session/start`, body, value => attempt(value, contextId, body.attempt_id), { mutation: true, acceptedStatuses: [202] });
    },
    async sessionState(contextId, options) {
      input(() => uuid(contextId));
      return post(`${CONTEXTS}/${contextId}/session/query`, {}, value => humanState(value, contextId), { signal: options?.signal });
    },
    async sessionEnd(contextId) {
      input(() => uuid(contextId));
      return post(`${CONTEXTS}/${contextId}/session/end`, {}, value => {
        const state = humanState(value, contextId); if (state.state !== "signed_out") return invalid(); return state;
      }, { mutation: true });
    },
    sessionInspect: (contextId, attemptId, options) => sessionAttempt(contextId, attemptId, "inspect", options?.signal),
    sessionComplete: (contextId, attemptId) => sessionAttempt(contextId, attemptId, "complete"),
    sessionCancel: (contextId, attemptId) => sessionAttempt(contextId, attemptId, "cancel"),
    async list(contextId, options) {
      const path = base(contextId), limit = input(() => positive(options?.limit ?? 50, 100));
      const include_archived = input(() => bool(options?.include_archived ?? false));
      return post(`${path}/query`, { limit, include_archived }, value => {
        const v = record(value, ["conversations"]);
        if (!Array.isArray(v.conversations) || v.conversations.length > limit) return invalid();
        const rows = v.conversations.map(item => conversation(item)); unique(rows.map(row => row.conversation_id));
        if (!include_archived && rows.some(row => row.archived)) return invalid();
        return Object.freeze(rows);
      }, { signal: options?.signal });
    },
    async create(contextId, operationId) {
      const path = base(contextId), operation_id = input(() => uuid(operationId));
      return post(`${path}/create`, { operation_id }, value => mutation(value), { mutation: true });
    },
    async get(contextId, conversationId, options) {
      return post(`${item(contextId, conversationId)}/inspect`, {}, value => conversation(value, conversationId), { signal: options?.signal });
    },
    async history(contextId, conversationId, options) {
      const path = item(contextId, conversationId), before_sequence = input(() => options?.before_sequence == null ? null : positive(options.before_sequence));
      return post(`${path}/history`, { before_sequence }, value => history(value, conversationId, before_sequence), { signal: options?.signal });
    },
    async presets(contextId, options) {
      const path = base(contextId), limit = input(() => positive(options?.limit ?? 50, 100));
      const after_preset_id = input(() => options?.after_preset_id == null ? null : presetId(options.after_preset_id));
      return post(`${path}/presets/query`, { limit, after_preset_id }, value => presets(value, limit, after_preset_id), { signal: options?.signal });
    },
    async rename(contextId, conversationId, request) {
      const path = item(contextId, conversationId);
      const body = input(() => { record(request, ["title", "operation_id"]); return { title: label(request.title, 160), operation_id: uuid(request.operation_id) }; });
      return post(`${path}/rename`, body, value => mutation(value, conversationId, undefined, body.title), { mutation: true });
    },
    archive: (contextId, conversationId, operationId) => archive(contextId, conversationId, operationId, "archive"),
    restore: (contextId, conversationId, operationId) => archive(contextId, conversationId, operationId, "restore"),
    async delete(contextId, conversationId, operationId) {
      const path = item(contextId, conversationId), operation_id = input(() => uuid(operationId));
      return post(`${path}/delete`, { operation_id }, value => {
        const v = record(value, ["conversation_id", "duplicate", "content_cleanup_pending"]);
        if (uuid(v.conversation_id) !== conversationId) return invalid();
        return Object.freeze({ conversation_id: conversationId, duplicate: bool(v.duplicate), content_cleanup_pending: bool(v.content_cleanup_pending) });
      }, { mutation: true });
    },
    async send(contextId, conversationId, request) {
      const path = item(contextId, conversationId);
      const body = input(() => {
        const v = record(request, ["operation_id", "preset_id", "preset_revision", "text_blocks", ...materialFields(request)]);
        if (!Array.isArray(request.text_blocks) || request.text_blocks.length < 1 || request.text_blocks.length > 16 ||
          request.text_blocks.some(text => typeof text !== "string" || !text.trim() || /[\uD800-\uDFFF]/u.test(text)) ||
          request.text_blocks.reduce((sum, text) => sum + encoder.encode(text).length, 0) > 32_768) return invalid();
        return { operation_id: uuid(request.operation_id), preset_id: presetId(request.preset_id),
          preset_revision: presetRevision(request.preset_revision), text_blocks: [...request.text_blocks], ...material(v) };
      });
      input(() => { if (encoder.encode(JSON.stringify(body)).length > 65_536) invalid(); });
      return post(`${path}/turns`, body, sent, { mutation: true, sending: true, timeout: 300_000 });
    },
    async inspectOperation(contextId, operationId, options) {
      const path = base(contextId); input(() => uuid(operationId));
      return post(`${path}/operations/${operationId}/inspect`, {}, value => inspection(value, contextId, operationId), { signal: options?.signal });
    },
    async inspectMetadataOperation(contextId, operationId, request, options) {
      const path = base(contextId); input(() => uuid(operationId));
      const body = input(() => {
        const v = record(request, ["action", "conversation_id"]);
        const action = oneOf(v.action, METADATA_ACTIONS);
        const conversation_id = v.conversation_id === null ? null : uuid(v.conversation_id);
        if ((action === "create") !== (conversation_id === null)) return invalid();
        return { action, conversation_id };
      });
      return post(`${path}/metadata-operations/${operationId}/inspect`, body,
        value => metadataInspection(value, operationId, body), { signal: options?.signal });
    },
  } satisfies ManagedConversationOperations);
}
