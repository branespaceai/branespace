// @vitest-environment node
import { afterEach, describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../transport/apiClient";
import { createConnectionOperations } from "./connectionClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const CONNECTION_ID = "conn_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const CONNECTION_TYPE = "ai.branespace.example.connection.account";
const PLUGIN_ID = "ai.branespace.example";
const DIGEST = `sha256:${"a".repeat(64)}`;
const IDEMPOTENCY_KEY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";

afterEach(() => vi.restoreAllMocks());

describe("Connection trusted route bridge", () => {
  test("lists bounded records and resolved defaults from the protected projection", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue({
      schema_version: 1,
      returned_count: 1,
      default_count: 1,
      connections: [connectionRecord("active")],
      defaults: [
        {
          connection_type_id: CONNECTION_TYPE,
          connection_id: CONNECTION_ID,
          available: true,
          reason: null,
        },
      ],
    });
    const operations = createConnectionOperations({
      get,
    } as unknown as TrustedRouteClient);

    await expect(operations.listConnections()).resolves.toMatchObject({
      schemaVersion: 1,
      returnedCount: 1,
      defaultCount: 1,
      connections: [{ connectionId: CONNECTION_ID, status: "active" }],
      defaults: [{ connectionId: CONNECTION_ID, available: true }],
    });
    expect(get).toHaveBeenCalledWith("/api/v1/connections", {
      signal: undefined,
      maxResponseBytes: 4_194_304,
    });
  });

  test("onboards through one idempotent request and keeps raw secret material out of results", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(
      connectionMutation(
        "kernel.connections.onboard",
        connectionRecord("active"),
        {
          event_type: "kernel.connection.created",
          secret_event_types: ["kernel.secret.stored"],
          default_set: true,
          already_disabled: false,
          already_deleted: false,
        },
      ),
    );
    vi.spyOn(crypto, "randomUUID").mockReturnValue(IDEMPOTENCY_KEY);
    const operations = createConnectionOperations({
      post,
    } as unknown as TrustedRouteClient);

    const result = await operations.createConnection({
      connectionTypeId: CONNECTION_TYPE,
      displayName: "Example account",
      settings: { region: "local" },
      secretValues: { api_key: "test-secret-material" },
      explicitSecretRefs: {},
      setDefault: true,
    });

    expect(post).toHaveBeenCalledWith("/api/v1/connections/onboard", {
      headers: { "Idempotency-Key": IDEMPOTENCY_KEY },
      acceptedStatuses: [202, 409, 503],
      body: {
        connection_type_id: CONNECTION_TYPE,
        display_name: "Example account",
        settings: { region: "local" },
        secret_values: { api_key: "test-secret-material" },
        explicit_secret_refs: {},
        set_default: true,
      },
      signal: undefined,
      maxResponseBytes: 4_194_304,
    });
    expect(result.secretRefs).toEqual({
      api_key: `os:${CONNECTION_ID}.api_key`,
    });
    expect(JSON.stringify(result)).not.toContain("test-secret-material");
  });

  test("uses the existing update, default, disable, and delete routes", async () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue(IDEMPOTENCY_KEY);
    const put = vi
      .fn<TrustedRouteClient["put"]>()
      .mockResolvedValueOnce(
        connectionMutation(
          "kernel.connections.update",
          connectionRecord("active"),
          {
            event_type: "kernel.connection.updated",
            already_disabled: false,
            already_deleted: false,
          },
        ),
      )
      .mockResolvedValueOnce(defaultMutation());
    const postWithoutBody = vi
      .fn<TrustedRouteClient["postWithoutBody"]>()
      .mockResolvedValue(
        connectionMutation(
          "kernel.connections.disable",
          connectionRecord("disabled"),
          {
            event_type: "kernel.connection.disabled",
            already_disabled: false,
            already_deleted: false,
          },
        ),
      );
    const deleteRequest = vi
      .fn<TrustedRouteClient["delete"]>()
      .mockResolvedValue(
        connectionMutation(
          "kernel.connections.delete",
          connectionRecord("deleted"),
          {
            event_type: "kernel.connection.deleted",
            already_disabled: false,
            already_deleted: false,
          },
        ),
      );
    const operations = createConnectionOperations({
      put,
      postWithoutBody,
      delete: deleteRequest,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.updateConnection({
        connectionId: CONNECTION_ID,
        displayName: "Renamed account",
        settings: {},
        secretRefs: { api_key: `os:${CONNECTION_ID}.api_key` },
      }),
    ).resolves.toMatchObject({ connectionId: CONNECTION_ID, status: "active" });
    await expect(
      operations.setDefaultConnection({
        connectionTypeId: CONNECTION_TYPE,
        connectionId: CONNECTION_ID,
      }),
    ).resolves.toEqual({
      connectionTypeId: CONNECTION_TYPE,
      connectionId: CONNECTION_ID,
      setAt: "2026-08-31T12:00:00Z",
    });
    await expect(
      operations.disableConnection({ connectionId: CONNECTION_ID }),
    ).resolves.toMatchObject({ status: "disabled" });
    await expect(
      operations.deleteConnection({ connectionId: CONNECTION_ID }),
    ).resolves.toMatchObject({ status: "deleted" });

    expect(postWithoutBody).toHaveBeenCalledWith(
      `/api/v1/connections/${CONNECTION_ID}/disable`,
      expect.objectContaining({
        headers: { "Idempotency-Key": IDEMPOTENCY_KEY },
      }),
    );
    expect(deleteRequest).toHaveBeenCalledWith(
      `/api/v1/connections/${CONNECTION_ID}`,
      expect.objectContaining({ body: {} }),
    );
  });

  test("binds a connection renewal to the exact reviewed definitions and saved update", async () => {
    const put = vi.fn<TrustedRouteClient["put"]>().mockResolvedValue(connectionMutation("kernel.connections.update", connectionRecord("active"), {
      event_type: "kernel.connection.updated", already_disabled: false, already_deleted: false,
    }));
    const operations = createConnectionOperations({ put } as unknown as TrustedRouteClient);
    const current = `sha256:${"b".repeat(64)}`;
    const base = { connectionId: CONNECTION_ID, displayName: "My account", settings: {}, secretRefs: {} };
    const review = { savedDigest: DIGEST, currentDigest: current, updatedAt: "2026-09-01T12:00:00Z" };
    await expect(operations.updateConnection({ ...base, definitionReview: { ...review, currentDigest: "" } })).rejects.toMatchObject({ outcome: "refused" });
    expect(put).not.toHaveBeenCalled();
    await operations.updateConnection({ ...base, definitionReview: review });
    expect(put).toHaveBeenCalledExactlyOnceWith(`/api/v1/connections/${CONNECTION_ID}`, expect.objectContaining({ body: expect.objectContaining({
      definition_review: { saved_digest: DIGEST, current_digest: current, updated_at: review.updatedAt },
    }) }));
  });

  test("preserves uncertain-effect semantics without retrying", async () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue(IDEMPOTENCY_KEY);
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockRejectedValue(
        new ApiClientError("redacted onboarding failure", "http", 422),
      );
    const put = vi
      .fn<TrustedRouteClient["put"]>()
      .mockRejectedValue(
        new ApiClientError("definite update refusal", "http", 422),
      );
    const deleteRequest = vi
      .fn<TrustedRouteClient["delete"]>()
      .mockRejectedValue(
        new ApiClientError("redacted cleanup failure", "http", 422),
      );
    const operations = createConnectionOperations({
      post,
      put,
      delete: deleteRequest,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.createConnection({
        connectionTypeId: CONNECTION_TYPE,
        displayName: "Example account",
        settings: {},
        secretValues: { api_key: "test-secret-material" },
        explicitSecretRefs: {},
        setDefault: false,
      }),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    await expect(
      operations.updateConnection({
        connectionId: CONNECTION_ID,
        displayName: "Example account",
        settings: {},
        secretRefs: {},
      }),
    ).rejects.toMatchObject({ outcome: "refused", message: expect.stringContaining("review its current settings") });
    await expect(
      operations.deleteConnection({ connectionId: CONNECTION_ID }),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    expect(post).toHaveBeenCalledTimes(1);
    expect(put).toHaveBeenCalledTimes(1);
    expect(deleteRequest).toHaveBeenCalledTimes(1);
  });

  test.each([401, 403])("points to reconnecting when the connection edit lacks authority (%i)", async status => {
    const put = vi.fn<TrustedRouteClient["put"]>().mockRejectedValue(new ApiClientError("refused", "http", status));
    const operations = createConnectionOperations({ put } as unknown as TrustedRouteClient);
    await expect(operations.updateConnection({
      connectionId: CONNECTION_ID, displayName: "Example account", settings: {}, secretRefs: {},
    })).rejects.toMatchObject({ outcome: "refused", message: "Reconnect to Branespace to manage connections." });
    expect(put).toHaveBeenCalledTimes(1);
  });

  test("treats malformed post-dispatch evidence as unknown and rejects bad input before transport", async () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue(IDEMPOTENCY_KEY);
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      result_state: "completed",
      echoed_secret: "test-secret-material",
    });
    const operations = createConnectionOperations({
      post,
    } as unknown as TrustedRouteClient);
    const validInput = {
      connectionTypeId: CONNECTION_TYPE,
      displayName: "Example account",
      settings: {},
      secretValues: { api_key: "test-secret-material" },
      explicitSecretRefs: {},
      setDefault: false,
    };

    await expect(operations.createConnection(validInput)).rejects.toMatchObject({
      outcome: "outcome_unknown",
      message:
        "Connection update response could not prove the outcome. Refresh before deciding whether to retry.",
    });
    await expect(
      operations.createConnection({
        ...validInput,
        connectionTypeId: "../../invalid",
      }),
    ).rejects.toMatchObject({ outcome: "refused" });
    expect(post).toHaveBeenCalledTimes(1);
  });
});

