import { afterEach, expect, test, vi } from "vitest";
import { render } from "solid-js/web";
import { createSignal } from "solid-js";
import { RememberedToolConsents } from "./RememberedToolConsents";
import type { RememberedToolConsent, RememberedToolConsentOperations } from "../../contracts/functionTools/functionToolGrants";
const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach(dispose => dispose());
  document.body.replaceChildren();
  vi.useRealTimers();
});

const consent: RememberedToolConsent = {
  consentId: "consent", profileId: "preset_" + "a".repeat(32), conversationId: null,
  revision: 1, state: "active", scope: "profile", toolName: "update_record", sourceId: "CRM",
};
function fixture() {
  const operations = {
    listRememberedToolConsents: vi.fn<RememberedToolConsentOperations["listRememberedToolConsents"]>()
      .mockResolvedValue({ approvals: [consent], nextCursor: null }),
    revokeRememberedToolConsent: vi.fn<RememberedToolConsentOperations["revokeRememberedToolConsent"]>()
      .mockResolvedValue({ ...consent, revision: 2, state: "revoked" }),
  };
  const [current, setOperations] = createSignal<RememberedToolConsentOperations | undefined>(operations);
  const [profile, setProfile] = createSignal(consent.profileId);
  const busy = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(render(() => <RememberedToolConsents profileId={profile()} operations={current()} onBusyChange={busy} />, host));
  const button = (label: string) => [...host.querySelectorAll("button")].find((item) => item.textContent === label)!;
  return { operations, setOperations, setProfile, busy, host, button };
}

test.each(["update_record", 'All 2 selected tools ("list_records", "update_record")'])("lists and revokes one conversation approval for %s", async toolName => {
  const { operations, host, button } = fixture();
  const remembered = { ...consent, toolName, scope: "conversation" as const, conversationId: "conversation" };
  operations.listRememberedToolConsents.mockResolvedValue({ approvals: [remembered], nextCursor: null });
  operations.revokeRememberedToolConsent.mockResolvedValue({ ...remembered, revision: 2, state: "revoked" });
  expect(host.querySelector('[aria-label="Remembered tool approvals"]')).not.toBeNull();
  expect(host.textContent).toContain("changes or deletions");
  expect(host.textContent).toContain("all tools in that group");
  expect(host.textContent).toContain("does not undo calls already admitted");
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain("Conversation conversation"));
  expect(operations.revokeRememberedToolConsent).not.toHaveBeenCalled();
  button(`Revoke ${toolName}`).click();
  await vi.waitFor(() => expect(button(`Revoke ${toolName}`).disabled).toBe(true));
  expect(operations.revokeRememberedToolConsent).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    presetId: consent.profileId, consentId: consent.consentId, expectedRevision: 1,
  }));
  await vi.waitFor(() => expect(host.textContent).toContain("revoked"));
});

test.each(["active", "revoked"] as const)("an unconfirmed revocation requires a current read before another action (%s)", async (state) => {
  const { operations, host, button } = fixture();
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain(consent.toolName));
  operations.revokeRememberedToolConsent.mockRejectedValueOnce(new Error("Lost response"));
  button("Revoke update_record").click();
  await vi.waitFor(() => expect(host.textContent).toContain("Revocation could not be confirmed"));
  expect(button("Revoke update_record").disabled).toBe(true);
  button("Revoke update_record").click();
  expect(operations.revokeRememberedToolConsent).toHaveBeenCalledOnce();
  operations.listRememberedToolConsents.mockRejectedValueOnce(new Error("Read unavailable"));
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain("could not be loaded"));
  expect(button("Revoke update_record").disabled).toBe(true);
  operations.listRememberedToolConsents.mockResolvedValue({ approvals: [{ ...consent, state, revision: state === "active" ? 1 : 2 }], nextCursor: null });
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).not.toContain("could not be confirmed"));
  expect(button("Revoke update_record").disabled).toBe(state === "revoked");
  expect(operations.revokeRememberedToolConsent).toHaveBeenCalledOnce();
});

test("refreshing an unrelated page cannot reconcile an unconfirmed revocation", async () => {
  const { operations, host, button } = fixture();
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain(consent.toolName));
  operations.revokeRememberedToolConsent.mockRejectedValueOnce(new Error("Lost response"));
  button("Revoke update_record").click();
  await vi.waitFor(() => expect(host.textContent).toContain("Revocation could not be confirmed"));
  operations.listRememberedToolConsents.mockResolvedValueOnce({ approvals: [{ ...consent, consentId: "other", toolName: "read_record" }], nextCursor: "other" });
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain("read_record"));
  expect(host.textContent).toContain("Revocation could not be confirmed");
  expect(button("Revoke read_record").disabled).toBe(true);
  button("Show more approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain("update_record"));
  expect(host.textContent).not.toContain("Revocation could not be confirmed");
  expect(button("Revoke update_record").disabled).toBe(false);
  expect(operations.listRememberedToolConsents).toHaveBeenLastCalledWith(expect.objectContaining({ afterId: "other" }));
  expect(operations.revokeRememberedToolConsent).toHaveBeenCalledOnce();
});

