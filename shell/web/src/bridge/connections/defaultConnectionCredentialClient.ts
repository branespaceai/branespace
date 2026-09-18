import {
  DefaultConnectionCredentialMutationError,
  type DefaultConnectionCredentialMutation,
  type DefaultConnectionCredentialMutationResult,
  type DefaultConnectionCredentialOperations,
  type DefaultConnectionCredentialStatus,
  type ManagedProfileReconciliation,
} from "../../contracts/connections/defaultConnectionCredential";
import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const MAX_RESPONSE_BYTES = 16_384;
const IDENTIFIER = /^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$/;
const MUTATIONS = new Set<DefaultConnectionCredentialMutation>([
  "created",
  "rotated",
]);
const MANAGED_PROFILE_RECONCILIATIONS = new Set<ManagedProfileReconciliation>([
  "completed",
  "not_applicable",
  "required",
]);
type InspectOptions = Parameters<
  DefaultConnectionCredentialOperations["inspectDefaultConnectionCredential"]
>[0];
type ConfigureOptions = Parameters<
  DefaultConnectionCredentialOperations["configureDefaultConnectionCredential"]
>[0];

export function createDefaultConnectionCredentialOperations(
  client: TrustedRouteClient,
): DefaultConnectionCredentialOperations {
  return Object.freeze({
    async inspectDefaultConnectionCredential(options: InspectOptions) {
      const connectionTypeId = identifier(
        options.connectionTypeId,
        "Connection type",
      );
      const requirementName = identifier(
        options.requirementName,
        "Credential requirement",
      );
      const query = new URLSearchParams({
        connection_type_id: connectionTypeId,
        requirement_name: requirementName,
      });
      return parseStatus(
        await client.get(
          `/api/v1/connections/default-credential-status?${query.toString()}`,
          {
            signal: options.signal,
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        ),
        connectionTypeId,
        requirementName,
      );
    },

    async configureDefaultConnectionCredential(options: ConfigureOptions) {
      let connectionTypeId: string;
      let requirementName: string;
      let secretValue: string;
      try {
        connectionTypeId = identifier(
          options.connectionTypeId,
          "Connection type",
        );
        requirementName = identifier(
          options.requirementName,
          "Credential requirement",
        );
        secretValue = secret(options.secretValue);
      } catch (error) {
        throw refusedMutation(error);
      }

      let idempotencyKey: string;
      try {
        idempotencyKey = crypto.randomUUID();
      } catch {
        throw new DefaultConnectionCredentialMutationError(
          "refused",
          "Credential update could not start.",
        );
      }

      let response: unknown;
      try {
        response = await client.put(
          "/api/v1/connections/default-credential",
          {
            headers: { "Idempotency-Key": idempotencyKey },
            acceptedStatuses: [503],
            body: {
              connection_type_id: connectionTypeId,
              requirement_name: requirementName,
              secret_value: secretValue,
            },
            signal: options.signal,
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        );
      } catch (error) {
        throw classifyMutationTransportFailure(error);
      }

      try {
        return parseMutation(response, connectionTypeId, requirementName);
      } catch (error) {
        if (error instanceof DefaultConnectionCredentialMutationError) {
          throw error;
        }
        throw new DefaultConnectionCredentialMutationError(
          "outcome_unknown",
          "Credential update response could not prove the outcome. Refresh before deciding whether to retry.",
        );
      }
    },
  });
}

function parseStatus(
  value: unknown,
  expectedConnectionTypeId: string,
  expectedRequirementName: string,
): DefaultConnectionCredentialStatus {
  const record = exactRecord(
    value,
    [
      "schema_version",
      "connection_type_id",
      "requirement_name",
      "configured",
    ],
    "Default credential status response is invalid.",
  );
  if (record.schema_version !== 1) {
    throw new TypeError("Default credential status version is unsupported.");
  }
  const connectionTypeId = identifier(record.connection_type_id, "Connection type");
  const requirementName = identifier(
    record.requirement_name,
    "Credential requirement",
  );
  if (
    connectionTypeId !== expectedConnectionTypeId ||
    requirementName !== expectedRequirementName
  ) {
    throw new TypeError("Default credential status identity is inconsistent.");
  }
  return {
    schemaVersion: 1,
    connectionTypeId,
    requirementName,
    configured: boolean(record.configured, "Configured state"),
  };
}

function parseMutation(
  value: unknown,
  expectedConnectionTypeId: string,
  expectedRequirementName: string,
): DefaultConnectionCredentialMutationResult {
  const record = exactRecord(
    value,
    [
      "schema_version",
      "command_name",
      "command_origin",
      "result_state",
      "result_reason",
      "idempotency_state",
      "idempotency_reason",
      "idempotency_record_state",
      "idempotency_failure_category",
      "idempotency_failure_reason",
      "connection_type_id",
      "requirement_name",
      "configured",
      "operation",
      "managed_profile_reconciliation",
    ],
    "Default credential mutation response is invalid.",
  );
  if (record.schema_version !== 2) {
    throw new TypeError("Default credential mutation version is unsupported.");
  }
  if (record.command_name !== "kernel.connections.default_credential.configure") {
    throw new TypeError("Default credential mutation command is inconsistent.");
  }
  if (record.command_origin !== "local.http") {
    throw new TypeError("Default credential mutation origin is inconsistent.");
  }
  const resultState = string(record.result_state, "Credential result state");
  string(record.result_reason, "Credential result reason");
  for (const [candidate, label] of [
    [record.idempotency_state, "Idempotency state"],
    [record.idempotency_reason, "Idempotency reason"],
    [record.idempotency_record_state, "Idempotency record state"],
    [record.idempotency_failure_category, "Idempotency failure category"],
    [record.idempotency_failure_reason, "Idempotency failure reason"],
  ] as const) {
    nullableString(candidate, label);
  }
  if (resultState !== "completed") {
    throw new DefaultConnectionCredentialMutationError(
      "outcome_unknown",
      "Credential update outcome is unknown. Refresh before deciding whether to retry.",
    );
  }
  const connectionTypeId = identifier(record.connection_type_id, "Connection type");
  const requirementName = identifier(
    record.requirement_name,
    "Credential requirement",
  );
  if (
    connectionTypeId !== expectedConnectionTypeId ||
    requirementName !== expectedRequirementName ||
    record.configured !== true
  ) {
    throw new TypeError("Default credential mutation identity is inconsistent.");
  }
  if (
    typeof record.operation !== "string" ||
    !MUTATIONS.has(record.operation as DefaultConnectionCredentialMutation)
  ) {
    throw new TypeError("Default credential mutation operation is invalid.");
  }
  if (
    typeof record.managed_profile_reconciliation !== "string" ||
    !MANAGED_PROFILE_RECONCILIATIONS.has(
      record.managed_profile_reconciliation as ManagedProfileReconciliation,
    )
  ) {
    throw new TypeError(
      "Default credential managed-profile reconciliation state is invalid.",
    );
  }
  return {
    schemaVersion: 2,
    connectionTypeId,
    requirementName,
    configured: true,
    operation: record.operation as DefaultConnectionCredentialMutation,
    managedProfileReconciliation:
      record.managed_profile_reconciliation as ManagedProfileReconciliation,
  };
}

function exactRecord(
  value: unknown,
  expectedKeys: readonly string[],
  message: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(message);
  }
  const record = value as Record<string, unknown>;
  if (
    Object.keys(record).length !== expectedKeys.length ||
    expectedKeys.some((key) => !Object.hasOwn(record, key))
  ) {
    throw new TypeError(message);
  }
  return record;
}

function identifier(value: unknown, label: string): string {
  if (typeof value !== "string" || !IDENTIFIER.test(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function secret(value: unknown): string {
  if (typeof value !== "string" || !value || value !== value.trim()) {
    throw new TypeError("Credential value is invalid.");
  }
  return value;
}

function string(value: unknown, label: string): string {
  if (typeof value !== "string" || !value || value !== value.trim()) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function nullableString(value: unknown, label: string): string | null {
  return value === null ? null : string(value, label);
}

function boolean(value: unknown, label: string): boolean {
  if (typeof value !== "boolean") throw new TypeError(`${label} is invalid.`);
  return value;
}

function refusedMutation(error: unknown): DefaultConnectionCredentialMutationError {
  return new DefaultConnectionCredentialMutationError(
    "refused",
    error instanceof TypeError
      ? error.message
      : "Credential update was refused before transport.",
  );
}

function classifyMutationTransportFailure(
  error: unknown,
): DefaultConnectionCredentialMutationError {
  const definitelyRefused =
    error instanceof ApiClientError &&
    (error.kind === "invalid_request" ||
      (error.kind === "http" &&
        error.status !== undefined &&
        [400, 401, 403, 404, 409, 422].includes(error.status)));
  return new DefaultConnectionCredentialMutationError(
    definitelyRefused ? "refused" : "outcome_unknown",
    definitelyRefused
      ? "Credential update was refused by the local authority."
      : "Credential update outcome is unknown. Refresh before deciding whether to retry.",
  );
}
