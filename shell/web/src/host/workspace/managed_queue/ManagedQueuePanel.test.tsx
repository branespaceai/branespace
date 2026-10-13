import { createSignal } from "solid-js";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { ManagedInputDetail, ManagedQueueOperations, ManagedQueuePage } from "../../../contracts/onboarding/managedQueue";
import { ManagedConversationError } from "../../../contracts/onboarding/managedConversations";
import { button, context, conversationId, deferred, disposers, id, mount, operations as conversationOperations, preset } from "../managed/managedFixtures";
import { ManagedQueuePanel } from "./ManagedQueuePanel";
import { queueCustodyJournal, queueJournal } from "./journal";
const inputId = "90000000-0000-0000-0000-000000000001";
const operationId = "90000000-0000-0000-0000-000000000002";
const item = { input_id: inputId, conversation_id: conversationId, revision: 1, state: "pending" as const, position: 1, turn_id: null, reason: null, node_id: id, enrollment_event_id: id, operation_id: operationId, local_custody: null };
const page: ManagedQueuePage = { control: { conversation_id: conversationId, revision: 0, paused: true, reviewed_turn_id: null }, active_turn_id: null, inputs: [item], runtime: { armed: false, promotion_in_flight: false, control_revision: null } };
const detail: ManagedInputDetail = { input: item, command: { preset_id: preset.preset_id, preset_revision: preset.revision, text_blocks: ["Private queued draft"] } };
function operations() {
  return {
    recipient: vi.fn<ManagedQueueOperations["recipient"]>(async () => { throw new Error("No recipient fixture"); }),
    query: vi.fn<ManagedQueueOperations["query"]>(async () => page),
    inspect: vi.fn<ManagedQueueOperations["inspect"]>(async () => detail),
    enqueue: vi.fn<ManagedQueueOperations["enqueue"]>(async (_context, _conversation, request) => ({ input: { ...item, input_id: request.input_id }, duplicate: false })),
    edit: vi.fn<ManagedQueueOperations["edit"]>(async () => ({ input: item })),
    reorder: vi.fn<ManagedQueueOperations["reorder"]>(async () => ({ input: item })),
    remove: vi.fn<ManagedQueueOperations["remove"]>(async () => ({ input: { ...item, state: "removed" } })),
    control: vi.fn<ManagedQueueOperations["control"]>(async (_context, _conversation, request) => ({ control: { ...page.control, revision: 1, paused: request.paused }, runtime: { armed: !request.paused, promotion_in_flight: false, control_revision: request.paused ? null : 1 }, node: request.paused ? null : { node_id: id, node_revision: 1, enrollment_event_id: id } })),
  };
}
beforeEach(() => { localStorage.clear(); });
afterEach(() => { while (disposers.length) disposers.pop()!(); document.body.replaceChildren(); vi.restoreAllMocks(); });
async function ready() { await vi.waitFor(() => expect(button("Resume queue").disabled).toBe(false)); }

