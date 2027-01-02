// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../transport/apiClient";
import {
  createRelevanceAuthorizationOperations,
  parseRelevanceAuthorizationInspection,
  parseRelevanceMaintenanceAuthorizationInspection,
} from "./relevanceAuthorizationClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const SESSION_ID = "11111111-1111-4111-8111-111111111111";
const TURN_ID = "22222222-2222-4222-8222-222222222222";
const SOURCE_PLUGIN_ID = "ai.example.records";
const SCOPE_DIGEST = `sha256:${"a".repeat(64)}`;

describe("trusted relevance-authorization bridge", () => {
  test("preserves bounded settings review coordinates only for the matching unavailable reason", () => {
    const review = { plugin_id: "example.vector", saved_version: "1.0.0", current_version: "1.1.0" };
    const route = { source_plugin_id: SOURCE_PLUGIN_ID, state: "unavailable",
      reason_code: "relevance.maintenance.settings_release_stale", settings_review: review };
    expect(parseRelevanceMaintenanceAuthorizationInspection({ routes: [route] }).routes[0]?.settingsReview).toEqual({
      pluginId: review.plugin_id, savedVersion: review.saved_version, currentVersion: review.current_version,
    });
    for (const invalid of [
      { ...route, settings_review: undefined },
      { ...route, reason_code: "relevance.maintenance.route_unavailable" },
      { ...route, settings_review: { ...review, settings: {} } },
      { ...route, settings_review: { ...review, plugin_id: "not a plugin id" } },
      { ...route, settings_review: { ...review, current_version: "x".repeat(129) } },
      { ...maintenanceInspection("authorized").routes[0], settings_review: review },
    ]) expect(() => parseRelevanceMaintenanceAuthorizationInspection({ routes: [invalid] })).toThrow();
  });

  test("preserves the exact missing embedding prerequisite and uses its separate confirmed command", async () => {
    const permission = { caller_plugin_id: "example.vector", provider_id: "example.embedding", model_id: "example-model",
      data_egress_class: "local_process", authority_scope_digest: SCOPE_DIGEST, binding_digest: `sha256:${"c".repeat(64)}` };
    const input = { routes: [{ source_plugin_id: SOURCE_PLUGIN_ID, state: "unavailable",
      reason_code: "relevance.maintenance.embedding_permission_needed", embedding_permission: permission }] };
    expect(parseRelevanceMaintenanceAuthorizationInspection(input).routes[0]?.embeddingPermission).toMatchObject({
      callerPluginId: "example.vector", modelId: "example-model", bindingDigest: permission.binding_digest,
    });
    const imageInput = { routes: [{ ...input.routes[0], embedding_permission: { ...permission, includes_images: true } }] };
    expect(parseRelevanceMaintenanceAuthorizationInspection(imageInput).routes[0]?.embeddingPermission?.includesImages).toBe(true);
    expect(() => parseRelevanceMaintenanceAuthorizationInspection({ routes: [{ ...input.routes[0],
      embedding_permission: { ...permission, includes_images: "yes" } }] })).toThrow();
    const response = maintenanceInspection("permission_needed");
    response.routes[0]!.embedding_binding_digest = permission.binding_digest;
    const post = vi.fn().mockResolvedValue(response);
    const api = createRelevanceAuthorizationOperations({ post } as unknown as TrustedRouteClient);
    await api.grantRelevanceEmbeddingAuthorization({ sourcePluginId: SOURCE_PLUGIN_ID, authorityScopeDigest: SCOPE_DIGEST,
      embeddingBindingDigest: permission.binding_digest, authorizeExactScope: true });
    expect(post).toHaveBeenCalledExactlyOnceWith("/api/v1/relevance-federations/embedding-authorizations/grant", {
      body: { source_plugin_id: SOURCE_PLUGIN_ID, authority_scope_digest: SCOPE_DIGEST,
        embedding_binding_digest: permission.binding_digest, authorize_exact_scope: true }, signal: undefined, maxResponseBytes: 524_288,
    });
    expect(() => parseRelevanceMaintenanceAuthorizationInspection({ routes: [{ ...input.routes[0], embedding_permission: undefined }] })).toThrow();
    expect(() => parseRelevanceMaintenanceAuthorizationInspection({ routes: [{ ...input.routes[0], reason_code: "relevance.maintenance.route_unavailable" }] })).toThrow();
  });

  test("reads one bounded, closed route list for the exact focus", async () => {
    const get = vi
      .fn<TrustedRouteClient["get"]>()
      .mockResolvedValue(inspection("permission_needed"));
    const operations = createRelevanceAuthorizationOperations({
      get,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.inspectRelevanceAuthorizations({
        focus: { sessionId: SESSION_ID, turnId: TURN_ID },
      }),
    ).resolves.toEqual({
      routes: [
        {
          sourcePluginId: SOURCE_PLUGIN_ID,
          authorityId: `${SOURCE_PLUGIN_ID}/remote`,
          authorityModeId: "remote",
          routeKind: "authority_local_provider",
          state: "permission_needed",
          authorityScopeDigest: SCOPE_DIGEST,
          disclosureClass: "query_content",
          destinationId: "example.remote_search",
          dataEgressClass: "user_owned_remote",
        },
      ],
    });
    expect(get).toHaveBeenCalledWith(
      `/api/v1/relevance-federations/authorizations?focus_session_id=${SESSION_ID}&focus_turn_id=${TURN_ID}`,
      { signal: undefined, maxResponseBytes: 524_288 },
    );
  });

  test("omits an absent turn instead of serializing null", async () => {
    const get = vi
      .fn<TrustedRouteClient["get"]>()
      .mockResolvedValue({ routes: [] });
    const operations = createRelevanceAuthorizationOperations({
      get,
    } as unknown as TrustedRouteClient);

    await operations.inspectRelevanceAuthorizations({
      focus: { sessionId: SESSION_ID },
    });

    expect(get).toHaveBeenCalledWith(
      `/api/v1/relevance-federations/authorizations?focus_session_id=${SESSION_ID}`,
      { signal: undefined, maxResponseBytes: 524_288 },
    );
  });

  test("sends exact individual grant and revoke confirmations", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce(inspection("authorized"))
      .mockResolvedValueOnce(inspection("permission_needed"));
    const operations = createRelevanceAuthorizationOperations({
      post,
    } as unknown as TrustedRouteClient);

    await operations.grantRelevanceAuthorization({
      focus: { sessionId: SESSION_ID, turnId: TURN_ID },
      sourcePluginId: SOURCE_PLUGIN_ID,
      authorityScopeDigest: SCOPE_DIGEST,
      authorizeExactScope: true,
    });
    await operations.revokeRelevanceAuthorization({
      focus: { sessionId: SESSION_ID },
      sourcePluginId: SOURCE_PLUGIN_ID,
      authorityScopeDigest: SCOPE_DIGEST,
      revokeExactScope: true,
    });

    expect(post).toHaveBeenNthCalledWith(
      1,
      "/api/v1/relevance-federations/authorizations/grant",
      {
        body: {
          focus_session_id: SESSION_ID,
          focus_turn_id: TURN_ID,
          source_plugin_id: SOURCE_PLUGIN_ID,
          authority_scope_digest: SCOPE_DIGEST,
          authorize_exact_scope: true,
        },
        signal: undefined,
        maxResponseBytes: 524_288,
      },
    );
    expect(post.mock.calls[0]?.[1].body).not.toHaveProperty("authority_scope");
    expect(post.mock.calls[1]?.[1].body).not.toHaveProperty("authority_scope");
    expect(post).toHaveBeenNthCalledWith(
      2,
      "/api/v1/relevance-federations/authorizations/revoke",
      {
        body: {
          focus_session_id: SESSION_ID,
          source_plugin_id: SOURCE_PLUGIN_ID,
          authority_scope_digest: SCOPE_DIGEST,
          revoke_exact_scope: true,
        },
        signal: undefined,
        maxResponseBytes: 524_288,
      },
    );
  });

  test("reads only the requested maintenance source and preserves cancellation", async () => {
    const response = maintenanceInspection("permission_needed");
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(response);
    const operations = createRelevanceAuthorizationOperations({ get } as unknown as TrustedRouteClient);
    const controller = new AbortController();

    await expect(operations.inspectRelevanceMaintenanceAuthorizations({
      sourcePluginId: SOURCE_PLUGIN_ID, signal: controller.signal,
    })).resolves.toEqual(parseRelevanceMaintenanceAuthorizationInspection(response));
    expect(get).toHaveBeenCalledExactlyOnceWith(
      `/api/v1/relevance-federations/maintenance-authorizations?source_plugin_id=${SOURCE_PLUGIN_ID}`,
      { signal: controller.signal, maxResponseBytes: 524_288 },
    );
  });

  test("preserves an absent requested source without falling back to a full read", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue({ routes: [] });
    const operations = createRelevanceAuthorizationOperations({ get } as unknown as TrustedRouteClient);

    await expect(operations.inspectRelevanceMaintenanceAuthorizations({
      sourcePluginId: SOURCE_PLUGIN_ID,
    })).resolves.toEqual({ routes: [] });
    expect(get).toHaveBeenCalledExactlyOnceWith(
      `/api/v1/relevance-federations/maintenance-authorizations?source_plugin_id=${SOURCE_PLUGIN_ID}`,
      { signal: undefined, maxResponseBytes: 524_288 },
    );
  });

  test("rejects any unrelated source in a scoped maintenance response", async () => {
    const other = { source_plugin_id: "ai.example.other", state: "unavailable", reason_code: "relevance.maintenance.route_unavailable" };
    const get = vi.fn<TrustedRouteClient["get"]>()
      .mockResolvedValueOnce({ routes: [other] })
      .mockResolvedValueOnce({ routes: [other, ...maintenanceInspection("permission_needed").routes] });
    const operations = createRelevanceAuthorizationOperations({ get } as unknown as TrustedRouteClient);

    for (let attempt = 0; attempt < 2; attempt += 1) {
      await expect(operations.inspectRelevanceMaintenanceAuthorizations({
        sourcePluginId: SOURCE_PLUGIN_ID,
      })).rejects.toThrow("Relevance maintenance authorization source changed.");
    }
    expect(get).toHaveBeenCalledTimes(2);
  });

  test("rejects malformed source filters before transport", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>();
    const operations = createRelevanceAuthorizationOperations({ get } as unknown as TrustedRouteClient);
    for (const sourcePluginId of ["", " ai.example.records", "ai.example.records?all=true", "x".repeat(256), null]) {
      await expect(operations.inspectRelevanceMaintenanceAuthorizations({
        sourcePluginId: sourcePluginId as string,
      })).rejects.toBeInstanceOf(TypeError);
    }
    expect(get).not.toHaveBeenCalled();
  });

  test("reads and mutates the separate focus-free maintenance authority", async () => {
    const get = vi
      .fn<TrustedRouteClient["get"]>()
      .mockResolvedValue(maintenanceInspection("permission_needed"));
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce(maintenanceInspection("authorized"))
      .mockResolvedValueOnce(maintenanceInspection("permission_needed"));
    const operations = createRelevanceAuthorizationOperations({
      get,
      post,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.inspectRelevanceMaintenanceAuthorizations(),
    ).resolves.toEqual(
      parseRelevanceMaintenanceAuthorizationInspection(
        maintenanceInspection("permission_needed"),
      ),
    );
    await operations.grantRelevanceMaintenanceAuthorization({
      sourcePluginId: SOURCE_PLUGIN_ID,
      authorityScopeDigest: SCOPE_DIGEST,
      authorizeExactScope: true,
    });
    await operations.revokeRelevanceMaintenanceAuthorization({
      sourcePluginId: SOURCE_PLUGIN_ID,
      authorityScopeDigest: SCOPE_DIGEST,
      revokeExactScope: true,
    });

    expect(get).toHaveBeenCalledWith(
      "/api/v1/relevance-federations/maintenance-authorizations",
      { signal: undefined, maxResponseBytes: 524_288 },
    );
    expect(post).toHaveBeenNthCalledWith(
      1,
      "/api/v1/relevance-federations/maintenance-authorizations/grant",
      {
        body: {
          source_plugin_id: SOURCE_PLUGIN_ID,
          authority_scope_digest: SCOPE_DIGEST,
          authorize_exact_scope: true,
        },
        signal: undefined,
        maxResponseBytes: 524_288,
      },
    );
    expect(post).toHaveBeenNthCalledWith(
      2,
      "/api/v1/relevance-federations/maintenance-authorizations/revoke",
      {
        body: {
          source_plugin_id: SOURCE_PLUGIN_ID,
          authority_scope_digest: SCOPE_DIGEST,
          revoke_exact_scope: true,
        },
        signal: undefined,
        maxResponseBytes: 524_288,
      },
    );
  });

  test("rejects extras, incomplete scopes, invalid state facts, bounds, and order", () => {
    const extra = inspection("permission_needed");
    Object.assign(extra.routes[0]!, { score: 0.9 });
    expect(() => parseRelevanceAuthorizationInspection(extra)).toThrow(
      "route is invalid",
    );

    const rawScope = inspection("permission_needed");
    Object.assign(rawScope.routes[0]!, {
      authority_scope: { disclosure: { class: "query_content" } },
    });
    expect(() => parseRelevanceAuthorizationInspection(rawScope)).toThrow(
      "route is invalid",
    );

    const incomplete = inspection("permission_needed");
    delete (incomplete.routes[0]! as Record<string, unknown>).destination_id;
    expect(() => parseRelevanceAuthorizationInspection(incomplete)).toThrow(
      "scope is incomplete",
    );

    const reasonOnGrantable = inspection("permission_needed");
    Object.assign(reasonOnGrantable.routes[0]!, {
      reason_code: "relevance.unavailable",
    });
    expect(() =>
      parseRelevanceAuthorizationInspection(reasonOnGrantable),
    ).toThrow("route is inconsistent");

    expect(() =>
      parseRelevanceAuthorizationInspection({
        routes: Array.from({ length: 65 }, (_, index) => ({
          source_plugin_id: `example.source_${index}`,
          state: "not_declared",
        })),
      }),
    ).toThrow("routes are invalid");

    expect(() =>
      parseRelevanceAuthorizationInspection({
        routes: [
          { source_plugin_id: "example.z", state: "not_declared" },
          { source_plugin_id: "example.a", state: "not_declared" },
        ],
      }),
    ).toThrow("uniquely sorted");
  });

  test("does not retry conflicts or unproven mutation results", async () => {
    const malformed = inspection("permission_needed");
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockRejectedValueOnce(new ApiClientError("conflict", "http", 409))
      .mockResolvedValueOnce(malformed);
    const operations = createRelevanceAuthorizationOperations({
      post,
    } as unknown as TrustedRouteClient);
    const options = {
      focus: { sessionId: SESSION_ID },
      sourcePluginId: SOURCE_PLUGIN_ID,
      authorityScopeDigest: SCOPE_DIGEST,
      authorizeExactScope: true,
    } as const;

    await expect(
      operations.grantRelevanceAuthorization(options),
    ).rejects.toMatchObject({
      outcome: "conflict",
      message: "There is a permission conflict. Refresh the permission details before deciding again.",
    });
    await expect(
      operations.grantRelevanceAuthorization(options),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    expect(post).toHaveBeenCalledTimes(2);
  });

  test("does not retry a transport-unknown mutation", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockRejectedValue(new TypeError("Failed to fetch"));
    const operations = createRelevanceAuthorizationOperations({
      post,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.grantRelevanceAuthorization({
        focus: { sessionId: SESSION_ID },
        sourcePluginId: SOURCE_PLUGIN_ID,
        authorityScopeDigest: SCOPE_DIGEST,
        authorizeExactScope: true,
      }),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    expect(post).toHaveBeenCalledTimes(1);
  });

  test("refuses missing exact confirmation before transport", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const operations = createRelevanceAuthorizationOperations({
      post,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.revokeRelevanceAuthorization({
        focus: { sessionId: SESSION_ID },
        sourcePluginId: SOURCE_PLUGIN_ID,
        authorityScopeDigest: SCOPE_DIGEST,
        revokeExactScope: false as true,
      }),
    ).rejects.toMatchObject({ outcome: "refused" });
    expect(post).not.toHaveBeenCalled();
  });
});

function inspection(state: "permission_needed" | "authorized") {
  return {
    routes: [
      {
        source_plugin_id: SOURCE_PLUGIN_ID,
        authority_id: `${SOURCE_PLUGIN_ID}/remote`,
        authority_mode_id: "remote",
        route_kind: "authority_local_provider",
        state,
        authority_scope_digest: SCOPE_DIGEST,
        disclosure_class: "query_content",
        destination_id: "example.remote_search",
        data_egress_class: "user_owned_remote",
      },
    ],
  };
}

function maintenanceInspection(state: "permission_needed" | "authorized") {
  return {
    routes: [
      {
        source_plugin_id: SOURCE_PLUGIN_ID,
        state,
        authority_id: `${SOURCE_PLUGIN_ID}/core_local`,
        authority_mode_id: "core_local",
        authority_scope_digest: SCOPE_DIGEST,
        destination_id: "ai.branespace.relevance.local_vector.query",
        data_egress_class: "local_process",
        embedding_recipient_id: "ai.branespace.models.openai",
        embedding_data_egress_class: "external_provider",
        embedding_target_digest: `sha256:${"b".repeat(64)}`,
        embedding_binding_digest: `sha256:${"c".repeat(64)}`,
      },
    ],
  };
}
