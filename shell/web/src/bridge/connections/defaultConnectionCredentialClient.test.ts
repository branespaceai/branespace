// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createDefaultConnectionCredentialOperations } from "./defaultConnectionCredentialClient";

const CONNECTION_TYPE = "ai.branespace.search.brave.connection.account";
const REQUIREMENT = "api_key";
const ACTION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";

describe("Default connection credential trusted route bridge", () => {
  test("inspects one exact default requirement without exposing a credential reference", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue({
      schema_version: 1,
      connection_type_id: CONNECTION_TYPE,
      requirement_name: REQUIREMENT,
      configured: true,
    });
    const operations = createDefaultConnectionCredentialOperations({
      get,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.inspectDefaultConnectionCredential({
        connectionTypeId: CONNECTION_TYPE,
        requirementName: REQUIREMENT,
      }),
    ).resolves.toEqual({
      schemaVersion: 1,
      connectionTypeId: CONNECTION_TYPE,
      requirementName: REQUIREMENT,
      configured: true,
    });
    expect(get).toHaveBeenCalledWith(
      `/api/v1/connections/default-credential-status?connection_type_id=${CONNECTION_TYPE}&requirement_name=api_key`,
      { signal: undefined, maxResponseBytes: 16_384 },
    );
    expect(JSON.stringify(get.mock.calls)).not.toContain("secret_ref");
  });

  test("sends a transient credential only in the fixed mutation body", async () => {
    const put = vi.fn<TrustedRouteClient["put"]>().mockResolvedValue(
      completedMutation("created"),
    );
    vi.spyOn(crypto, "randomUUID").mockReturnValue(ACTION_ID);
    const operations = createDefaultConnectionCredentialOperations({
      put,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.configureDefaultConnectionCredential({
        connectionTypeId: CONNECTION_TYPE,
        requirementName: REQUIREMENT,
        secretValue: "brave-test-key",
      }),
    ).resolves.toMatchObject({
      configured: true,
      operation: "created",
      managedProfileReconciliation: "completed",
    });
    expect(put).toHaveBeenCalledWith(
      "/api/v1/connections/default-credential",
      {
        headers: { "Idempotency-Key": ACTION_ID },
        acceptedStatuses: [503],
        body: {
          connection_type_id: CONNECTION_TYPE,
          requirement_name: REQUIREMENT,
          secret_value: "brave-test-key",
        },
        signal: undefined,
        maxResponseBytes: 16_384,
      },
    );
  });

  test("classifies unproven responses as outcome unknown without retrying", async () => {
    const put = vi
      .fn<TrustedRouteClient["put"]>()
      .mockResolvedValueOnce({
        ...completedMutation("rotated"),
        connection_type_id: "ai.branespace.search.other.connection.account",
      })
      .mockResolvedValueOnce({
        ...completedMutation("rotated"),
        result_state: "outcome_unknown",
        connection_type_id: null,
        requirement_name: null,
        configured: null,
        operation: null,
        managed_profile_reconciliation: null,
      });
    vi.spyOn(crypto, "randomUUID").mockReturnValue(ACTION_ID);
    const operations = createDefaultConnectionCredentialOperations({
      put,
    } as unknown as TrustedRouteClient);
    const input = {
      connectionTypeId: CONNECTION_TYPE,
      requirementName: REQUIREMENT,
      secretValue: "brave-test-key",
    };

    await expect(
      operations.configureDefaultConnectionCredential(input),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    await expect(
      operations.configureDefaultConnectionCredential(input),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    expect(put).toHaveBeenCalledTimes(2);
  });

  test("requires the v2 managed-profile reconciliation state on completed mutations", async () => {
    const missingState = completedMutation("created");
    const { managed_profile_reconciliation: _removed, ...withoutState } =
      missingState;
    const put = vi
      .fn<TrustedRouteClient["put"]>()
      .mockResolvedValueOnce({
        ...completedMutation("created"),
        managed_profile_reconciliation: "completed",
      })
      .mockResolvedValueOnce({
        ...completedMutation("rotated"),
        managed_profile_reconciliation: "not_applicable",
      })
      .mockResolvedValueOnce({
        ...completedMutation("rotated"),
        managed_profile_reconciliation: "required",
      })
      .mockResolvedValueOnce({
        ...completedMutation("rotated"),
        managed_profile_reconciliation: "private.invalid",
      })
      .mockResolvedValueOnce(withoutState)
      .mockResolvedValueOnce({
        ...completedMutation("rotated"),
        schema_version: 1,
      });
    vi.spyOn(crypto, "randomUUID").mockReturnValue(ACTION_ID);
    const operations = createDefaultConnectionCredentialOperations({
      put,
    } as unknown as TrustedRouteClient);
    const input = {
      connectionTypeId: CONNECTION_TYPE,
      requirementName: REQUIREMENT,
      secretValue: "brave-test-key",
    };

    await expect(
      operations.configureDefaultConnectionCredential(input),
    ).resolves.toMatchObject({ managedProfileReconciliation: "completed" });
    await expect(
      operations.configureDefaultConnectionCredential(input),
    ).resolves.toMatchObject({ managedProfileReconciliation: "not_applicable" });
    await expect(
      operations.configureDefaultConnectionCredential(input),
    ).resolves.toMatchObject({ managedProfileReconciliation: "required" });
    for (let index = 0; index < 3; index += 1) {
      await expect(
        operations.configureDefaultConnectionCredential(input),
      ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    }
    expect(put).toHaveBeenCalledTimes(6);
  });

  test("distinguishes a definite local refusal from an unproven transport outcome", async () => {
    const put = vi
      .fn<TrustedRouteClient["put"]>()
      .mockRejectedValueOnce(
        new ApiClientError("The local authority refused the request.", "http", 422),
      )
      .mockRejectedValueOnce(
        new ApiClientError("Unable to reach the local node.", "network"),
      );
    vi.spyOn(crypto, "randomUUID").mockReturnValue(ACTION_ID);
    const operations = createDefaultConnectionCredentialOperations({
      put,
    } as unknown as TrustedRouteClient);
    const input = {
      connectionTypeId: CONNECTION_TYPE,
      requirementName: REQUIREMENT,
      secretValue: "brave-test-key",
    };

    await expect(
      operations.configureDefaultConnectionCredential(input),
    ).rejects.toMatchObject({ outcome: "refused" });
    await expect(
      operations.configureDefaultConnectionCredential(input),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    expect(put).toHaveBeenCalledTimes(2);
  });

  test("rejects invalid selectors and padded credential material before transport", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>();
    const put = vi.fn<TrustedRouteClient["put"]>();
    const operations = createDefaultConnectionCredentialOperations({
      get,
      put,
    } as unknown as TrustedRouteClient);

    await expect(
      operations.inspectDefaultConnectionCredential({
        connectionTypeId: "../../brave",
        requirementName: REQUIREMENT,
      }),
    ).rejects.toThrow("Connection type");
    await expect(
      operations.configureDefaultConnectionCredential({
        connectionTypeId: CONNECTION_TYPE,
        requirementName: REQUIREMENT,
        secretValue: " padded ",
      }),
    ).rejects.toMatchObject({
      outcome: "refused",
      message: "Credential value is invalid.",
    });
    expect(get).not.toHaveBeenCalled();
    expect(put).not.toHaveBeenCalled();
  });
});

function completedMutation(operation: "created" | "rotated") {
  return {
    schema_version: 2,
    command_name: "kernel.connections.default_credential.configure",
    command_origin: "local.http",
    result_state: "completed",
    result_reason: "completed",
    idempotency_state: "reserved",
    idempotency_reason: "reserved",
    idempotency_record_state: "completed",
    idempotency_failure_category: null,
    idempotency_failure_reason: null,
    connection_type_id: CONNECTION_TYPE,
    requirement_name: REQUIREMENT,
    configured: true,
    operation,
    managed_profile_reconciliation: "completed",
  };
}
