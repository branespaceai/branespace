import { render } from "solid-js/web";
import type { JSX } from "solid-js";
import { vi } from "vitest";
import type { ManagedContext, ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import type { ManagedConversation, ManagedConversationHistory, ManagedConversationOperations, ManagedHumanAttempt } from "../../../contracts/onboarding/managedConversations";
import type { ManagedInputRecipient, ManagedQueueOperations } from "../../../contracts/onboarding/managedQueue";

export const id = "10000000-0000-0000-0000-000000000001";
export const conversationId = "20000000-0000-0000-0000-000000000002";
export const turnId = "30000000-0000-0000-0000-000000000003";
export const context: ManagedContext = { context_id: id, ownership_relation_id: id, local_principal_id: id,
  remote_principal_id: id, remote_private_space_id: id, state: "active", revision: 1,
  configuration: { service_origin: "https://workspace.example", store_id: id, history_id: id, context_id: "Company",
    issuer: "https://id.example", discovery_url: "https://id.example/.well-known/openid-configuration", client_id: "desktop",
    redirect_uri: "http://127.0.0.1:44100/callback", signing_algorithm: "RS256", resource: "https://workspace.example",
    issuer_ca_file: null, service_ca_file: null } };
export const row: ManagedConversation = { conversation_id: conversationId, title: "Private conversation", created_at: "2026-10-05T10:00:00Z", updated_at: "2026-10-05T10:00:00Z", archived: false, revision: 1 };
export const history: ManagedConversationHistory = { conversation_id: conversationId, turns: [{ turn_id: turnId, accepted_event_sequence: 4, state: "completed", submitted_message_id: id,
  submitted_text_blocks: ["Private question"], output_message_id: turnId, output_text_blocks: ["Private answer"] }], truncated: false, next_before_sequence: 4 };
export const preset = { preset_id: `preset_${"1".repeat(32)}`, revision: `rev_${"2".repeat(32)}`, display_name: "Company model" };
export const recipient: ManagedInputRecipient = {
  conversation_id: conversationId, preset_id: preset.preset_id, preset_revision: preset.revision,
  recipient_digest: "sha256:" + "d".repeat(64), model_authority_scope: { schema_version: 1,
    provider: { provider_id: "company.model", provider_plugin_id: "company.plugin", provider_class: "cloud_api" },
    model: { model_id: "exact-company-model" }, data_egress: { class: "external_provider" }, connection: { connection_type_id: null } },
};
export function queueOperations() {
  const input = { input_id: turnId, conversation_id: conversationId, revision: 1, state: "pending" as const,
    position: 1, turn_id: null, reason: null, node_id: id, enrollment_event_id: id };
  return {
    recipient: vi.fn<ManagedQueueOperations["recipient"]>(async () => recipient),
    query: vi.fn<ManagedQueueOperations["query"]>(async () => ({ inputs: [], active_turn_id: null,
      control: { conversation_id: conversationId, revision: 0, paused: true, reviewed_turn_id: null },
      runtime: { armed: false, promotion_in_flight: false, control_revision: null } })),
    enqueue: vi.fn<ManagedQueueOperations["enqueue"]>(async (_context, _conversation, request) => ({ input: { ...input, input_id: request.input_id }, duplicate: false })),
    inspect: vi.fn<ManagedQueueOperations["inspect"]>(), edit: vi.fn<ManagedQueueOperations["edit"]>(),
    reorder: vi.fn<ManagedQueueOperations["reorder"]>(), remove: vi.fn<ManagedQueueOperations["remove"]>(), control: vi.fn<ManagedQueueOperations["control"]>(),
  };
}
export const attempt = (attempt_id: string, state: ManagedHumanAttempt["state"]): ManagedHumanAttempt => ({ attempt_id, context_id: id, state });
export function operations() {
  return {
    importArtifact: vi.fn<ManagedConversationOperations["importArtifact"]>(async () => { throw new Error("No import fixture"); }),
    inspectArtifactImport: vi.fn<ManagedConversationOperations["inspectArtifactImport"]>(async (_context, operation_id) => ({ operation_id, state: "unresolved", artifact: null })),
    artifactContent: vi.fn<ManagedConversationOperations["artifactContent"]>(async () => new Blob([], { type: "application/octet-stream" })),
    sessionStart: vi.fn<ManagedConversationOperations["sessionStart"]>(async (_id, value) => attempt(value.attempt_id, "signing_in")),
    sessionState: vi.fn<ManagedConversationOperations["sessionState"]>(async () => ({ context_id: id, state: "signed_in" })),
    sessionEnd: vi.fn<ManagedConversationOperations["sessionEnd"]>(async () => ({ context_id: id, state: "signed_out" })),
    sessionInspect: vi.fn<ManagedConversationOperations["sessionInspect"]>(async (_id, value) => attempt(value, "ready")),
    sessionComplete: vi.fn<ManagedConversationOperations["sessionComplete"]>(async (_id, value) => attempt(value, "completed")),
    sessionCancel: vi.fn<ManagedConversationOperations["sessionCancel"]>(async (_id, value) => attempt(value, "cancelled")),
    list: vi.fn<ManagedConversationOperations["list"]>(async () => [row]),
    create: vi.fn<ManagedConversationOperations["create"]>(async () => ({ conversation: row, duplicate: false })),
    get: vi.fn<ManagedConversationOperations["get"]>(async () => row),
    history: vi.fn<ManagedConversationOperations["history"]>(async () => history),
    presets: vi.fn<ManagedConversationOperations["presets"]>(async () => ({ presets: [preset], next_after_preset_id: null })),
    rename: vi.fn<ManagedConversationOperations["rename"]>(async (_context, _conversation, value) => ({ conversation: { ...row, title: value.title, revision: 2 }, duplicate: false })),
    archive: vi.fn<ManagedConversationOperations["archive"]>(async () => ({ conversation: { ...row, archived: true }, duplicate: false })),
    restore: vi.fn<ManagedConversationOperations["restore"]>(async () => ({ conversation: row, duplicate: false })),
    delete: vi.fn<ManagedConversationOperations["delete"]>(async () => ({ conversation_id: conversationId, duplicate: false, content_cleanup_pending: false })),
    send: vi.fn<ManagedConversationOperations["send"]>(async () => ({ turn: { turn_id: turnId, state: "completed", revision: 3 }, custody_id: turnId, custody_state: "settled" })),
    inspectOperation: vi.fn<ManagedConversationOperations["inspectOperation"]>(async (_context, operation_id) => ({ operation_id, custody: null })),
    inspectMetadataOperation: vi.fn<ManagedConversationOperations["inspectMetadataOperation"]>(async (_context, operation_id, request) => ({ operation_id, ...request, state: "unresolved" })),
  };
}
export function contexts() { return { list: vi.fn(async () => [context]) } as unknown as ManagedContextOperations; }
export const disposers: (() => void)[] = [];
export function mount(component: () => JSX.Element) { const node = document.createElement("div"); document.body.append(node); const dispose = render(component, node); disposers.push(dispose); return dispose; }
export function button(label: string) {
  const node = [...document.querySelectorAll<HTMLButtonElement>("button")].find(value => value.textContent?.trim() === label || value.getAttribute("aria-label") === label);
  if (!node) throw new Error(`Missing button ${label}`); return node;
}
export async function menu(trigger: string, item: string) {
  button(trigger).dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  await vi.waitFor(() => { if (![...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].some(value => value.textContent?.trim() === item)) throw new Error("Menu not open"); });
  [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(value => value.textContent?.trim() === item)!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
}
export function deferred<T>() { let resolve!: (value: T) => void; let reject!: (error: unknown) => void; const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; }