test("query, mount, and a new sign-in do not Resume; only the explicit choice does", async () => {
  const api = operations();
  const render = () => <ManagedQueuePanel context={context} conversationId={conversationId} operations={api} draft="Queued question" preset={preset} disabled={false} onQueued={() => {}} onAuthenticationRequired={() => {}} />;
  const dispose = mount(render); await ready(); expect(api.control).not.toHaveBeenCalled();
  button("Resume queue").click(); await vi.waitFor(() => expect(api.control).toHaveBeenCalledWith(id, conversationId, { expected_revision: 0, paused: false }));
  dispose(); const count = api.control.mock.calls.length; mount(render); await ready(); expect(api.control).toHaveBeenCalledTimes(count);
});
test("unknown enqueue persists only its input UUID, never retries, and remains inspectable after refresh", async () => {
  const api = operations(), complete = vi.fn(); api.enqueue.mockRejectedValue(new ManagedConversationError("outcome_unknown"));
  const dispose = mount(() => <ManagedQueuePanel context={context} conversationId={conversationId} operations={api} draft="Never persist this private message" preset={preset} disabled={false} onQueued={complete} onAuthenticationRequired={() => {}} />);
  await ready(); button("Queue message").click(); await vi.waitFor(() => expect(document.body.textContent).toContain("Unconfirmed queue requests"));
  expect(api.enqueue).toHaveBeenCalledTimes(1); expect(complete).not.toHaveBeenCalled();
  const retained = queueJournal(id, id, conversationId).read(); expect(retained).toHaveLength(1);
  expect(localStorage.getItem(localStorage.key(0)!)).toBe(retained[0]);
  dispose(); mount(() => <ManagedQueuePanel context={context} conversationId={conversationId} operations={api} draft="" preset={preset} disabled={false} onQueued={complete} onAuthenticationRequired={() => {}} />);
  await vi.waitFor(() => expect(button("Inspect unconfirmed input").disabled).toBe(false)); expect(api.enqueue).toHaveBeenCalledTimes(1); expect(button("Queue message").disabled).toBe(true);
  api.inspect.mockRejectedValue(new Error()); button("Inspect unconfirmed input").click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("absent record does not prove")); expect(queueJournal(id, id, conversationId).read()).toEqual(retained);
});
test("prepared held input cannot edit or reorder; explicit removal retains operation custody", async () => {
  const api = operations(), conversations = conversationOperations();
  api.query.mockResolvedValue({ ...page, inputs: [{ ...item, state: "held", reason: "acceptance_unknown", local_custody: { custody_id: id, revision: 2, custody_state: "unresolved", engine_entered: false, unknown_phases: ["submission"], turn_id: null } }] });
  mount(() => <ManagedQueuePanel context={context} conversationId={conversationId} operations={api} conversations={conversations} draft="" disabled={false} onQueued={() => {}} onAuthenticationRequired={() => {}} />);
  await vi.waitFor(() => expect(document.body.textContent).toContain("Acceptance is uncertain"));
  expect(button("Resume queue").disabled).toBe(true); expect(button("Edit input").disabled).toBe(true); expect(button("Move earlier").disabled).toBe(true);
  button("Remove input…").click(); expect(document.body.textContent).toContain("does not prove it stopped");
  api.query.mockResolvedValue({ ...page, inputs: [] }); button("Remove queued intent").click();
  await vi.waitFor(() => expect(api.remove).toHaveBeenCalledWith(id, conversationId, inputId, 1));
  expect(queueCustodyJournal(id, id, conversationId).read()).toEqual([{ input_id: inputId, operation_id: operationId }]);
  await vi.waitFor(() => expect(document.body.textContent).toContain("No pending inputs")); button("Inspect removed input operation").click();
  await vi.waitFor(() => expect(conversations.inspectOperation).toHaveBeenCalledWith(id, operationId));
  await vi.waitFor(() => expect(document.body.textContent).toContain("No local operation record")); expect(queueCustodyJournal(id, id, conversationId).read()).toHaveLength(1);
});
test("stale control is a refresh-required refusal, without automatic retry or Resume", async () => {
  const api = operations(); api.control.mockRejectedValue(new ManagedConversationError("conflict"));
  mount(() => <ManagedQueuePanel context={context} conversationId={conversationId} operations={api} draft="" disabled={false} onQueued={() => {}} onAuthenticationRequired={() => {}} />);
  await ready(); button("Resume queue").click(); await vi.waitFor(() => expect(document.body.textContent).toContain("queue changed before this action"));
  expect(button("Resume queue").disabled).toBe(true); expect(api.control).toHaveBeenCalledTimes(1);
  button("Refresh queue").click(); await ready(); expect(api.control).toHaveBeenCalledTimes(1);
});
test("successful enqueue preserves newly typed draft and late read cannot disclose another selection", async () => {
  const api = operations(), complete = vi.fn(), pending = deferred<{ input: typeof item; duplicate: boolean }>(); api.enqueue.mockReturnValue(pending.promise);
  const [draft, setDraft] = createSignal("Initial message");
  mount(() => <ManagedQueuePanel context={context} conversationId={conversationId} operations={api} draft={draft()} preset={preset} disabled={false} onQueued={complete} onAuthenticationRequired={() => {}} />);
  await ready(); button("Queue message").click(); await vi.waitFor(() => expect(api.enqueue).toHaveBeenCalledTimes(1)); setDraft("New unsent message");
  pending.resolve({ input: item, duplicate: false }); await vi.waitFor(() => expect(button("Queue message").disabled).toBe(false)); expect(complete).not.toHaveBeenCalled();
  const inspection = deferred<ManagedInputDetail>(); api.inspect.mockReturnValueOnce(inspection.promise); button("Inspect input").click();
  disposers.pop()!(); inspection.resolve(detail); await Promise.resolve(); expect(document.body.textContent).not.toContain("Private queued draft");
});
test("editing uses the inspected exact revision and text before clearing the detail", async () => {
  const api = operations(); mount(() => <ManagedQueuePanel context={context} conversationId={conversationId} operations={api} draft="" disabled={false} onQueued={() => {}} onAuthenticationRequired={() => {}} />);
  await ready(); button("Edit input").click(); await vi.waitFor(() => expect(button("Save queued message").disabled).toBe(false));
  button("Save queued message").click(); await vi.waitFor(() => expect(api.edit).toHaveBeenCalledWith(id, conversationId, inputId, { expected_revision: 1, text_blocks: ["Private queued draft"] }));
});

