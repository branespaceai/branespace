import { createSignal } from "solid-js";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { ManagedConversationOperations, ManagedMetadataInspection } from "../../../contracts/onboarding/managedConversations";
import { ManagedConversationWorkspace } from "./ManagedConversationWorkspace";
import { managedOperationJournal } from "./operationJournal";
import { button, context, conversationId, deferred, disposers, id, mount, operations, turnId } from "./managedFixtures";

afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); localStorage.clear(); vi.restoreAllMocks(); });
const journal = () => managedOperationJournal(id, id);
const retained = (action: "create" | "rename" | "archive" | "restore" | "delete" = "rename") => ({ operation_id: turnId, context_id: id, conversation_id: action === "create" ? null : conversationId, action });
const confirmed = (action: ManagedMetadataInspection["action"] = "rename"): ManagedMetadataInspection => ({ operation_id: turnId, action, conversation_id: conversationId, state: "confirmed" });
const hasStop = () => [...document.querySelectorAll("button")].some(item => item.textContent === "Stop tracking this operation");
async function ready() { await vi.waitFor(() => expect(button("Inspect service receipt").disabled).toBe(false)); }

describe("managed metadata receipt reconciliation", () => {
  test.each(["create", "rename", "archive", "restore", "delete"] as const)("only explicit inspection and dismissal close confirmed %s tracking", async action => {
    const record = retained(action); journal().retain(record);
    const api = operations(); api.inspectMetadataOperation.mockResolvedValue(confirmed(action));
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await ready();
    expect(api.inspectMetadataOperation).not.toHaveBeenCalled();
    button("Inspect service receipt").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("The service recorded this operation completed."));
    expect(api.inspectMetadataOperation).toHaveBeenCalledExactlyOnceWith(id, turnId, { action, conversation_id: record.conversation_id });
    expect(journal().read()).toEqual([record]);
    button("Stop tracking this operation").click(); expect(journal().read()).toEqual([]);
    for (const name of ["create", "rename", "archive", "restore", "delete", "send", "inspectOperation"] as const) expect(api[name]).not.toHaveBeenCalled();
  });
  test("unresolved or unavailable receipts retain identifiers without a retry or dismissal", async () => {
    const record = retained(); journal().retain(record); const api = operations();
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await ready();
    button("Inspect service receipt").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("An absent or expired receipt does not prove that nothing happened."));
    expect(hasStop()).toBe(false); expect(journal().read()).toEqual([record]);
    api.inspectMetadataOperation.mockRejectedValue(new Error("unavailable")); button("Inspect service receipt").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("The operation identifier is still retained."));
    expect(hasStop()).toBe(false); expect(journal().read()).toEqual([record]); expect(api.rename).not.toHaveBeenCalled();
  });
  test("late confirmation after sign-out cannot disclose the returned subject or close tracking", async () => {
    const record = retained("create"); journal().retain(record); const api = operations();
    const pending = deferred<ManagedMetadataInspection>(); api.inspectMetadataOperation.mockReturnValue(pending.promise);
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await ready();
    button("Inspect service receipt").click(); button("Sign out").click();
    await vi.waitFor(() => expect(button("Sign in")).toBeTruthy());
    pending.resolve(confirmed("create")); await new Promise(resolve => setTimeout(resolve, 20));
    expect(hasStop()).toBe(false); expect(document.body.textContent).not.toContain("service recorded");
    expect(journal().read()).toEqual([record]);
  });
  test("late confirmation after authority replacement cannot become a new owner's proof", async () => {
    const record = retained(); journal().retain(record); const api = operations();
    const pending = deferred<ManagedMetadataInspection>(); api.inspectMetadataOperation.mockReturnValue(pending.promise);
    const [active, setActive] = createSignal<ManagedConversationOperations | undefined>(api);
    mount(() => <ManagedConversationWorkspace context={context} operations={active()} />); await ready();
    button("Inspect service receipt").click(); setActive(undefined); pending.resolve(confirmed());
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(hasStop()).toBe(false); expect(journal().read()).toEqual([record]);
  });
  test("a receipt cannot discard a different record placed under the same browser key", async () => {
    const record = retained(); journal().retain(record); const api = operations(); api.inspectMetadataOperation.mockResolvedValue(confirmed());
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await ready();
    button("Inspect service receipt").click(); await vi.waitFor(() => expect(hasStop()).toBe(true));
    const key = Object.keys(localStorage).find(key => key.endsWith(turnId))!;
    const replacement = { ...record, action: "archive" as const }; localStorage.setItem(key, JSON.stringify(replacement));
    button("Stop tracking this operation").click();
    expect(journal().read()).toEqual([replacement]); expect(api.archive).not.toHaveBeenCalled();
  });
});
