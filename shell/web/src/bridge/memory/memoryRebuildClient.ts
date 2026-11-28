import type {
  MemoryRebuildLastCheckStatus,
  MemoryRebuildOperations,
  MemoryRebuildPausedReason,
  MemoryRebuildPendingRecovery,
  MemoryRebuildPreview,
  MemoryRebuildRequest,
  MemoryRebuildVerificationState,
} from "../../contracts/memory/memoryRebuild";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const ROOT = "/api/v1/memory-revectorizations";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const PAUSED_REASONS = new Set<MemoryRebuildPausedReason>([
  "outcome_unconfirmed",
  "memory_index_unconfirmed",
  "memory_layout_table_unconfirmed",
  "memory_layout_grant_unconfirmed",
]);
const VERIFICATION_STATES = new Set<MemoryRebuildVerificationState>([
  "waiting",
  "verifying",
]);
const LAST_CHECK_STATUSES = new Set<MemoryRebuildLastCheckStatus>([
  "failed",
  "inconclusive",
  "outcome_unknown",
]);
const STATES = new Set([
  "ready",
  "compatible",
  "consent_required",
  "queued",
  "completed",
  "no_generation",
  "input_invalid",
  "unavailable",
  "revision_conflict",
  "authority_denied",
  "conflict",
  "outcome_unknown",
  "idempotency_conflict",
  "duplicate_in_progress",
  "duplicate_completed",
  "duplicate_failed",
]);
const JOB_STATES = new Set([
  "queued",
  "running",
  "completed",
  "failed",
  "cancelled",
]);
const OPTIONS = {
  maxResponseBytes: 16_384,
  acceptedStatuses: [200, 202, 403, 409, 422, 503],
};

export function createMemoryRebuildOperations(
  client: TrustedRouteClient,
): MemoryRebuildOperations {
  return Object.freeze({
    async previewMemoryRebuild(request, options = {}) {
      return parsePreview(
        await client.post(`${ROOT}/preview`, {
          ...OPTIONS,
          signal: options.signal,
          body: body(request),
        }),
        request,
      );
    },
    async startMemoryRebuild(request) {
      if (!DIGEST.test(request.approvalDigest))
        throw new TypeError("Invalid rebuild approval.");
      return parsePreview(
        await client.post(ROOT, {
          ...OPTIONS,
          headers: { "Idempotency-Key": uuid(request.actionId) },
          body: {
            ...body(request),
            approved_rebuild_digest: request.approvalDigest,
          },
        }),
        request,
      );
    },
    async memoryRebuildStatus(jobId, options = {}) {
      const id = uuid(jobId);
      const value = record(
        await client.get(`${ROOT}/${id}`, { signal: options.signal, maxResponseBytes: 16_384 }),
      );
      if (
        value.result_state !== "found" ||
        value.job_id !== id ||
        !JOB_STATES.has(String(value.job_state)) ||
        ![
          "active",
          "cancel_requested",
          "cutover_reserved",
          "invalidated",
        ].includes(String(value.authorization_state))
      ) {
        throw new TypeError("Memory rebuild status is unavailable.");
      }
      const pausedReason = value.paused_reason;
      if (
        pausedReason !== undefined &&
        pausedReason !== null &&
        !PAUSED_REASONS.has(pausedReason as MemoryRebuildPausedReason)
      ) {
        throw new TypeError("Memory rebuild status is unavailable.");
      }
      const verificationState = value.verification_state;
      if (
        verificationState !== undefined &&
        verificationState !== null &&
        !VERIFICATION_STATES.has(
          verificationState as MemoryRebuildVerificationState,
        )
      ) {
        throw new TypeError("Memory rebuild status is unavailable.");
      }
      const lastCheckStatus = value.operational_last_check_status;
      if (
        lastCheckStatus !== undefined &&
        lastCheckStatus !== null &&
        !LAST_CHECK_STATUSES.has(lastCheckStatus as MemoryRebuildLastCheckStatus)
      ) {
        throw new TypeError("Memory rebuild status is unavailable.");
      }
      const failureId =
        value.operational_failure_id === undefined ||
        value.operational_failure_id === null
          ? null
          : text(value.operational_failure_id);
      const failureRevision = value.operational_failure_revision;
      if (
        failureRevision !== undefined &&
        failureRevision !== null &&
        (!Number.isSafeInteger(failureRevision) || Number(failureRevision) < 1)
      ) {
        throw new TypeError("Memory rebuild status is unavailable.");
      }
      const recoveryActionId =
        value.operational_recovery_action_id === undefined ||
        value.operational_recovery_action_id === null
          ? null
          : text(value.operational_recovery_action_id);
      let pendingRecovery: MemoryRebuildPendingRecovery | null = null;
      if (
        value.operational_pending_recovery !== undefined &&
        value.operational_pending_recovery !== null
      ) {
        const pending = record(value.operational_pending_recovery);
        const expectedRevision = pending.expected_revision;
        if (
          !Number.isSafeInteger(expectedRevision) ||
          Number(expectedRevision) < 1
        ) {
          throw new TypeError("Memory rebuild status is unavailable.");
        }
        pendingRecovery = {
          requestId: text(pending.request_id),
          actionId: text(pending.action_id),
          expectedRevision: Number(expectedRevision),
        };
      }
      return {
        jobId: id,
        jobState: String(value.job_state),
        authorizationState: String(value.authorization_state),
        pausedReason:
          pausedReason === undefined || pausedReason === null
            ? null
            : (pausedReason as MemoryRebuildPausedReason),
        ...(verificationState !== undefined
          ? {
              verificationState:
                verificationState === null
                  ? null
                  : (verificationState as MemoryRebuildVerificationState),
            }
          : {}),
        ...(value.operational_failure_id !== undefined
          ? { operationalFailureId: failureId }
          : {}),
        ...(failureRevision !== undefined
          ? {
              operationalFailureRevision:
                failureRevision === null ? null : Number(failureRevision),
            }
          : {}),
        ...(value.operational_recovery_action_id !== undefined
          ? { operationalRecoveryActionId: recoveryActionId }
          : {}),
        ...(value.operational_pending_recovery !== undefined
          ? { operationalPendingRecovery: pendingRecovery }
          : {}),
        ...(lastCheckStatus !== undefined
          ? {
              operationalLastCheckStatus:
                lastCheckStatus === null
                  ? null
                  : (lastCheckStatus as MemoryRebuildLastCheckStatus),
            }
          : {}),
      };
    },
    async cancelMemoryRebuild(jobId, actionId) {
      const value = record(
        await client.postWithoutBody(`${ROOT}/${uuid(jobId)}/cancel`, {
          maxResponseBytes: 16_384,
          headers: { "Idempotency-Key": uuid(actionId) },
        }),
      );
      if (
        value.job_id !== jobId ||
        ![
          "cancel_requested",
          "already_requested",
          "cutover_won",
          "already_terminal",
          "duplicate_completed",
        ].includes(String(value.result_state))
      ) {
        throw new TypeError(
          "Memory rebuild cancellation could not be confirmed.",
        );
      }
    },
  } satisfies MemoryRebuildOperations);
}

