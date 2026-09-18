import {
  DomainRecordMutationOutcomeUnknownError,
  type DomainRecordLifecycleState,
  type DomainRecordMutationResult,
  type DomainRecordMutationResultState,
  type DomainRecordType,
} from "../../contracts/records/domainRecords";
import {
  requireActionId,
  requireEnum,
  requireInteger,
  requireKeys,
  requireMatchingString,
  requireRecord,
  requireRecordId,
  requireRouteId,
  requireSchemaVersion,
  requireTypeIdentity,
} from "./domainRecordContractValidation";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const MAX_RESPONSE_BYTES = 1_048_576;
const INSPECT_ACTION_PATH = "/api/v1/domain-records/inspect-action";
const RECOVERY_DETAIL =
  "Domain-record mutation outcome is unknown; inspect the exact action before retrying.";
const SHA256_DIGEST = /^sha256:[0-9a-f]{64}$/;

type ExternalMutationOperation = "create" | "replace" | "tombstone";

const INSPECTION_STATES = new Set([
  "not_applicable",
  "missing",
  "pending",
  "completed",
  "failed",
] as const);
const EXTERNAL_RESULT_STATES = new Set<DomainRecordMutationResultState>([
  "created",
  "updated",
  "tombstoned",
  "not_found",
  "revision_conflict",
  "already_tombstoned",
  "idempotency_conflict",
]);
const MUTATION_RESULT_STATES = new Set<DomainRecordMutationResultState>([
  ...EXTERNAL_RESULT_STATES,
  "duplicate_completed",
  "duplicate_in_progress",
  "duplicate_failed",
]);
const OPERATION_RESULT_STATES: Readonly<
  Record<ExternalMutationOperation, ReadonlySet<DomainRecordMutationResultState>>
> = {
  create: new Set(["created", "idempotency_conflict"]),
  replace: new Set([
    "updated",
    "not_found",
    "revision_conflict",
    "already_tombstoned",
    "idempotency_conflict",
  ]),
  tombstone: new Set([
    "tombstoned",
    "not_found",
    "revision_conflict",
    "already_tombstoned",
    "idempotency_conflict",
  ]),
};

interface RecoveryOptions {
  readonly client: TrustedRouteClient;
  readonly response: unknown;
  readonly declared: DomainRecordType;
  readonly operation: ExternalMutationOperation;
  readonly actionId: string;
  readonly expectedRecordId?: string;
  readonly signal?: AbortSignal;
}

interface RecoveryCustody {
  readonly declaringPluginId: string;
  readonly actionId: string;
  readonly requestDigest: string;
  readonly authorityScopeDigest: string;
}

/**
 * Performs Core's exact one-shot read-only recovery inspection. A non-recovery
 * response returns undefined so the caller can parse the ordinary mutation.
 */
export async function recoverDomainRecordMutationOutcome(
  options: RecoveryOptions,
): Promise<DomainRecordMutationResult | undefined> {
  if (!isOutcomeUnknownResponse(options.response)) return undefined;

  let custody: RecoveryCustody;
  try {
    custody = parseRecoveryCustody(
      options.response,
      options.declared,
      options.actionId,
    );
  } catch {
    throw new DomainRecordMutationOutcomeUnknownError();
  }

  let inspection: unknown;
  try {
    inspection = await options.client.post(INSPECT_ACTION_PATH, {
      body: {
        declaring_plugin_id: custody.declaringPluginId,
        action_id: custody.actionId,
        request_digest: custody.requestDigest,
        authority_scope_digest: custody.authorityScopeDigest,
      },
      signal: options.signal,
      maxResponseBytes: MAX_RESPONSE_BYTES,
    });
  } catch {
    throw new DomainRecordMutationOutcomeUnknownError();
  }

  try {
    return parseCompletedInspection(inspection, custody, options);
  } catch {
    throw new DomainRecordMutationOutcomeUnknownError();
  }
}