test("contextual inspection shows selected files while text edits preserve their server-owned selection", async () => {
  const api = operations();
  api.inspect.mockResolvedValue({ ...detail, command: { ...detail.command, attachment_egress_confirmed: true,
    attachments: [{ position: 1, artifact_id: id, artifact_version_id: id, content_object_id: "a".repeat(64), display_name: "private.txt", media_type: "text/plain", size_bytes: 360000 }] } });
  mount(() => <ManagedQueuePanel context={context} conversationId={conversationId} operations={api} draft="" disabled={false} onQueued={() => {}} onAuthenticationRequired={() => {}} />);
  await ready(); button("Edit input").click();
  await vi.waitFor(() => expect(document.querySelector('[aria-label="Queued attachments"]')?.textContent).toContain("private.txt"));
  expect(document.body.textContent).toContain("Editing the message keeps these selected file versions.");
  button("Save queued message").click();
  await vi.waitFor(() => expect(api.edit).toHaveBeenCalledWith(id, conversationId, inputId, { expected_revision: 1, text_blocks: ["Private queued draft"] }));
  expect(api.enqueue).not.toHaveBeenCalled(); expect(api.control).not.toHaveBeenCalled();
  expect(Object.values(localStorage).join()).not.toContain("private.txt");
});

test("confirmed removal offers explicit browser-only dismissal without inferring absent custody", async () => {
  const api = operations(), conversations = conversationOperations();
  mount(() => <ManagedQueuePanel context={context} conversationId={conversationId} operations={api} conversations={conversations} draft="" disabled={false} onQueued={() => {}} onAuthenticationRequired={() => {}} />);
  await ready(); button("Remove input…").click(); api.query.mockResolvedValue({ ...page, inputs: [] }); button("Remove queued intent").click();
  await vi.waitFor(() => expect(button("Stop tracking queue operation…")).toBeTruthy());
  expect(conversations.inspectOperation).not.toHaveBeenCalled(); expect(queueCustodyJournal(id, id, conversationId).read()).toHaveLength(1);
  button("Stop tracking queue operation…").click(); expect(document.body.textContent).toContain("uncertain effects remain unchanged");
  expect(document.body.textContent).toContain(operationId); button("Keep tracking").click(); expect(queueCustodyJournal(id, id, conversationId).read()).toHaveLength(1);
  button("Stop tracking queue operation…").click(); button("Stop browser tracking").click();
  expect(queueCustodyJournal(id, id, conversationId).read()).toHaveLength(0); expect(api.remove).toHaveBeenCalledTimes(1);
  expect(conversations.inspectOperation).not.toHaveBeenCalled();
});
