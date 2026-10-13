import { createSignal } from "solid-js";
import { afterEach, describe, expect, test, vi } from "vitest";
import { ManagedConversationError, type ManagedConversationOperations, type ManagedHumanAttempt } from "../../../contracts/onboarding/managedConversations";
import { ManagedConversationWorkspace } from "./ManagedConversationWorkspace";
import { managedOperationJournal } from "./operationJournal";
import { humanAttemptJournal } from "./humanAttemptJournal";
import { queueOperations, recipient } from "./managedFixtures";
import { attempt, button, context, conversationId, deferred, disposers, history, id, menu, mount, operations, preset, row, turnId } from "./managedFixtures";

afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); localStorage.clear(); vi.restoreAllMocks(); });
async function opened() { await vi.waitFor(() => expect(button("Private conversation")).toBeTruthy()); button("Private conversation").click(); await vi.waitFor(() => expect(document.body.textContent).toContain("Private answer")); }
async function draft() { await menu("Managed model profile", "Company model"); const input = document.querySelector("textarea")!; input.value = "Unpersisted request"; input.dispatchEvent(new Event("input", { bubbles: true })); }
function storageText() { return Object.keys(localStorage).map(key => localStorage.getItem(key)).join(); }

describe("managed private conversations", () => {
  async function attach(api: ReturnType<typeof operations>) {
    api.importArtifact.mockResolvedValue({ artifact: { artifact_id: id, version_id: turnId, content_object_id: "c".repeat(64), content_size_bytes: 12 }, duplicate: false });
    const file = new File(["private data"], "private.txt", { type: "text/plain" });
    await vi.waitFor(() => expect(button("Attach file").disabled).toBe(false));
    const input = document.querySelector<HTMLInputElement>('input[aria-label="Choose message attachment"]')!;
    Object.defineProperty(input, "files", { value: [file], configurable: true }); input.dispatchEvent(new Event("change", { bubbles: true }));
    await vi.waitFor(() => expect(document.querySelector('input[aria-label="Confirm file disclosure"]')).not.toBeNull());
    return document.querySelector<HTMLInputElement>('input[aria-label="Confirm file disclosure"]')!;
  }
  test("shows the recipient and queues exact files only after deliberate confirmation", async () => {
    const api = operations(), queue = queueOperations();
    mount(() => <ManagedConversationWorkspace context={context} operations={api} queue={queue} />); await opened(); await draft();
    const confirmation = await attach(api);
    expect(document.body.textContent).toContain("exact-company-model"); expect(document.body.textContent).toContain("external model provider");
    expect(button("Send").disabled).toBe(true); expect(button("Queue message").disabled).toBe(true);
    confirmation.click(); await vi.waitFor(() => expect(button("Queue message").disabled).toBe(false)); button("Queue message").click();
    await vi.waitFor(() => expect(queue.enqueue).toHaveBeenCalledOnce());
    const command = queue.enqueue.mock.calls[0]![2];
    expect(command).toMatchObject({ attachment_egress_confirmed: true, attachment_recipient_digest: recipient.recipient_digest,
      attachments: [{ position: 1, artifact_id: id, artifact_version_id: turnId, content_object_id: "c".repeat(64), display_name: "private.txt", media_type: "text/plain", size_bytes: 12 }] });
    await vi.waitFor(() => expect(document.querySelector('input[aria-label="Confirm file disclosure"]')).toBeNull());
    expect(api.send).not.toHaveBeenCalled();
    expect(JSON.stringify(localStorage)).not.toContain("private.txt");
  });
  test("recipient refresh invalidates consent and direct send consumes the newly reviewed selection", async () => {
    const api = operations(), queue = queueOperations();
    mount(() => <ManagedConversationWorkspace context={context} operations={api} queue={queue} />); await opened(); await draft();
    const confirmation = await attach(api); confirmation.click();
    await vi.waitFor(() => expect(button("Send").disabled).toBe(false));
    const changed = { ...recipient, recipient_digest: "sha256:" + "e".repeat(64), model_authority_scope: { ...recipient.model_authority_scope, model: { model_id: "new-exact-model" } } };
    queue.recipient.mockResolvedValue(changed); button("Refresh recipient").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("new-exact-model"));
    expect(confirmation.checked).toBe(false); expect(button("Send").disabled).toBe(true);
    confirmation.click(); button("Send").click(); await vi.waitFor(() => expect(api.send).toHaveBeenCalledOnce());
    expect(api.send.mock.calls[0]![2]).toMatchObject({ attachment_recipient_digest: changed.recipient_digest, attachments: [{ artifact_version_id: turnId }] });
    await vi.waitFor(() => expect(document.querySelector('input[aria-label="Confirm file disclosure"]')).toBeNull());
  });
  test("a pending upload blocks send and a late upload cannot cross conversation selection", async () => {
    const api = operations(), queue = queueOperations(), upload = deferred<Awaited<ReturnType<typeof api.importArtifact>>>();
    api.importArtifact.mockReturnValue(upload.promise);
    const other = { ...row, conversation_id: "40000000-0000-0000-0000-000000000004", title: "Other conversation" };
    api.list.mockResolvedValue([row, other]); api.get.mockImplementation(async (_c, id) => id === conversationId ? row : other);
    api.history.mockImplementation(async (_c, id) => ({ ...history, conversation_id: id }));
    mount(() => <ManagedConversationWorkspace context={context} operations={api} queue={queue} />); await opened(); await draft();
    await vi.waitFor(() => expect(button("Attach file").disabled).toBe(false));
    const input = document.querySelector<HTMLInputElement>('input[aria-label="Choose message attachment"]')!;
    Object.defineProperty(input, "files", { value: [new File(["private data"], "private.txt", { type: "text/plain" })] }); input.dispatchEvent(new Event("change", { bubbles: true }));
    await vi.waitFor(() => expect(api.importArtifact).toHaveBeenCalledOnce()); expect(button("Send").disabled).toBe(true);
    button("Other conversation").click();
    upload.resolve({ artifact: { artifact_id: id, version_id: turnId, content_object_id: "c".repeat(64), content_size_bytes: 12 }, duplicate: false });
    await vi.waitFor(() => expect(api.get).toHaveBeenLastCalledWith(id, other.conversation_id));
    expect(document.querySelector('input[aria-label="Confirm file disclosure"]')).toBeNull(); expect(api.send).not.toHaveBeenCalled();
  });
  test("failed file selection cannot silently become a text-only message", async () => {
    const api = operations(), queue = queueOperations(); api.importArtifact.mockRejectedValue(new ManagedConversationError("outcome_unknown"));
    mount(() => <ManagedConversationWorkspace context={context} operations={api} queue={queue} />); await opened(); await draft();
    await vi.waitFor(() => expect(button("Attach file").disabled).toBe(false));
    const input = document.querySelector<HTMLInputElement>('input[aria-label="Choose message attachment"]')!;
    Object.defineProperty(input, "files", { value: [new File(["private data"], "private.txt")] }); input.dispatchEvent(new Event("change", { bubbles: true }));
    await vi.waitFor(() => expect(document.body.textContent).toContain("File selection was not confirmed"));
    expect(button("Send").disabled).toBe(true); expect(button("Queue message").disabled).toBe(true);
    expect(api.importArtifact).toHaveBeenCalledOnce(); expect(api.send).not.toHaveBeenCalled();
    expect(JSON.stringify(localStorage)).not.toContain("private.txt");
    button("Discard failed file selection").click(); await vi.waitFor(() => expect(button("Send").disabled).toBe(false));
  });
  test("switching conversations releases only the previous queue's composer lock", async () => {
    const api = operations(), queue = queueOperations(), pending = deferred<Awaited<ReturnType<typeof queue.enqueue>>>();
    queue.enqueue.mockReturnValue(pending.promise);
    const other = { ...row, conversation_id: "40000000-0000-0000-0000-000000000004", title: "Other conversation" };
    api.list.mockResolvedValue([row, other]); api.get.mockImplementation(async (_c, id) => id === conversationId ? row : other);
    api.history.mockImplementation(async (_c, id) => ({ ...history, conversation_id: id }));
    mount(() => <ManagedConversationWorkspace context={context} operations={api} queue={queue} />); await opened(); await draft();
    await vi.waitFor(() => expect(button("Queue message").disabled).toBe(false)); button("Queue message").click();
    await vi.waitFor(() => expect(queue.enqueue).toHaveBeenCalledOnce()); expect(document.querySelector("textarea")!.disabled).toBe(true);
    button("Other conversation").click(); await vi.waitFor(() => expect(api.get).toHaveBeenLastCalledWith(id, other.conversation_id));
    expect(document.querySelector("textarea")!.disabled).toBe(false);
  });
  test("restores a refreshed sign-in for inspection only and still requires explicit Complete", async () => {
    humanAttemptJournal(id, id).retain(turnId);
    const api = operations(); api.sessionState.mockResolvedValue({ context_id: id, state: "signed_out" });
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("Inspect sign-in")).toBeTruthy());
    expect(api.sessionStart).not.toHaveBeenCalled(); expect(api.sessionInspect).not.toHaveBeenCalled(); expect(api.sessionComplete).not.toHaveBeenCalled();
    button("Inspect sign-in").click(); await vi.waitFor(() => expect(button("Complete sign-in")).toBeTruthy());
    expect(api.sessionComplete).not.toHaveBeenCalled(); button("Cancel sign-in").click();
    await vi.waitFor(() => expect(api.sessionCancel).toHaveBeenCalledExactlyOnceWith(id, turnId));
    expect(humanAttemptJournal(id, id).read()).toEqual([]); expect(api.list).not.toHaveBeenCalled();
  });
  test("a stale completed receipt never proves a fresh authenticated session", async () => {
    humanAttemptJournal(id, id).retain(turnId);
    const api = operations(); api.sessionState.mockResolvedValue({ context_id: id, state: "signed_out" });
    api.sessionInspect.mockResolvedValue(attempt(turnId, "completed"));
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("Inspect sign-in")).toBeTruthy()); button("Inspect sign-in").click();
    await vi.waitFor(() => expect(api.sessionState).toHaveBeenCalledTimes(2));
    expect(api.list).not.toHaveBeenCalled(); expect(api.sessionComplete).not.toHaveBeenCalled(); expect(humanAttemptJournal(id, id).read()).toEqual([]);
  });
  test.each(["unavailable", "invalid_response"] as const)("ends a %s retained ceremony through confirmed sessionEnd after restart", async code => {
    humanAttemptJournal(id, id).retain(turnId);
    const api = operations(); api.sessionState.mockResolvedValue({ context_id: id, state: "signed_out" }); api.sessionInspect.mockRejectedValue(new ManagedConversationError(code));
    const ending = deferred<{ context_id: string; state: "signed_out" }>(); api.sessionEnd.mockReturnValue(ending.promise);
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("Inspect sign-in")).toBeTruthy()); button("Inspect sign-in").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Sign-in status is unavailable."));
    expect(humanAttemptJournal(id, id).read()).toEqual([turnId]); button("End pending sign-in").click();
    expect(humanAttemptJournal(id, id).read()).toEqual([turnId]); ending.resolve({ context_id: id, state: "signed_out" });
    await vi.waitFor(() => expect(humanAttemptJournal(id, id).read()).toEqual([])); expect(api.sessionStart).not.toHaveBeenCalled();
    button("Sign in").click(); await vi.waitFor(() => expect(api.sessionStart).toHaveBeenCalledOnce());
    expect(humanAttemptJournal(id, id).read()).toEqual([api.sessionStart.mock.calls[0]![1].attempt_id]);
  });
  test("a delayed End acknowledgement never discards another tab's later sign-in identity", async () => {
    const journal = humanAttemptJournal(id, id); journal.retain(turnId);
    const api = operations(); api.sessionState.mockResolvedValue({ context_id: id, state: "signed_out" });
    const ending = deferred<{ context_id: string; state: "signed_out" }>(); api.sessionEnd.mockReturnValue(ending.promise);
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("End pending sign-in")).toBeTruthy()); button("End pending sign-in").click();
    journal.retain(conversationId); ending.resolve({ context_id: id, state: "signed_out" });
    await vi.waitFor(() => expect(journal.read()).toEqual([conversationId]));
    button("Inspect sign-in").click(); await vi.waitFor(() => expect(api.sessionInspect).toHaveBeenCalledWith(id, conversationId, expect.anything()));
    expect(api.sessionStart).not.toHaveBeenCalled(); expect(api.sessionComplete).not.toHaveBeenCalled();
  });
  test("inspection cannot publish a historical sign-in while End is pending", async () => {
    humanAttemptJournal(id, id).retain(turnId);
    const api = operations(); api.sessionState.mockResolvedValueOnce({ context_id: id, state: "signed_out" });
    api.sessionInspect.mockResolvedValue(attempt(turnId, "completed"));
    const ending = deferred<{ context_id: string; state: "signed_out" }>(); api.sessionEnd.mockReturnValue(ending.promise);
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("End pending sign-in")).toBeTruthy()); button("End pending sign-in").click();
    expect(button("Inspect sign-in").disabled).toBe(true); button("Inspect sign-in").click();
    ending.resolve({ context_id: id, state: "signed_out" });
    await vi.waitFor(() => expect(button("Sign in").disabled).toBe(false));
    expect(api.sessionInspect).not.toHaveBeenCalled(); expect(api.list).not.toHaveBeenCalled();
  });
  test("requires explicit sign-in completion and checks current session before reading data", async () => {
    const api = operations(); api.sessionState.mockResolvedValue({ context_id: id, state: "signed_out" });
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("Sign in").disabled).toBe(false)); expect(api.list).not.toHaveBeenCalled();
    button("Sign in").click(); await vi.waitFor(() => expect(api.sessionStart).toHaveBeenCalledOnce());
    button("Inspect sign-in").click(); await vi.waitFor(() => expect(button("Complete sign-in")).toBeTruthy());
    expect(api.sessionComplete).not.toHaveBeenCalled(); expect(api.list).not.toHaveBeenCalled();
    api.sessionState.mockResolvedValue({ context_id: id, state: "signed_in" }); button("Complete sign-in").click();
    await opened(); expect(api.sessionComplete).toHaveBeenCalledOnce();
  });
  test("cancel wins over a late successful start response", async () => {
    const api = operations(); api.sessionState.mockResolvedValue({ context_id: id, state: "signed_out" });
    const pending = deferred<ManagedHumanAttempt>(); api.sessionStart.mockReturnValue(pending.promise);
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("Sign in").disabled).toBe(false)); button("Sign in").click();
    await vi.waitFor(() => expect(api.sessionStart).toHaveBeenCalledOnce()); button("Cancel sign-in").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Sign-in cancelled."));
    pending.resolve(attempt(api.sessionStart.mock.calls[0]![1].attempt_id, "ready"));
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(document.body.textContent).not.toContain("Sign-in is ready."); expect(api.sessionComplete).not.toHaveBeenCalled();
  });
  test("an earlier session-state read cannot revive authority during a replacement login", async () => {
    const api = operations(); api.sessionState.mockResolvedValueOnce({ context_id: id, state: "signed_out" });
    const pending = deferred<{ context_id: string; state: "signed_in" }>(); api.sessionState.mockReturnValueOnce(pending.promise);
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("Sign in").disabled).toBe(false)); button("Check sign-in").click(); button("Sign in").click();
    await vi.waitFor(() => expect(api.sessionStart).toHaveBeenCalledOnce()); pending.resolve({ context_id: id, state: "signed_in" });
    await new Promise(resolve => setTimeout(resolve, 20)); expect(api.list).not.toHaveBeenCalled();
  });
  test("cancellation remains available during Complete and suppresses a late completion receipt", async () => {
    const api = operations(); api.sessionState.mockResolvedValue({ context_id: id, state: "signed_out" });
    const pending = deferred<ManagedHumanAttempt>(); api.sessionComplete.mockReturnValue(pending.promise);
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("Sign in").disabled).toBe(false)); button("Sign in").click();
    await vi.waitFor(() => expect(api.sessionStart).toHaveBeenCalledOnce()); button("Inspect sign-in").click();
    await vi.waitFor(() => expect(button("Complete sign-in")).toBeTruthy()); button("Complete sign-in").click(); button("Cancel sign-in").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Sign-in cancelled."));
    pending.resolve(attempt(api.sessionStart.mock.calls[0]![1].attempt_id, "completed"));
    await new Promise(resolve => setTimeout(resolve, 20)); expect(api.list).not.toHaveBeenCalled(); expect(api.sessionState).toHaveBeenCalledOnce();
  });
  test("a definite local validation failure discards its undispatched identifier", async () => {
    const api = operations(); api.send.mockRejectedValue(new ManagedConversationError("invalid_request"));
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await opened(); await draft(); button("Send").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("The request is invalid."));
    expect(managedOperationJournal(id, id).read()).toEqual([]);
  });
  test("a fresh pre-dispatch authentication refusal retires only its new identifier", async () => {
    const prior = { operation_id: turnId, context_id: id, conversation_id: "40000000-0000-0000-0000-000000000004", action: "send" as const };
    const journal = managedOperationJournal(id, id); journal.retain(prior);
    const api = operations(); api.send.mockRejectedValue(new ManagedConversationError("authentication_required_before_send"));
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await opened(); await draft(); button("Send").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("This request was not sent."));
    expect(journal.read()).toEqual([prior]); expect(api.send).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("Private answer"); expect(storageText()).not.toContain("Unpersisted request");
    expect(button("Sign in").disabled).toBe(false);
  });
  test("ordinary authentication failure retains a possibly completed send", async () => {
    const api = operations(); api.send.mockRejectedValue(new ManagedConversationError("authentication_required"));
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await opened(); await draft(); button("Send").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("The operation was not confirmed."));
    expect(managedOperationJournal(id, id).read()).toHaveLength(1); expect(api.send).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("This request was not sent.");
  });
  test("a late pre-dispatch refusal cannot retire a record restored by a new mounted owner", async () => {
    const api = operations(); const pending = deferred<never>(); api.send.mockReturnValue(pending.promise);
    const dispose = mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await opened(); await draft(); button("Send").click();
    await vi.waitFor(() => expect(api.send).toHaveBeenCalledOnce());
    const retained = managedOperationJournal(id, id).read(); expect(retained).toHaveLength(1);
    dispose(); document.body.replaceChildren(); mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    pending.reject(new ManagedConversationError("authentication_required_before_send"));
    await vi.waitFor(() => expect(button("Inspect operation")).toBeTruthy());
    expect(managedOperationJournal(id, id).read()).toEqual(retained); expect(api.send).toHaveBeenCalledOnce();
  });
  test("oversized UTF-8 rename is blocked before retaining or dispatching an operation", async () => {
    const api = operations(); mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await opened();
    await menu("Managed conversation options", "Rename");
    const input = document.querySelector<HTMLInputElement>('[role="dialog"] input')!; input.value = "😀".repeat(41); input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(button("Save name").disabled).toBe(true); expect(managedOperationJournal(id, id).read()).toEqual([]); expect(api.rename).not.toHaveBeenCalled();
  });
  test("retains an operation before send and stores no prompt, title, answer or credential", async () => {
    const api = operations(); api.send.mockImplementation(async (_context, _conversation, request) => {
      expect(managedOperationJournal(id, id).read()[0]?.operation_id).toBe(request.operation_id);
      expect(storageText()).not.toContain("Unpersisted request"); expect(storageText()).not.toContain("Private");
      return { turn: { turn_id: turnId, state: "completed", revision: 3 }, custody_id: turnId, custody_state: "settled" };
    });
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await opened(); await draft(); button("Send").click();
    await vi.waitFor(() => expect(api.send).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(managedOperationJournal(id, id).read()).toEqual([]));
    expect(api.send.mock.calls[0]![2]).toMatchObject({ preset_id: preset.preset_id, preset_revision: preset.revision, text_blocks: ["Unpersisted request"] });
  });
  test.each(["rejection", "successful_unknown"])("preserves %s without replay across remount and null custody inspection", async mode => {
    const api = operations();
    if (mode === "rejection") api.send.mockRejectedValue(new ManagedConversationError("outcome_unknown"));
    else api.send.mockResolvedValue({ turn: { turn_id: turnId, state: "outcome_unknown", revision: 3 }, custody_id: turnId, custody_state: "unresolved" });
    const dispose = mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await opened(); await draft(); button("Send").click();
    await vi.waitFor(() => expect(api.send).toHaveBeenCalledOnce()); await vi.waitFor(() => expect(button("Inspect operation")).toBeTruthy());
    expect(managedOperationJournal(id, id).read()).toHaveLength(1); expect(storageText()).not.toContain("Unpersisted request");
    dispose(); document.body.replaceChildren(); mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("Inspect operation")).toBeTruthy()); button("Inspect operation").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("does not prove that nothing happened"));
    expect(api.send).toHaveBeenCalledOnce(); expect(managedOperationJournal(id, id).read()).toHaveLength(1);
  });
  test("storage failure prevents dispatch rather than losing recovery identity", async () => {
    const api = operations(); mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await opened(); await draft();
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("quota"); }); button("Send").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("No request was sent.")); expect(api.send).not.toHaveBeenCalled();
  });
  test("retained send fences its conversation without blocking explicit creation or another conversation", async () => {
    const journal = managedOperationJournal(id, id);
    const retained = { operation_id: turnId, context_id: id, conversation_id: conversationId, action: "send" as const };
    journal.retain(retained);
    const other = { ...row, conversation_id: "40000000-0000-0000-0000-000000000004", title: "Other conversation" };
    const api = operations(); api.list.mockResolvedValue([row, other]);
    api.get.mockImplementation(async (_context, value) => value === conversationId ? row : other);
    api.history.mockImplementation(async (_context, value) => ({ ...history, conversation_id: value }));
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await opened();
    expect(document.querySelector("textarea")!.disabled).toBe(true);
    expect(button("New conversation").disabled).toBe(false);
    button("Inspect operation").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("does not prove that nothing happened"));
    expect(document.querySelector("textarea")!.disabled).toBe(true);
    button("Other conversation").click(); await vi.waitFor(() => expect(button("Managed model profile").disabled).toBe(false));
    expect(document.querySelector("textarea")!.disabled).toBe(false);
    await draft(); button("Send").click();
    await vi.waitFor(() => expect(api.send).toHaveBeenCalledOnce());
    expect(api.send.mock.calls[0]![1]).toBe(other.conversation_id);
    expect(api.send.mock.calls[0]![2].operation_id).not.toBe(turnId);
    await vi.waitFor(() => expect(journal.read()).toEqual([retained]));
    await vi.waitFor(() => expect(button("New conversation").disabled).toBe(false));
    button("New conversation").click(); await vi.waitFor(() => expect(api.create).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(journal.read()).toEqual([retained]));
    expect(api.send).toHaveBeenCalledOnce();
  });
  test("late history after signout and authority replacement cannot redisclose private content", async () => {
    const api = operations(); const pending = deferred<typeof history>(); api.history.mockReturnValue(pending.promise);
    const [active, setActive] = createSignal<ManagedConversationOperations | undefined>(api);
    mount(() => <ManagedConversationWorkspace context={context} operations={active()} />);
    await vi.waitFor(() => expect(button("Private conversation")).toBeTruthy()); button("Private conversation").click();
    await vi.waitFor(() => expect(api.history).toHaveBeenCalled()); button("Sign out").click(); setActive(undefined);
    pending.resolve(history); await new Promise(resolve => setTimeout(resolve, 20));
    expect(document.body.textContent).not.toContain("Private answer"); expect(document.body.textContent).not.toContain("Private question");
  });
  test("keeps an empty preset page with continuation discoverable", async () => {
    const api = operations(); api.presets.mockResolvedValueOnce({ presets: [], next_after_preset_id: "preset_" + "0".repeat(32) });
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await opened(); button("More profiles").click();
    await vi.waitFor(() => expect(api.presets).toHaveBeenCalledWith(id, { limit: 50, after_preset_id: "preset_" + "0".repeat(32) }));
    expect(api.send).not.toHaveBeenCalled();
  });
  test("requires confirmation before permanent archived deletion and reports cleanup pending", async () => {
    const api = operations(); const archived = { ...row, archived: true };
    api.list.mockResolvedValue([archived]); api.get.mockResolvedValue(archived);
    api.delete.mockResolvedValue({ conversation_id: conversationId, duplicate: false, content_cleanup_pending: true });
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />);
    await vi.waitFor(() => expect(button("Archived conversations")).toBeTruthy()); button("Archived conversations").click(); await opened();
    await menu("Managed conversation options", "Delete permanently…"); expect(api.delete).not.toHaveBeenCalled();
    button("Delete permanently").click(); await vi.waitFor(() => expect(api.delete).toHaveBeenCalledOnce());
    expect(document.body.textContent).toContain("cleanup is still pending");
  });
});
