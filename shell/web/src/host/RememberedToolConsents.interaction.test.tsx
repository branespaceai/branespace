import { afterEach, expect, test, vi } from "vitest";
import { render } from "solid-js/web";
import { RememberedToolConsents } from "./RememberedToolConsents";
const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach(dispose => dispose());
  document.body.replaceChildren();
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
