// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { PRESET_ID, UUID } from "../../../../test-support/functionTools";
import { createRememberedToolConsentOperations } from "./rememberedToolConsentClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";

const consent = {
  consent_id: UUID("1"), profile_id: PRESET_ID, conversation_id: null,
  revision: 1, state: "active", scope: "profile", tool_name: "lookup",
  source_id: UUID("2"), provider_plugin_id: "fixture.gateway",
  connection_binding_digest: `sha256:${"a".repeat(64)}`, issued_at: "2026-09-13T00:00:00Z",
};
const page = { profile_id: PRESET_ID, approvals: [consent], next_cursor: null };
const revoked = { ...consent, state: "revoked", revision: 2 };

function fixture() {
  const client = { get: vi.fn().mockResolvedValue(page), post: vi.fn().mockResolvedValue(revoked) };
  const presenter = vi.fn(() => UUID("3"));
  const operations = createRememberedToolConsentOperations(client as unknown as TrustedRouteClient, presenter);
  return { client, presenter, operations };
}

describe("remembered approval presenter fence", () => {
  test("reads and revokes typed conversation consent without a connection digest", async () => {
    const { client, operations } = fixture();
    const typed = { ...consent, scope: "conversation", conversation_id: UUID("4"),
      source_id: "fixture.records", connection_binding_digest: null };
    client.get.mockResolvedValue({ ...page, approvals: [typed] });
    client.post.mockResolvedValue({ ...typed, state: "revoked", revision: 2 });
    await expect(operations.listRememberedToolConsents({ presetId: PRESET_ID })).resolves.toMatchObject({
      approvals: [{ scope: "conversation", conversationId: UUID("4"), sourceId: "fixture.records" }],
    });
    expect(client.post).not.toHaveBeenCalled();
    await expect(operations.revokeRememberedToolConsent({ presetId: PRESET_ID, consentId: typed.consent_id, expectedRevision: 1 }))
      .resolves.toMatchObject({ consentId: typed.consent_id, scope: "conversation", state: "revoked" });
    expect(client.post).toHaveBeenCalledOnce();
  });

  test("reads saved approval state and revokes only the explicitly selected record", async () => {
    const { client, operations } = fixture();
    await expect(operations.listRememberedToolConsents({ presetId: PRESET_ID })).resolves.toMatchObject({
      approvals: [{ consentId: consent.consent_id, profileId: PRESET_ID, state: "active" }], nextCursor: null,
    });
    await expect(operations.revokeRememberedToolConsent({ presetId: PRESET_ID, consentId: consent.consent_id, expectedRevision: 1 }))
      .resolves.toMatchObject({ consentId: consent.consent_id, profileId: PRESET_ID, state: "revoked", revision: 2 });
    expect(client.post).toHaveBeenCalledExactlyOnceWith(`/api/v1/agent-tools/remembered-approvals/${consent.consent_id}/revoke`, expect.objectContaining({
      headers: { "Branespace-Presenter-Session-Id": UUID("3") },
      body: { profile_id: PRESET_ID, expected_revision: 1 },
    }));
  });

  test.each([
    ["read", "changed"], ["read", "unavailable"],
    ["revoke", "changed"], ["revoke", "unavailable"],
  ])("rejects the late %s result when its presenter is %s, without replay", async (operation, state) => {
    const { client, presenter, operations } = fixture();
    const request = operation === "read" ? client.get : client.post;
    let finish!: (value: unknown) => void;
    request.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const pending = operation === "read"
      ? operations.listRememberedToolConsents({ presetId: PRESET_ID })
      : operations.revokeRememberedToolConsent({ presetId: PRESET_ID, consentId: consent.consent_id, expectedRevision: 1 });
    const rejected = expect(pending).rejects.toThrow();
    if (state === "changed") presenter.mockReturnValue(UUID("4"));
    else presenter.mockImplementation(() => { throw new Error("Presenter unavailable"); });
    finish(operation === "read" ? page : revoked);
    await rejected;
    expect(request).toHaveBeenCalledOnce();
    expect(request.mock.calls[0]![1].headers).toEqual({ "Branespace-Presenter-Session-Id": UUID("3") });
  });
});