function body(request: MemoryRebuildRequest) {
  return {
    memory_provider_id: text(request.memoryProviderId),
    memory_scope_id: text(request.memoryScopeId),
    expected_settings_revision: text(request.expectedSettingsRevision),
  };
}
function parsePreview(
  value: unknown,
  request: MemoryRebuildRequest,
): MemoryRebuildPreview {
  const data = record(value);
  if (
    !STATES.has(String(data.result_state)) ||
    data.requested_provider_id !== request.memoryProviderId ||
    data.memory_scope_id !== request.memoryScopeId ||
    data.expected_settings_revision !== request.expectedSettingsRevision ||
    typeof data.external_egress !== "boolean"
  ) {
    throw new TypeError(
      "Memory rebuild preview does not match this collection.",
    );
  }
  const approval = nullable(data.approval_digest);
  const jobId = nullable(data.job_id);
  const latest = nullable(data.latest_job_id);
  const jobState = nullable(data.job_state);
  if (
    (approval !== null && !DIGEST.test(approval)) ||
    (jobId !== null && !UUID.test(jobId)) ||
    (latest !== null && !UUID.test(latest)) ||
    (jobState !== null && !JOB_STATES.has(jobState))
  )
    throw new TypeError("Invalid rebuild result.");
  const result = {
    resultState: String(data.result_state),
    approvalDigest: approval,
    sourceModelId: nullable(data.source_model_id),
    targetProviderId: nullable(data.target_provider_id),
    targetModelId: nullable(data.target_model_id),
    externalEgress: data.external_egress,
    latestJobId: latest,
    jobId,
    jobState,
  };
  if (
    ["ready", "compatible", "consent_required"].includes(result.resultState) &&
    (!approval ||
      !result.sourceModelId ||
      !result.targetProviderId ||
      !result.targetModelId)
  )
    throw new TypeError("Incomplete rebuild preview.");
  return result;
}
function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new TypeError("Invalid Memory response.");
  return value as Record<string, unknown>;
}
function text(value: unknown): string {
  if (
    typeof value !== "string" ||
    !value ||
    value !== value.trim() ||
    value.length > 255
  )
    throw new TypeError("Invalid Memory identity.");
  return value;
}
function nullable(value: unknown): string | null {
  return value === null ? null : text(value);
}
function uuid(value: string): string {
  if (!UUID.test(value)) throw new TypeError("Invalid rebuild action.");
  return value;
}
