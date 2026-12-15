// @vitest-environment jsdom

import { createHmac, webcrypto } from "node:crypto";
import { afterEach, describe, expect, test, vi } from "vitest";
import {
  createTrustedShellSession,
  type TrustedShellSession,
} from "../governance/authority/trustedShellSession";

const SOURCE = "fixture.static_mcp";
const CONNECTION = `conn_${"a".repeat(32)}`;
const REQUIREMENT = "11111111-1111-4111-8111-111111111111";
const TARGET = { sourceId: SOURCE, connectionId: CONNECTION };
const ROOT = `/api/v1/agent-tool-remote-sources/${SOURCE}/catalog-authority`;
const KEYS = Buffer.alloc(32, 107);
const SESSIONS: TrustedShellSession[] = [];
const NOW = "2026-09-08T12:00:00Z";

afterEach(() => {
  SESSIONS.splice(0).forEach((session) => session.invalidate());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function wire(overrides: Record<string, unknown> = {}) {
  const rendering =
    '{\n  "disclosure": "Synthetic exact recipient review",\n  "endpoint": "https://mcp.example/endpoint"\n}';
  // Frozen Core canonical-JSON vector: control characters use Unicode escapes.
  const digest =
    "19ea9d63fde47942459a55e734e382c2b69bf8d7de96e3464c46018541d2d646";
  return {
    authority_requirement_id: REQUIREMENT,
    source_id: SOURCE,
    connection_id: CONNECTION,
    client_id: "fixture.gateway",
    endpoint: "https://mcp.example/endpoint",
    authentication_class: "static_bearer",
    selection_revision: 1,
    grant_revision: null,
    grant_status: "missing",
    caller_plugin_id: "ai.branespace.core.remote_tool_catalog_caller",
    capability_name: "mcp.catalog.read",
    risk_class: "high",
    authority_scope_schema_id: "mcp.catalog.read.authority_scope.v1",
    authority_scope_digest: `sha256:${"a".repeat(64)}`,
    provider_id: "fixture.gateway.catalog",
    provider_plugin_id: "fixture.gateway",
    network_policy_class: "strict",
    data_egress_class: "remote",
    expires_in_seconds: 60,
    recipient_review: {
      schema_id: "agent.tool.static_mcp_recipient_review.v1",
      schema_version: 1,
      authority_requirement_id: REQUIREMENT,
      acceptance_digest: `sha256:${"b".repeat(64)}`,
      canonical_request_digest: `sha256:${"c".repeat(64)}`,
      trusted_rendering_digest: `sha256:${digest}`,
      fingerprint: digest.slice(0, 16),
      issued_at: NOW,
      expires_at: "2026-09-08T12:01:00Z",
      rendering,
    },
    ...overrides,
  };
}

async function fixture(response = wire()) {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
  vi.stubGlobal("crypto", webcrypto);
  const fetchImpl = vi.fn<typeof fetch>().mockImplementation(
    async (_input, options) =>
      new Response(
        JSON.stringify(
          options?.method === "PUT"
            ? {
                authority_requirement_id: REQUIREMENT,
                source_id: SOURCE,
                connection_id: CONNECTION,
                action: "authorize",
                duplicate: false,
              }
            : response,
        ),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
  );
  const key = await crypto.subtle.importKey(
    "raw",
    KEYS,
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const session = createTrustedShellSession(
    "synthetic-command-token",
    {
      presenterSessionId: "22222222-2222-4222-8222-222222222222",
      actorId: "local.node.operator",
      authorityScope: "app_home:/tmp/static-mcp-fixture",
      shellOrigin: "http://127.0.0.1:8766",
      issuedAt: "2026-09-08T11:59:00Z",
      expiresAt: "2026-09-08T12:10:00Z",
    },
    key,
    {
      apiBase: "http://127.0.0.1:8765",
      fetchImpl,
      runtimeGenerationId: "33333333-3333-4333-8333-333333333333",
    },
  );
  SESSIONS.push(session);
  const review = await session.commands.reviewRemoteCatalogAccess(TARGET);
  const command = {
    ...TARGET,
    requirementId: REQUIREMENT,
    expectedSelectionRevision: 1,
    expectedGrantRevision: null,
    idempotencyKey: "explicit-attempt",
    recipientReview: review.recipientReview,
  };
  return { session, fetchImpl, review, command };
}

describe("private static-MCP recipient consent", () => {
  test("a valid static recipient review is never eligible for gateway renewal", async () => {
    const { session, fetchImpl } = await fixture();
    const renewal = wire({ selection_revision: 2 });
    fetchImpl.mockResolvedValueOnce(Response.json({
      schema_id: "agent.tool.remote_client_options.v1", remote_client_options_snapshot_id: REQUIREMENT,
      source_id: SOURCE, connection_id: CONNECTION, source_public_name: "Static gateway", authentication_class: "static_bearer",
      options: [{ option_id: REQUIREMENT, client_id: renewal.client_id, public_name: "Static", provider_plugin_id: renewal.provider_plugin_id }],
      selection_revision: 1, expires_in_seconds: 60, renewal,
    }));
    await expect(session.commands.listRemoteClientOptions({ ...TARGET, includeGatewayRenewal: true })).rejects.toThrow("Remote tool response is invalid.");
    expect(new Headers(fetchImpl.mock.calls[1]![1]!.headers).get("Prefer")).toBe("include-gateway-renewal");
  });

  test("an explicit retry after an uncertain response resends the identical signed command without signing again", async () => {
    const f = await fixture();
    const sign = vi.spyOn(crypto.subtle, "sign");
    f.fetchImpl.mockResolvedValueOnce(
      new Response("{}", {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    await expect(
      f.session.commands.authorizeRemoteCatalog(f.command),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    const original = f.fetchImpl.mock.calls[1]![1]!.body;
    await expect(
      f.session.commands.authorizeRemoteCatalog({
        ...f.command,
        idempotencyKey: "changed-attempt",
      }),
    ).rejects.toMatchObject({ outcome: "refused" });
    expect(f.fetchImpl).toHaveBeenCalledTimes(2);
    f.fetchImpl.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          authority_requirement_id: REQUIREMENT,
          source_id: SOURCE,
          connection_id: CONNECTION,
          action: "authorize",
          duplicate: true,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    vi.setSystemTime("2026-09-08T12:01:01Z");
    await expect(
      f.session.commands.authorizeRemoteCatalog(f.command),
    ).resolves.toMatchObject({ duplicate: true });
    expect(f.fetchImpl.mock.calls[2]![1]!.body).toBe(original);
    expect(sign).toHaveBeenCalledTimes(1);
  });

  test("signs the exact displayed review with a separate Core-compatible HMAC domain", async () => {
    const f = await fixture();
    expect(f.fetchImpl).toHaveBeenCalledTimes(1);
    expect(Object.isFrozen(f.review.recipientReview)).toBe(true);
    await f.session.commands.authorizeRemoteCatalog(f.command);
    const [url, request] = f.fetchImpl.mock.calls[1]!;
    expect(url).toBe(`http://127.0.0.1:8765${ROOT}`);
    const body = JSON.parse(request!.body as string);
    const { mac, ...unsigned } = body.presenter_proof;
    const schema = "agent.tool.web_shell_static_mcp_recipient_proof.v1";
    const canonical = JSON.stringify(unsigned, Object.keys(unsigned).sort());
    expect(mac).toBe(
      `hmac-sha256:${createHmac("sha256", KEYS).update(`${schema}\0${canonical}`).digest("hex")}`,
    );
    expect(unsigned).toMatchObject({
      schema_id: schema,
      target_kind: "static_mcp_recipient",
      decision: "accept",
      authority_requirement_id: REQUIREMENT,
      canonical_request_digest:
        f.review.recipientReview!.canonical_request_digest,
    });
    expect(Object.keys(body).sort()).toEqual([
      "authority_requirement_id",
      "connection_id",
      "expected_grant_revision",
      "expected_selection_revision",
      "idempotency_key",
      "presenter_proof",
    ]);
    await expect(
      f.session.commands.authorizeRemoteCatalog(f.command),
    ).rejects.toMatchObject({ outcome: "refused" });
    expect(f.fetchImpl).toHaveBeenCalledTimes(2);
  });

  test("network loss retires the original presenter and prevents a retained-command retry", async () => {
    const f = await fixture();
    f.fetchImpl.mockRejectedValueOnce(new Error("synthetic transport loss"));
    await expect(
      f.session.commands.authorizeRemoteCatalog(f.command),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    expect(f.session.isActive()).toBe(false);
    expect(f.fetchImpl).toHaveBeenCalledTimes(3);
    const [probeUrl, probeOptions] = f.fetchImpl.mock.calls[2]!;
    expect(String(probeUrl)).toMatch(/\/api\/v1\/status$/);
    expect(probeOptions?.method ?? "GET").toBe("GET");
    expect(new Headers(probeOptions?.headers).has("Authorization")).toBe(false);
    await expect(
      f.session.commands.authorizeRemoteCatalog(f.command),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    expect(f.fetchImpl).toHaveBeenCalledTimes(3);
  });

  test("refuses a copied, foreign or changed review before sending", async () => {
    const f = await fixture();
    for (const change of [
      { recipientReview: { ...f.review.recipientReview! } },
      { recipientReview: undefined },
      { expectedSelectionRevision: 2 },
      { connectionId: `conn_${"b".repeat(32)}` },
    ])
      await expect(
        f.session.commands.authorizeRemoteCatalog({ ...f.command, ...change }),
      ).rejects.toMatchObject({ outcome: "refused" });
    expect(f.fetchImpl).toHaveBeenCalledTimes(1);
    await f.session.commands.authorizeRemoteCatalog(f.command);
    expect(f.fetchImpl).toHaveBeenCalledTimes(2);
  });

  test("checks the rendering digest before using the private key", async () => {
    const response = wire();
    response.recipient_review.rendering += " changed";
    const f = await fixture(response);
    const spy = vi.spyOn(crypto.subtle, "sign");
    await expect(
      f.session.commands.authorizeRemoteCatalog(f.command),
    ).rejects.toMatchObject({ outcome: "refused" });
    expect(spy).not.toHaveBeenCalled();
    expect(f.fetchImpl).toHaveBeenCalledTimes(1);
  });

  test("a late signature after presenter invalidation cannot send a command", async () => {
    const f = await fixture();
    const sign = crypto.subtle.sign.bind(crypto.subtle);
    vi.spyOn(crypto.subtle, "sign").mockImplementationOnce(async (...args) => {
      const signed = await sign(...args);
      f.session.invalidate();
      return signed;
    });
    await expect(
      f.session.commands.authorizeRemoteCatalog(f.command),
    ).rejects.toMatchObject({ outcome: "refused" });
    expect(f.fetchImpl).toHaveBeenCalledTimes(1);
  });

  test("expiry and explicit view cancellation prevent signing or sending", async () => {
    const f = await fixture();
    const controller = new AbortController();
    controller.abort();
    await expect(
      f.session.commands.authorizeRemoteCatalog({
        ...f.command,
        signal: controller.signal,
      }),
    ).rejects.toMatchObject({ outcome: "refused" });
    vi.setSystemTime("2026-09-08T12:01:01Z");
    await expect(
      f.session.commands.authorizeRemoteCatalog(f.command),
    ).rejects.toMatchObject({ outcome: "refused" });
    expect(f.fetchImpl).toHaveBeenCalledTimes(1);
  });

  test.each([undefined, null])(
    "a bearer review requires its closed recipient target (%s)",
    async (recipient_review) => {
      await expect(fixture(wire({ recipient_review }))).rejects.toThrow();
    },
  );
});