export function parseDomainRecordMutation(
  value: unknown,
  declared: DomainRecordType,
  expectedActionId: string,
  expectedRecordId?: string,
): DomainRecordMutationResult {
  const record = requireRecord(value, "Domain record mutation");
  requireKeys(
    record,
    [
      "schema_version",
      "declaring_plugin_id",
      "record_type_id",
      "declaration_digest",
      "action_id",
      "result_state",
      "replayed",
    ],
    ["record_id", "revision", "lifecycle_state", "corpus_revision"],
  );
  requireSchemaVersion(record.schema_version, "Domain record mutation");
  requireTypeIdentity(record, declared);
  const actionId = requireActionId(record.action_id);
  const recordId = record.record_id === undefined
    ? undefined
    : requireRecordId(record.record_id);
  const resultState = requireEnum(
    record.result_state,
    MUTATION_RESULT_STATES,
    "Record mutation result state",
  );
  if (
    actionId !== expectedActionId ||
    (expectedRecordId !== undefined &&
      recordId !== undefined &&
      recordId !== expectedRecordId)
  ) {
    throw new TypeError("Domain record mutation identity is inconsistent.");
  }
  const revision = record.revision === undefined
    ? undefined
    : requireInteger(
      record.revision,
      1,
      Number.MAX_SAFE_INTEGER,
      "Record revision",
    );
  const lifecycleState = record.lifecycle_state === undefined
    ? undefined
    : requireEnum(
      record.lifecycle_state,
      new Set<DomainRecordLifecycleState>(["active", "tombstoned"]),
      "Record lifecycle state",
    );
  const corpusRevision = record.corpus_revision === undefined
    ? undefined
    : requireInteger(
      record.corpus_revision,
      0,
      Number.MAX_SAFE_INTEGER,
      "Domain record corpus revision",
    );
  if (typeof record.replayed !== "boolean") {
    throw new TypeError("Domain record mutation replay marker is invalid.");
  }
  return {
    schemaVersion: 1,
    declaringPluginId: declared.declaringPluginId,
    recordTypeId: declared.recordTypeId,
    declarationDigest: declared.declarationDigest,
    actionId,
    resultState,
    ...(recordId === undefined ? {} : { recordId }),
    ...(revision === undefined ? {} : { revision }),
    ...(lifecycleState === undefined ? {} : { lifecycleState }),
    ...(corpusRevision === undefined ? {} : { corpusRevision }),
    replayed: record.replayed,
  };
}

function isOutcomeUnknownResponse(value: unknown): boolean {
  return typeof value === "object" && value !== null && !Array.isArray(value) &&
    (value as Record<string, unknown>).result_state === "outcome_unknown";
}

function parseRecoveryCustody(
  value: unknown,
  declared: DomainRecordType,
  expectedActionId: string,
): RecoveryCustody {
  const response = requireRecord(value, "Domain record mutation recovery");
  requireKeys(response, ["schema_version", "result_state", "detail", "recovery"]);
  requireSchemaVersion(response.schema_version, "Domain record mutation recovery");
  if (
    response.result_state !== "outcome_unknown" ||
    response.detail !== RECOVERY_DETAIL
  ) {
    throw new TypeError("Domain record mutation recovery is invalid.");
  }

  const recovery = requireRecord(response.recovery, "Domain record mutation recovery");
  requireKeys(recovery, ["method", "path", "request"]);
  if (recovery.method !== "POST" || recovery.path !== INSPECT_ACTION_PATH) {
    throw new TypeError("Domain record mutation recovery route is invalid.");
  }

  const request = requireRecord(recovery.request, "Domain record mutation recovery request");
  requireKeys(request, [
    "declaring_plugin_id",
    "action_id",
    "request_digest",
    "authority_scope_digest",
  ]);
  const declaringPluginId = requireRouteId(
    request.declaring_plugin_id,
    "Recovery declaring plugin identity",
  );
  const actionId = requireActionId(request.action_id);
  const requestDigest = requireMatchingString(
    request.request_digest,
    SHA256_DIGEST,
    "Recovery request digest",
  );
  const authorityScopeDigest = requireMatchingString(
    request.authority_scope_digest,
    SHA256_DIGEST,
    "Recovery authority scope digest",
  );
  if (
    declaringPluginId !== declared.declaringPluginId ||
    actionId !== expectedActionId
  ) {
    throw new TypeError("Domain record mutation recovery identity is inconsistent.");
  }
  return {
    declaringPluginId,
    actionId,
    requestDigest,
    authorityScopeDigest,
  };
}

