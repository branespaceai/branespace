import { describe, expect, test, vi } from "vitest";
import { GRANT_REVIEW } from "../../../../test-support/functionToolGrants";
import {
  CONNECTION, DIGEST, PRESET_ID, REVISION, SOURCE, TOOL_OPTIONS, UUID, fixtureProfile, wire,
} from "../../../../test-support/functionTools";
import type { FunctionToolGrantRequirement } from "../../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfile } from "../../../contracts/functionTools/functionTools";
import { createFunctionToolGrantOperations } from "./functionToolGrantClient";
import { createFunctionToolConversationHost, type FunctionToolRunAuthority } from "../execution/functionToolRunClient";
import type { TrustedRouteClient, TrustedRoutePostOptions } from "../../transport/trustedRouteClient";

type Authentication = "none" | "static_bearer" | "oauth_bearer";
const profilePath = `/api/v1/agent-run-sequential-function-tool-composition-presets/${PRESET_ID}`;
const query = { presetId: PRESET_ID, expectedRevision: REVISION, computerAllowance: 16, delegationLifetimeSeconds: 1800 };
const fixtureConnection = `conn_${"c".repeat(32)}`;

function fixture(authentication: Authentication, sourceId = SOURCE, mode: "mixed" | "typed" | "native" = "mixed") {
  const local = { ...TOOL_OPTIONS[0]!, ordinal: 1 };
  const oauth = { ...local, bindingId: UUID("5"), selectionKey: `sha256:${"5".repeat(64)}`,
    sourceId: "fixture.documents.read", projectionId: "fixture.documents.read.selected",
    connectionId: fixtureConnection, dataEgressClass: "external_provider" as const, ordinal: 2 };
  const remote = { ...TOOL_OPTIONS[1]!, sourceId, catalogOperationId: null, ordinal: 3 };
  const profile: FunctionToolProfile = fixtureProfile({
    functionToolBindings: mode === "native" ? [] : mode === "typed" ? [local, oauth] : [local, oauth, remote],
    imageGenerationProviderId: "fixture.image", imageGenerationProviderPluginId: "fixture.native", imageGenerationModelId: "image",
    webSearchProviderId: "fixture.search", webSearchProviderPluginId: "fixture.native", webSearchModelId: "search",
    memoryMode: "bound", memoryPluginId: "fixture.memory", memoryRecallProviderId: "fixture.memory.recall",
    memoryObserveProviderId: "fixture.memory.observe", memoryScopeId: "fixture.memory.scope",
  });
  const requirements: FunctionToolGrantRequirement[] = [...GRANT_REVIEW.requirements.slice(0, 2)];
  for (const binding of profile.functionToolBindings) {
    const typed = binding.sourceClass === "typed_capability";
    const auth = typed ? binding.connectionId === null ? "none" : "oauth_bearer" : authentication;
    for (const base of GRANT_REVIEW.requirements.slice(2)) {
      const leaf = base.role === "leaf_effect";
      requirements.push({ ...base, requirementId: UUID((requirements.length + 1).toString(16)),
        toolBindingId: binding.bindingId, effectClass: typed ? "read_only" : "unclassified_external",
        destination: typed ? binding.sourceId : "https://mcp.example.test/tools", authenticationClass: auth,
        dataEgressClass: typed && auth === "none" ? "none" : "external_provider",
        operationApprovalClass: typed ? "run_delegated" : "per_operation",
        grant: typed && leaf ? { ...base.grant, capabilityName: "document.read", riskClass: "low",
          authorityScopeSchemaId: "agent.tool.read.authority_scope.v1" } : base.grant,
      });
    }
  }
  const nativeRoles = [
    ["native_image_generation", "image.generate", "image.generate.authority_scope.v2", "image_generation"],
    ["native_web_search", "web.search", "web.search.authority_scope.v1", "web_search"],
    ["memory_retention", "model.infer", "model.infer.authority_scope.v1", "memory_retention"],
    ["memory_embedding", "model.embed", "model.embed.authority_scope.v1", "memory_embedding"],
  ] as const;
  for (const [role, capabilityName, authorityScopeSchemaId, effectClass] of nativeRoles) {
    const base = GRANT_REVIEW.requirements[0]!;
    requirements.push({ ...base, requirementId: UUID((requirements.length + 1).toString(16)), role, effectClass,
      destination: `fixture.${role}`, dataEgressClass: "external_provider",
      grant: { ...base.grant, capabilityName, authorityScopeSchemaId, riskClass: "high",
        callerPluginId: role.startsWith("memory_") ? "fixture.memory" : base.grant.callerPluginId },
    });
  }
  const review = { ...GRANT_REVIEW, requirements: requirements.map((item, index) => ({ ...item,
    grantStatus: index % 3 === 0 ? "active" as const : index % 3 === 1 ? "revoked" as const : "missing" as const,
    grantRevision: index % 3 === 2 ? null : 7,
  })) };
  const operation = (connectionId: string, expiresAt = Date.now() - 1) => ({
    operation_id: UUID("9"), source_id: sourceId, connection_id: connectionId,
    status: "observed", dispatch_status: "started", diagnostic_code: null,
    expires_at_epoch_ms: expiresAt, duplicate: false, catalog_available: false,
  });
  const access = (connectionId: string) => ({
    source_id: sourceId, connection_id: connectionId, authority_requirement_id: UUID("a"), client_id: "fixture.gateway",
    endpoint: "https://mcp.example.test/tools", authentication_class: authentication, selection_revision: 7,
    grant_revision: 11, grant_status: "active", caller_plugin_id: "ai.branespace.core.remote_tool_catalog_caller",
    capability_name: "mcp.catalog.read", risk_class: "high", authority_scope_schema_id: "mcp.catalog.read.authority_scope.v1",
    authority_scope_digest: DIGEST, provider_id: "fixture.provider.catalog", provider_plugin_id: "fixture.provider",
    network_policy_class: "public_only", data_egress_class: "catalog_only", expires_in_seconds: 60,
    ...(authentication === "static_bearer" ? { recipient_review: {
      schema_id: "agent.tool.static_mcp_recipient_review.v1", schema_version: 1, authority_requirement_id: UUID("a"),
      acceptance_digest: DIGEST, canonical_request_digest: DIGEST, trusted_rendering_digest: DIGEST,
      fingerprint: DIGEST.slice(7, 23), rendering: "The exact recipient receives the credential.",
      issued_at: new Date(Math.floor(Date.now() / 1000) * 1000).toISOString().replace(".000Z", "Z"),
      expires_at: new Date(Math.floor(Date.now() / 1000) * 1000 + 60_000).toISOString().replace(".000Z", "Z"),
    } } : {}),
  });
  const client = {
    get: vi.fn(async (path: string) => {
      if (path === profilePath) return wire(profile);
      if (path.startsWith(`${profilePath}/grant-requirements?`)) return wire(review);
      const connectionId = new URL(path, "http://fixture.test").searchParams.get("connection_id")!;
      if (path.includes("/catalog-authority?")) return access(connectionId);
      if (path.includes("/catalog-operations?"))
        return { source_id: sourceId, connection_id: connectionId, operation: operation(connectionId) };
      throw new Error("Unexpected route");
    }),
    post: vi.fn(async (_path: string, options: TrustedRoutePostOptions) =>
      operation((options.body as { connection_id: string }).connection_id, Date.now() + 300_000)),
    put: vi.fn(), delete: vi.fn(),
  };
  const trusted = client as unknown as TrustedRouteClient;
  const grants = createFunctionToolGrantOperations(trusted, () => GRANT_REVIEW.presenterSessionId);
  const authority: FunctionToolRunAuthority = {
    current: () => ({ generation: UUID("e"), metadata: {
      presenterSessionId: GRANT_REVIEW.presenterSessionId, actorId: "local.node.operator", authorityScope: "fixture.scope",
      shellOrigin: "http://fixture.test", issuedAt: "2026-09-13T00:00:00Z", expiresAt: "2026-09-14T00:00:00Z",
    } }),
    signInitial: vi.fn(), deriveKey: vi.fn(),
  };
  const host = createFunctionToolConversationHost(trusted, authority, grants);
  const conversation = host.bindView({ moduleId: "agentic", viewId: "fixture" });
  return { profile, review, client, grants, conversation, host, authority };
}

