import { describe, expect, test, vi } from "vitest";
import { createOAuthConnectionOperations, parseOAuthAuthorization } from "./oauthConnectionClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type { WebShellPresenterSessionMetadata } from "../../contracts/authority/shellAuthority";
import { parseOAuthSetup } from "./oauthSetupResponses";

const CONNECTION = `conn_${"a".repeat(32)}`;
const absent = () => ({
  schema_version: 1, connection_id: CONNECTION, authorization_id: null, lifecycle_state: "absent",
  authorization_revision: 0, lease_generation: 0, operation_id: null, operation_stage: null,
  operation_deadline_epoch_ms: null, outcome: null, disconnect_pending: false,
  generation: null, credential_revision: null, expires_at_epoch_ms: null, refresh_available: false,
});

describe("OAuth connection status bridge", () => {
  test("sends explicit plugin and typed consumers with no invented source revision", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const post = vi.fn().mockResolvedValue({
      schema_version: 1, connection_id: CONNECTION, request_id: null,
      step: "idle", options: null, review: null, registrations: null,
    });
    const operations = createOAuthConnectionOperations({ post } as unknown as TrustedRouteClient, {
      current: () => ({ metadata: { presenterSessionId: id } as WebShellPresenterSessionMetadata, generation: id }),
      sign: vi.fn(),
    });
    for (const consumerClass of ["remote_mcp", "typed_capability"] as const) {
      await operations.prepareOAuthSetup({
        connectionId: CONNECTION, sourceId: "fixture.provider", expectedSourceRevision: null,
        replaceExisting: false, consumerClass,
      });
      expect(post).toHaveBeenLastCalledWith(`/api/v1/connections/${CONNECTION}/oauth/prepare`, {
        body: { presenter: { presenter_session_id: id, host_generation_id: id },
          source_id: "fixture.provider", expected_source_revision: null,
          consumer_class: consumerClass, replace_existing: false },
        signal: undefined, maxResponseBytes: 262_144,
      });
    }
    expect(() => operations.prepareOAuthSetup({
      connectionId: CONNECTION, sourceId: "fixture.provider", expectedSourceRevision: 1,
      consumerClass: "typed_capability", replaceExisting: false,
    })).toThrow();
    expect(post).toHaveBeenCalledTimes(2);
  });

  test("parses missing registration as a diagnostic without a request or effect", () => {
    const raw = {
      schema_version: 1, connection_id: CONNECTION, request_id: null,
      step: "registration_required", options: null, review: null, registrations: null,
    };
    expect(parseOAuthSetup(raw, CONNECTION).step).toBe("registration_required");
    expect(() => parseOAuthSetup({ ...raw, request_id: "11111111-1111-4111-8111-111111111111" }, CONNECTION)).toThrow();
  });

  test("parses bounded client options and rejects cross-phase or unexpected registration data", () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const raw = {
      schema_version: 1, connection_id: CONNECTION, request_id: id, step: "registration",
      options: null, review: null, registrations: {
        expires_at_epoch_ms: Date.now() + 60_000, items: [{
          option_id: id, registration_id: id, client_id: "public-client",
          issuer: "https://issuer.example", protected_resource: "https://resource.example",
        }],
      },
    };
    expect(parseOAuthSetup(raw, CONNECTION).registrationOptions?.items[0].clientId).toBe("public-client");
    for (const value of [
      { ...raw, step: "options" },
      { ...raw, registrations: null },
      { ...raw, registrations: { ...raw.registrations, items: [] } },
      { ...raw, registrations: { ...raw.registrations, items: [
        { ...raw.registrations.items[0], client_secret: "synthetic-forbidden" },
      ] } },
      { ...raw, registrations: { ...raw.registrations, items: [raw.registrations.items[0], raw.registrations.items[0]] } },
    ]) expect(() => parseOAuthSetup(value, CONNECTION)).toThrow();
  });

  test("reads only the exact bounded local connection route", async () => {
    const get = vi.fn().mockResolvedValue(absent());
    const operations = createOAuthConnectionOperations({ get } as unknown as TrustedRouteClient);
    const result = await operations.inspectOAuthAuthorization({ connectionId: CONNECTION });
    expect(result.lifecycleState).toBe("absent");
    expect(get).toHaveBeenCalledWith(`/api/v1/connections/${CONNECTION}/oauth`, {
      signal: undefined, maxResponseBytes: 4096,
    });
    await expect(operations.inspectOAuthAuthorization({ connectionId: "https://external.example" })).rejects.toThrow();
    expect(get).toHaveBeenCalledTimes(1);
  });

  test("rejects foreign identities, credential fields and incoherent lifecycle metadata", () => {
    for (const value of [
      { ...absent(), connection_id: `conn_${"b".repeat(32)}` },
      { ...absent(), token: "must-never-reach-the-view" },
      { ...absent(), refresh_available: true },
      { ...absent(), lifecycle_state: "ready" },
      { ...absent(), lease_generation: Number.MAX_SAFE_INTEGER + 1 },
      { ...absent(), operation_deadline_epoch_ms: Date.now() },
    ]) expect(() => parseOAuthAuthorization(value, CONNECTION)).toThrow();
  });
});