function connectionRecord(status: "active" | "disabled" | "deleted") {
  return {
    connection_id: CONNECTION_ID,
    display_name: "Example account",
    connection_type_id: CONNECTION_TYPE,
    declaring_plugin_id: PLUGIN_ID,
    connection_type_digest: DIGEST,
    status,
    settings: { region: "local" },
    secret_refs: { api_key: `os:${CONNECTION_ID}.api_key` },
    created_at: "2026-08-31T10:00:00Z",
    updated_at: "2026-08-31T12:00:00Z",
    disabled_at:
      status === "disabled" ? "2026-08-31T11:00:00Z" : null,
    deleted_at: status === "deleted" ? "2026-08-31T12:00:00Z" : null,
  };
}

function mutationEnvelope(commandName: string) {
  return {
    command_name: commandName,
    command_origin: "local.http",
    result_state: "completed",
    result_reason: "connection command completed.",
    idempotency_state: "reserved",
    idempotency_reason: "idempotency key reserved.",
    idempotency_record_state: "completed",
    idempotency_failure_category: null,
    idempotency_failure_reason: null,
  };
}

function connectionMutation(
  commandName: string,
  connection: ReturnType<typeof connectionRecord>,
  extras: Record<string, unknown>,
) {
  return {
    ...mutationEnvelope(commandName),
    ...extras,
    connection,
  };
}

function defaultMutation() {
  return {
    ...mutationEnvelope("kernel.connections.default_set"),
    connection_type_id: CONNECTION_TYPE,
    connection_id: CONNECTION_ID,
    set_at: "2026-08-31T12:00:00Z",
  };
}