describe("permission refresh through all supported tool families", () => {
  test.each([
    ["none", SOURCE], ["static_bearer", SOURCE], ["oauth_bearer", SOURCE],
    ["none", "fixture.contributed.mcp"], ["static_bearer", "fixture.contributed.mcp"], ["oauth_bearer", "fixture.contributed.mcp"],
  ] as const)("%s MCP source %s preserves typed, native, Memory and computer permissions", async (auth, source) => {
    const { client, conversation, review, authority } = fixture(auth, source);
    await conversation.refreshFunctionToolCatalogs(query);
    await expect(conversation.inspectFunctionToolGrants(query)).resolves.toEqual(review);
    expect(client.post).toHaveBeenCalledTimes(1);
    expect(client.post).toHaveBeenCalledWith(`/api/v1/agent-tool-remote-sources/${source}/catalog-operations`,
      expect.objectContaining({ body: expect.objectContaining({ connection_id: CONNECTION, expected_grant_revision: 11 }) }));
    expect(client.get.mock.calls.filter(([path]) => path.includes("agent-tool-remote-sources"))).toHaveLength(2);
    expect(client.put).not.toHaveBeenCalled(); expect(client.delete).not.toHaveBeenCalled();
    expect(authority.signInitial).not.toHaveBeenCalled(); expect(authority.deriveKey).not.toHaveBeenCalled();
  });

  test.each(["typed", "native"] as const)("%s-only selections refresh permissions without MCP discovery or authorization", async (mode) => {
    const { client, grants, review } = fixture("oauth_bearer", SOURCE, mode);
    await grants.refreshFunctionToolCatalogs(query);
    await expect(grants.inspectFunctionToolGrants(query)).resolves.toEqual(review);
    expect(client.get.mock.calls.every(([path]) => path.startsWith(profilePath))).toBe(true);
    expect(client.post).not.toHaveBeenCalled(); expect(client.put).not.toHaveBeenCalled(); expect(client.delete).not.toHaveBeenCalled();
  });

  test("a contributed MCP source refreshes each saved account separately", async () => {
    const { client, grants, profile } = fixture("oauth_bearer", "fixture.contributed.mcp");
    const remote = profile.functionToolBindings[2]!;
    const secondConnection = `conn_${"d".repeat(32)}`;
    const originalGet = client.get.getMockImplementation()!;
    client.get.mockImplementation((path) => path === profilePath ? Promise.resolve(wire({ ...profile,
      functionToolBindings: [...profile.functionToolBindings, { ...remote, ordinal: 4, bindingId: UUID("6"),
        selectionKey: `sha256:${"6".repeat(64)}`, connectionId: secondConnection }],
    })) : originalGet(path));
    await grants.refreshFunctionToolCatalogs(query);
    expect(client.post.mock.calls.map(([, options]) => (options.body as { connection_id: string }).connection_id))
      .toEqual([CONNECTION, secondConnection]);
  });

  test("retired conversation authority cannot start a permission refresh", async () => {
    const { client, conversation, host } = fixture("none");
    host.clear();
    await expect(conversation.refreshFunctionToolCatalogs(query)).rejects.toThrow();
    expect(client.get).not.toHaveBeenCalled(); expect(client.post).not.toHaveBeenCalled();
  });
});