test("bounds lost reads and revocations without retrying or reporting a revoked state", async () => {
  vi.useFakeTimers();
  const { operations, host, button, busy } = fixture();
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain(consent.toolName));
  operations.revokeRememberedToolConsent.mockReturnValueOnce(new Promise(() => {}));
  button("Revoke update_record").click();
  expect(busy).toHaveBeenLastCalledWith(true);
  await vi.advanceTimersByTimeAsync(15_000);
  expect(operations.revokeRememberedToolConsent.mock.calls[0]![0].signal?.aborted).toBe(true);
  expect(busy).toHaveBeenLastCalledWith(false);
  expect(host.textContent).toContain("Revocation could not be confirmed");
  expect(button("Revoke update_record").disabled).toBe(true);
  operations.listRememberedToolConsents.mockReturnValueOnce(new Promise(() => {}));
  button("Refresh remembered approvals").click();
  await vi.advanceTimersByTimeAsync(8_000);
  expect(operations.listRememberedToolConsents.mock.lastCall![0].signal?.aborted).toBe(true);
  expect(button("Refresh remembered approvals").disabled).toBe(false);
  expect(button("Revoke update_record").disabled).toBe(true);
  expect(host.textContent).toContain("could not be loaded");
  expect(operations.revokeRememberedToolConsent).toHaveBeenCalledOnce();
});

test.each(["authority", "profile"])("ignores a late read after %s changes and accepts a fresh read", async (change) => {
  const { operations, host, button, setOperations, setProfile } = fixture();
  let finish!: (page: { approvals: readonly RememberedToolConsent[]; nextCursor: string | null }) => void;
  operations.listRememberedToolConsents.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  button("Refresh remembered approvals").click();
  if (change === "authority") setOperations(undefined);
  else setProfile("preset_" + "b".repeat(32));
  expect(operations.listRememberedToolConsents.mock.calls[0]![0].signal?.aborted).toBe(true);
  finish({ approvals: [consent], nextCursor: null });
  await Promise.resolve(); await Promise.resolve();
  expect(host.textContent).not.toContain(consent.toolName);
  if (change === "authority") setOperations({ ...operations });
  else setProfile(consent.profileId);
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain(consent.toolName));
  expect(operations.revokeRememberedToolConsent).not.toHaveBeenCalled();
});

test("authority loss preserves unconfirmed revocation until the affected saved approval is read again", async () => {
  const { operations, host, button, busy, setOperations } = fixture();
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain(consent.toolName));
  let finish!: (record: RememberedToolConsent) => void;
  operations.revokeRememberedToolConsent.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  button("Revoke update_record").click();
  setOperations(undefined);
  expect(operations.revokeRememberedToolConsent.mock.calls[0]![0].signal?.aborted).toBe(true);
  expect(busy).toHaveBeenLastCalledWith(false);
  finish({ ...consent, revision: 2, state: "revoked" });
  await Promise.resolve(); await Promise.resolve();
  expect(host.textContent).toContain("Revocation could not be confirmed");
  expect(host.textContent).not.toContain(consent.toolName);
  setOperations({ ...operations });
  expect(host.textContent).toContain("Revocation could not be confirmed");
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain(consent.toolName));
  expect(host.textContent).not.toContain("Revocation could not be confirmed");
  expect(button("Revoke update_record").disabled).toBe(false);
  expect(operations.revokeRememberedToolConsent).toHaveBeenCalledOnce();
});
test("lists both scopes and revokes only the selected consent", async () => {
  const profile = "preset_" + "a".repeat(32);
  const row = {
    consentId: "consent",
    profileId: profile,
    conversationId: "conversation",
    revision: 1,
    state: "active" as const,
    scope: "conversation" as const,
    toolName: "update_record",
    sourceId: "CRM"
  };
  const operations = {
    listRememberedToolConsents: vi.fn().mockResolvedValue({
      approvals: [row, {
        ...row,
        consentId: "other",
        scope: "profile",
        conversationId: null,
        toolName: "read_record"
      }],
      nextCursor: null
    }),
    revokeRememberedToolConsent: vi.fn().mockResolvedValue({
      ...row,
      revision: 2,
      state: "revoked"
    })
  };
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(render(() => <RememberedToolConsents profileId={profile} operations={operations} />, host));
  const button = (text: string) => [...host.querySelectorAll("button")].find(item => item.textContent === text)!;
  button("Refresh remembered approvals").click();
  await vi.waitFor(() => expect(host.textContent).toContain("update_record"));
  expect(host.textContent).toContain("Conversation conversation");
  expect(host.textContent).toContain("This Profile");
  button("Revoke update_record").click();
  expect(operations.revokeRememberedToolConsent).toHaveBeenCalledWith(expect.objectContaining({
    presetId: profile,
    consentId: "consent",
    expectedRevision: 1
  }));
  await vi.waitFor(() => expect(button("Revoke update_record").disabled).toBe(true));
  expect(operations.revokeRememberedToolConsent).toHaveBeenCalledTimes(1);
});