function parseCompletedInspection(
  value: unknown,
  custody: RecoveryCustody,
  options: RecoveryOptions,
): DomainRecordMutationResult {
  const response = requireRecord(value, "Domain record action inspection");
  requireKeys(
    response,
    [
      "schema_version",
      "declaring_plugin_id",
      "authority_kind",
      "action_id",
      "request_digest",
      "authority_scope_digest",
      "inspection_state",
    ],
    [
      "corpus_revision",
      "original_operation",
      "record_type_id",
      "declaration_digest",
      "result_state",
      "replayed",
      "record",
    ],
  );
  requireSchemaVersion(response.schema_version, "Domain record action inspection");
  const inspectionState = requireEnum(
    response.inspection_state,
    INSPECTION_STATES,
    "Domain record action inspection state",
  );
  if (
    response.declaring_plugin_id !== custody.declaringPluginId ||
    response.authority_kind !== "external_provider" ||
    response.action_id !== custody.actionId ||
    response.request_digest !== custody.requestDigest ||
    response.authority_scope_digest !== custody.authorityScopeDigest ||
    inspectionState !== "completed"
  ) {
    throw new TypeError("Domain record action inspection is not proven complete.");
  }
  if (
    response.original_operation !== options.operation ||
    response.record_type_id !== options.declared.recordTypeId ||
    response.declaration_digest !== options.declared.declarationDigest
  ) {
    throw new TypeError("Domain record action inspection identity is inconsistent.");
  }

  const resultState = requireEnum(
    response.result_state,
    EXTERNAL_RESULT_STATES,
    "Domain record action inspection result state",
  );
  if (!OPERATION_RESULT_STATES[options.operation].has(resultState)) {
    throw new TypeError("Domain record action inspection result is inconsistent.");
  }
  if (typeof response.replayed !== "boolean") {
    throw new TypeError("Domain record action inspection replay marker is invalid.");
  }
  const corpusRevision = requireInteger(
    response.corpus_revision,
    1,
    Number.MAX_SAFE_INTEGER,
    "Domain record action inspection corpus revision",
  );

  const success = resultState === "created" || resultState === "updated" ||
    resultState === "tombstoned";
  const record = response.record === undefined
    ? undefined
    : parseRecoveredRecord(response.record);
  if (success !== (record !== undefined)) {
    throw new TypeError("Domain record action inspection record is inconsistent.");
  }
  if (
    record !== undefined &&
    ((options.expectedRecordId !== undefined &&
      record.recordId !== options.expectedRecordId) ||
      record.lifecycleState !==
        (options.operation === "tombstone" ? "tombstoned" : "active"))
  ) {
    throw new TypeError("Domain record action inspection record identity is inconsistent.");
  }

  return {
    schemaVersion: 1,
    declaringPluginId: options.declared.declaringPluginId,
    recordTypeId: options.declared.recordTypeId,
    declarationDigest: options.declared.declarationDigest,
    actionId: custody.actionId,
    resultState,
    ...(record === undefined
      ? {}
      : {
        recordId: record.recordId,
        revision: record.revision,
        lifecycleState: record.lifecycleState,
      }),
    corpusRevision,
    replayed: response.replayed,
  };
}

function parseRecoveredRecord(value: unknown): {
  readonly recordId: string;
  readonly revision: number;
  readonly lifecycleState: DomainRecordLifecycleState;
} {
  const record = requireRecord(value, "Domain record action inspection record");
  requireKeys(record, [
    "record_id",
    "revision",
    "lifecycle_state",
  ]);
  return {
    recordId: requireRecordId(record.record_id),
    revision: requireInteger(
      record.revision,
      1,
      Number.MAX_SAFE_INTEGER,
      "Record revision",
    ),
    lifecycleState: requireEnum(
      record.lifecycle_state,
      new Set<DomainRecordLifecycleState>(["active", "tombstoned"]),
      "Record lifecycle state",
    ),
  };
}
