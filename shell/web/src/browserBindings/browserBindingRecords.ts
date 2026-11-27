import type { ManagedRuntimeVerificationSubject } from "../bridge/governance/authority/managedRuntimeVerification";
import { preparationReceipt, validPreparationToken, type RecordPreparationReceipt } from "../contracts/plugins/recordPreparation";

export const BROWSER_BINDING_CREDENTIAL_SCHEMA =
  "shell.browser_binding_credential.ecdsa_p256.v2" as const;

const RECORD_SCHEMA = "shell.browser_binding_private_key.v2";

const MANAGED_RUNTIME_HOLD_SCHEMA =
  "shell.managed_runtime_reconciliation_hold.v1";

const MANAGED_RUNTIME_FULL_RESTART_RECOVERY_NOTICE_SCHEMA =
  "shell.managed_runtime_full_restart_recovery_notice.v1";

const MANAGED_RUNTIME_HOLD_SCOPE = "active-installed-binding";

const CANONICAL_UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

const CANONICAL_UUID_V4 =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

const CANONICAL_BASE64URL = /^[A-Za-z0-9_-]+$/;

const PLUGIN_ID = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;

const PLUGIN_VERSION = /^[0-9]+\.[0-9]+\.[0-9]+$/;

const DIGEST = /^sha256:[0-9a-f]{64}$/;

const CANONICAL_LOCAL_TIMESTAMP =
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/;

interface BrowserBindingRecordBase {
  readonly bindingId: string;
  readonly registrationRequestId: string;
  readonly shellOrigin: string;
  readonly credentialSchema: typeof BROWSER_BINDING_CREDENTIAL_SCHEMA;
  readonly publicSpkiBase64url: string;
  readonly privateKey: CryptoKey;
  readonly createdAt: string;
}

export interface PendingBrowserBindingRecord extends BrowserBindingRecordBase {
  readonly state: "pending";
}

export interface ActiveBrowserBindingRecord extends BrowserBindingRecordBase {
  readonly state: "active";
  readonly installationId: string;
  readonly activatedAt: string;
}

export type BrowserBindingRecord =
  | PendingBrowserBindingRecord
  | ActiveBrowserBindingRecord;

export interface ManagedRuntimeHoldRecord {
  readonly holdId: string;
  readonly bindingId: string;
  readonly installationId: string;
  readonly shellOrigin: string;
  readonly supervisorLifetimeId: string;
  readonly runtimeGenerationId: string;
  readonly subject: ManagedRuntimeVerificationSubject;
  readonly preparation?: { readonly monitorToken: string; readonly requestId?: string };
}

export interface ManagedRuntimeRecoveryNoticeRecord {
  readonly noticeId: string;
  readonly bindingId: string;
  readonly installationId: string;
  readonly shellOrigin: string;
  readonly holdId: string;
  readonly heldSupervisorLifetimeId: string;
  readonly heldRuntimeGenerationId: string;
  readonly recoverySupervisorLifetimeId: string;
}

export type ManagedRuntimeHoldInspection =
  | { readonly state: "not_held" }
  | {
      readonly state: "full_restart_recovery_notice_pending";
      readonly notice: ManagedRuntimeRecoveryNoticeRecord;
    }
  | {
      readonly state: "held_same_generation";
      readonly hold: ManagedRuntimeHoldRecord;
    }
  | {
      readonly state: "verification_required";
      readonly hold: ManagedRuntimeHoldRecord;
    }
  | {
      readonly state: "supervisor_restarted";
      readonly hold: ManagedRuntimeHoldRecord;
    }
  | {
      readonly state: "stale_binding_held";
      readonly hold: ManagedRuntimeHoldRecord;
    };

export interface BrowserBindingStore {
  load(shellOrigin: string): Promise<BrowserBindingRecord | undefined>;
  claimPending(
    proposed: PendingBrowserBindingRecord,
  ): Promise<BrowserBindingRecord>;
  promote(
    pending: PendingBrowserBindingRecord,
    installationId: string,
  ): Promise<ActiveBrowserBindingRecord>;
  armManagedRuntimeHold(
    binding: ActiveBrowserBindingRecord,
    supervisorLifetimeId: string,
    runtimeGenerationId: string,
    subject: ManagedRuntimeVerificationSubject,
    preparationToken?: string,
  ): Promise<string>;
  retainPreparationReceipt(binding: ActiveBrowserBindingRecord, holdId: string, supervisorLifetimeId: string, runtimeGenerationId: string, receipt: RecordPreparationReceipt): Promise<void>;
  loadPreparationHold(binding: ActiveBrowserBindingRecord): Promise<ManagedRuntimeHoldRecord | undefined>;
  clearManagedRuntimeHold(
    binding: ActiveBrowserBindingRecord,
    holdId: string,
    supervisorLifetimeId: string,
    runtimeGenerationId: string,
  ): Promise<void>;
  inspectManagedRuntimeHold(
    binding: ActiveBrowserBindingRecord,
    supervisorLifetimeId: string,
    runtimeGenerationId: string,
  ): Promise<ManagedRuntimeHoldInspection>;
  retireManagedRuntimeHoldAfterSupervisorRestart(
    binding: ActiveBrowserBindingRecord,
    holdId: string,
    heldSupervisorLifetimeId: string,
    heldRuntimeGenerationId: string,
    currentSupervisorLifetimeId: string,
  ): Promise<ManagedRuntimeRecoveryNoticeRecord>;
  acknowledgeFullRestartRecoveryNotice(
    binding: ActiveBrowserBindingRecord,
    holdId: string,
    noticeId: string,
    recoverySupervisorLifetimeId: string,
  ): Promise<void>;
  clearIfMatches(bindingId: string): Promise<void>;
}

interface PersistedBase {
  readonly schema: typeof RECORD_SCHEMA;
  readonly version: 2;
  readonly binding_id: string;
  readonly registration_request_id: string;
  readonly shell_origin: string;
  readonly credential_schema: typeof BROWSER_BINDING_CREDENTIAL_SCHEMA;
  readonly public_spki_base64url: string;
  readonly private_key: CryptoKey;
  readonly created_at: string;
}

interface PersistedPending extends PersistedBase {
  readonly state: "pending";
}

interface PersistedActive extends PersistedBase {
  readonly state: "active";
  readonly installation_id: string;
  readonly activated_at: string;
}

interface PersistedManagedRuntimeHold {
  readonly preparation_token?: string;
  readonly preparation_request_id?: string;
  readonly schema: typeof MANAGED_RUNTIME_HOLD_SCHEMA;
  readonly version: 1;
  readonly scope: typeof MANAGED_RUNTIME_HOLD_SCOPE;
  readonly binding_id: string;
  readonly installation_id: string;
  readonly shell_origin: string;
  readonly hold_id: string;
  readonly supervisor_lifetime_id: string;
  readonly runtime_generation_id: string;
  readonly operation: ManagedRuntimeVerificationSubject["operation"];
  readonly plugin_id: string;
  readonly source_discovered: boolean;
  readonly source_version: string | null;
  readonly source_manifest_digest: string | null;
  readonly installed: boolean | null;
  readonly lifecycle_version: string | null;
  readonly lifecycle_state: string | null;
  readonly enabled: boolean | null;
  readonly activated: boolean;
}

interface PersistedManagedRuntimeRecoveryNotice {
  readonly schema: typeof MANAGED_RUNTIME_FULL_RESTART_RECOVERY_NOTICE_SCHEMA;
  readonly version: 1;
  readonly scope: typeof MANAGED_RUNTIME_HOLD_SCOPE;
  readonly binding_id: string;
  readonly installation_id: string;
  readonly shell_origin: string;
  readonly hold_id: string;
  readonly held_supervisor_lifetime_id: string;
  readonly held_runtime_generation_id: string;
  readonly notice_id: string;
  readonly recovery_supervisor_lifetime_id: string;
}

function oneActive(
  values: unknown[],
  shellOrigin: string,
): ActiveBrowserBindingRecord | undefined {
  if (values.length > 1) {
    throw new Error("Browser-binding active custody is ambiguous.");
  }
  return values.length === 0 ? undefined : parseActive(values[0], shellOrigin);
}

function onePending(
  values: unknown[],
  shellOrigin: string,
): PendingBrowserBindingRecord | undefined {
  if (values.length > 1) {
    throw new Error("Browser-binding pending custody is ambiguous.");
  }
  return values.length === 0 ? undefined : parsePending(values[0], shellOrigin);
}

function parsePending(
  value: unknown,
  shellOrigin: string,
): PendingBrowserBindingRecord {
  if (
    !hasExactFields(value, [
      "binding_id",
      "created_at",
      "credential_schema",
      "private_key",
      "public_spki_base64url",
      "registration_request_id",
      "schema",
      "shell_origin",
      "state",
      "version",
    ]) ||
    value.schema !== RECORD_SCHEMA ||
    value.version !== 2 ||
    value.state !== "pending"
  ) {
    throw new Error("Stored pending browser binding is invalid.");
  }
  return requireRecord(
    {
      state: "pending",
      bindingId: requireString(value.binding_id),
      registrationRequestId: requireString(value.registration_request_id),
      shellOrigin: requireString(value.shell_origin),
      credentialSchema: value.credential_schema as typeof BROWSER_BINDING_CREDENTIAL_SCHEMA,
      publicSpkiBase64url: requireString(value.public_spki_base64url),
      privateKey: value.private_key as CryptoKey,
      createdAt: requireString(value.created_at),
    },
    shellOrigin,
  );
}

function parseActive(
  value: unknown,
  shellOrigin: string,
): ActiveBrowserBindingRecord {
  if (
    !hasExactFields(value, [
      "activated_at",
      "binding_id",
      "created_at",
      "credential_schema",
      "installation_id",
      "private_key",
      "public_spki_base64url",
      "registration_request_id",
      "schema",
      "shell_origin",
      "state",
      "version",
    ]) ||
    value.schema !== RECORD_SCHEMA ||
    value.version !== 2 ||
    value.state !== "active"
  ) {
    throw new Error("Stored active browser binding is invalid.");
  }
  return requireRecord(
    {
      state: "active",
      bindingId: requireString(value.binding_id),
      registrationRequestId: requireString(value.registration_request_id),
      shellOrigin: requireString(value.shell_origin),
      credentialSchema: value.credential_schema as typeof BROWSER_BINDING_CREDENTIAL_SCHEMA,
      publicSpkiBase64url: requireString(value.public_spki_base64url),
      privateKey: value.private_key as CryptoKey,
      createdAt: requireString(value.created_at),
      installationId: requireString(value.installation_id),
      activatedAt: requireString(value.activated_at),
    },
    shellOrigin,
  );
}

function toPersistedPending(
  record: PendingBrowserBindingRecord,
): PersistedPending {
  return {
    schema: RECORD_SCHEMA,
    version: 2,
    state: "pending",
    binding_id: record.bindingId,
    registration_request_id: record.registrationRequestId,
    shell_origin: record.shellOrigin,
    credential_schema: record.credentialSchema,
    public_spki_base64url: record.publicSpkiBase64url,
    private_key: record.privateKey,
    created_at: record.createdAt,
  };
}

function toPersistedActive(record: ActiveBrowserBindingRecord): PersistedActive {
  return {
    ...toPersistedPending({ ...record, state: "pending" }),
    state: "active",
    installation_id: record.installationId,
    activated_at: record.activatedAt,
  };
}

function toPersistedManagedRuntimeHold(
  binding: ActiveBrowserBindingRecord,
  holdId: string,
  supervisorLifetimeId: string,
  runtimeGenerationId: string,
  subject: ManagedRuntimeVerificationSubject,
  preparationToken?: string,
): PersistedManagedRuntimeHold {
  if (preparationToken !== undefined && (subject.operation !== "activate" || !validPreparationToken(preparationToken))) {
    throw new Error("Database preparation requires an activation hold.");
  }
  return {
    ...(preparationToken ? { preparation_token: preparationToken } : {}),
    schema: MANAGED_RUNTIME_HOLD_SCHEMA,
    version: 1,
    scope: MANAGED_RUNTIME_HOLD_SCOPE,
    binding_id: binding.bindingId,
    installation_id: binding.installationId,
    shell_origin: binding.shellOrigin,
    hold_id: holdId,
    supervisor_lifetime_id: supervisorLifetimeId,
    runtime_generation_id: runtimeGenerationId,
    operation: subject.operation,
    plugin_id: subject.pluginId,
    source_discovered: subject.sourceDiscovered,
    source_version: subject.sourceVersion,
    source_manifest_digest: subject.sourceManifestDigest,
    installed: subject.installed,
    lifecycle_version: subject.lifecycleVersion,
    lifecycle_state: subject.lifecycleState,
    enabled: subject.enabled,
    activated: subject.activated,
  };
}

function toPersistedManagedRuntimeRecoveryNotice(
  hold: PersistedManagedRuntimeHold,
  noticeId: string,
  recoverySupervisorLifetimeId: string,
): PersistedManagedRuntimeRecoveryNotice {
  return {
    schema: MANAGED_RUNTIME_FULL_RESTART_RECOVERY_NOTICE_SCHEMA,
    version: 1,
    scope: MANAGED_RUNTIME_HOLD_SCOPE,
    binding_id: hold.binding_id,
    installation_id: hold.installation_id,
    shell_origin: hold.shell_origin,
    hold_id: hold.hold_id,
    held_supervisor_lifetime_id: hold.supervisor_lifetime_id,
    held_runtime_generation_id: hold.runtime_generation_id,
    notice_id: noticeId,
    recovery_supervisor_lifetime_id: recoverySupervisorLifetimeId,
  };
}

function parseManagedRuntimeState(
  value: unknown,
):
  | { readonly kind: "hold"; readonly record: PersistedManagedRuntimeHold }
  | {
      readonly kind: "notice";
      readonly record: PersistedManagedRuntimeRecoveryNotice;
    } {
  if (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    (value as { readonly schema?: unknown }).schema ===
      MANAGED_RUNTIME_FULL_RESTART_RECOVERY_NOTICE_SCHEMA
  ) {
    return {
      kind: "notice",
      record: parseManagedRuntimeRecoveryNotice(value),
    };
  }
  return { kind: "hold", record: parseManagedRuntimeHold(value) };
}

function parseManagedRuntimeHold(value: unknown): PersistedManagedRuntimeHold {
  const has = (key: string) => typeof value === "object" && value !== null && Object.hasOwn(value, key);
  if (
    !hasExactFields(value, [
      ...(has("preparation_token") ? ["preparation_token"] : []),
      ...(has("preparation_request_id") ? ["preparation_request_id"] : []),
      "binding_id",
      "activated",
      "enabled",
      "hold_id",
      "installed",
      "installation_id",
      "lifecycle_state",
      "lifecycle_version",
      "operation",
      "plugin_id",
      "runtime_generation_id",
      "schema",
      "scope",
      "shell_origin",
      "source_discovered",
      "source_manifest_digest",
      "source_version",
      "supervisor_lifetime_id",
      "version",
    ]) ||
    value.schema !== MANAGED_RUNTIME_HOLD_SCHEMA ||
    value.version !== 1 ||
    value.scope !== MANAGED_RUNTIME_HOLD_SCOPE ||
    (has("preparation_token") && (value.operation !== "activate" || !validPreparationToken(value.preparation_token))) ||
    (has("preparation_request_id") && !has("preparation_token"))
  ) {
    throw new Error("Stored managed runtime reconciliation hold is invalid.");
  }
  const parsed: PersistedManagedRuntimeHold = {
    ...(validPreparationToken(value.preparation_token) ? { preparation_token: value.preparation_token } : {}),
    ...(has("preparation_request_id") ? { preparation_request_id: preparationReceipt(value.preparation_request_id, value.preparation_token).requestId } : {}),
    schema: MANAGED_RUNTIME_HOLD_SCHEMA,
    version: 1,
    scope: MANAGED_RUNTIME_HOLD_SCOPE,
    binding_id: requireCanonicalUuid(requireString(value.binding_id)),
    installation_id: requireCanonicalUuid(
      requireString(value.installation_id),
    ),
    shell_origin: requireString(value.shell_origin),
    hold_id: requireCanonicalUuid(requireString(value.hold_id)),
    supervisor_lifetime_id: requireCanonicalUuidV4(
      requireString(value.supervisor_lifetime_id),
    ),
    runtime_generation_id: requireCanonicalUuid(
      requireString(value.runtime_generation_id),
    ),
    ...persistedManagedRuntimeVerificationSubject(
      requireManagedRuntimeVerificationSubject({
        operation: value.operation,
        pluginId: value.plugin_id,
        sourceDiscovered: value.source_discovered,
        sourceVersion: value.source_version,
        sourceManifestDigest: value.source_manifest_digest,
        installed: value.installed,
        lifecycleVersion: value.lifecycle_version,
        lifecycleState: value.lifecycle_state,
        enabled: value.enabled,
        activated: value.activated,
      }),
    ),
  };
  requireShellOrigin(parsed.shell_origin);
  return parsed;
}

function parseManagedRuntimeRecoveryNotice(
  value: unknown,
): PersistedManagedRuntimeRecoveryNotice {
  if (
    !hasExactFields(value, [
      "binding_id",
      "held_runtime_generation_id",
      "held_supervisor_lifetime_id",
      "hold_id",
      "installation_id",
      "notice_id",
      "recovery_supervisor_lifetime_id",
      "schema",
      "scope",
      "shell_origin",
      "version",
    ]) ||
    value.schema !== MANAGED_RUNTIME_FULL_RESTART_RECOVERY_NOTICE_SCHEMA ||
    value.version !== 1 ||
    value.scope !== MANAGED_RUNTIME_HOLD_SCOPE
  ) {
    throw new Error(
      "Stored managed runtime full-restart recovery notice is invalid.",
    );
  }
  const parsed: PersistedManagedRuntimeRecoveryNotice = {
    schema: MANAGED_RUNTIME_FULL_RESTART_RECOVERY_NOTICE_SCHEMA,
    version: 1,
    scope: MANAGED_RUNTIME_HOLD_SCOPE,
    binding_id: requireCanonicalUuid(requireString(value.binding_id)),
    installation_id: requireCanonicalUuid(
      requireString(value.installation_id),
    ),
    shell_origin: requireString(value.shell_origin),
    hold_id: requireCanonicalUuid(requireString(value.hold_id)),
    held_supervisor_lifetime_id: requireCanonicalUuidV4(
      requireString(value.held_supervisor_lifetime_id),
    ),
    held_runtime_generation_id: requireCanonicalUuid(
      requireString(value.held_runtime_generation_id),
    ),
    notice_id: requireCanonicalNoticeId(requireString(value.notice_id)),
    recovery_supervisor_lifetime_id: requireCanonicalUuidV4(
      requireString(value.recovery_supervisor_lifetime_id),
    ),
  };
  if (
    parsed.held_supervisor_lifetime_id ===
    parsed.recovery_supervisor_lifetime_id
  ) {
    throw new Error(
      "Stored managed runtime full-restart recovery notice is invalid.",
    );
  }
  requireShellOrigin(parsed.shell_origin);
  return parsed;
}

export function decodeManagedRuntimeHoldRecord(
  value: unknown,
): ManagedRuntimeHoldRecord {
  return managedRuntimeHoldFromPersisted(parseManagedRuntimeHold(value));
}

export function decodeManagedRuntimeRecoveryNoticeRecord(
  value: unknown,
): ManagedRuntimeRecoveryNoticeRecord {
  return managedRuntimeRecoveryNoticeFromPersisted(
    parseManagedRuntimeRecoveryNotice(value),
  );
}

function managedRuntimeHoldFromPersisted(
  persisted: PersistedManagedRuntimeHold,
): ManagedRuntimeHoldRecord {
  return Object.freeze({
    holdId: persisted.hold_id,
    ...(persisted.preparation_token ? { preparation: { monitorToken: persisted.preparation_token, requestId: persisted.preparation_request_id } } : {}),
    bindingId: persisted.binding_id,
    installationId: persisted.installation_id,
    shellOrigin: persisted.shell_origin,
    supervisorLifetimeId: persisted.supervisor_lifetime_id,
    runtimeGenerationId: persisted.runtime_generation_id,
    subject: Object.freeze({
      operation: persisted.operation,
      pluginId: persisted.plugin_id,
      sourceDiscovered: persisted.source_discovered,
      sourceVersion: persisted.source_version,
      sourceManifestDigest: persisted.source_manifest_digest,
      installed: persisted.installed,
      lifecycleVersion: persisted.lifecycle_version,
      lifecycleState: persisted.lifecycle_state,
      enabled: persisted.enabled,
      activated: persisted.activated,
    }),
  });
}

function managedRuntimeRecoveryNoticeFromPersisted(
  persisted: PersistedManagedRuntimeRecoveryNotice,
): ManagedRuntimeRecoveryNoticeRecord {
  return Object.freeze({
    noticeId: persisted.notice_id,
    bindingId: persisted.binding_id,
    installationId: persisted.installation_id,
    shellOrigin: persisted.shell_origin,
    holdId: persisted.hold_id,
    heldSupervisorLifetimeId: persisted.held_supervisor_lifetime_id,
    heldRuntimeGenerationId: persisted.held_runtime_generation_id,
    recoverySupervisorLifetimeId: persisted.recovery_supervisor_lifetime_id,
  });
}

function persistedManagedRuntimeVerificationSubject(
  subject: ManagedRuntimeVerificationSubject,
): Pick<
  PersistedManagedRuntimeHold,
  | "operation"
  | "plugin_id"
  | "source_discovered"
  | "source_version"
  | "source_manifest_digest"
  | "installed"
  | "lifecycle_version"
  | "lifecycle_state"
  | "enabled"
  | "activated"
> {
  return {
    operation: subject.operation,
    plugin_id: subject.pluginId,
    source_discovered: subject.sourceDiscovered,
    source_version: subject.sourceVersion,
    source_manifest_digest: subject.sourceManifestDigest,
    installed: subject.installed,
    lifecycle_version: subject.lifecycleVersion,
    lifecycle_state: subject.lifecycleState,
    enabled: subject.enabled,
    activated: subject.activated,
  };
}

function requireManagedRuntimeVerificationSubject(
  value: unknown,
): ManagedRuntimeVerificationSubject {
  if (
    !hasExactFields(value, [
      "activated",
      "enabled",
      "installed",
      "lifecycleState",
      "lifecycleVersion",
      "operation",
      "pluginId",
      "sourceDiscovered",
      "sourceManifestDigest",
      "sourceVersion",
    ])
  ) {
    throw new Error("Managed runtime verification subject is invalid.");
  }
  const operation = value.operation;
  const pluginId = value.pluginId;
  const sourceVersion = value.sourceVersion;
  const sourceManifestDigest = value.sourceManifestDigest;
  const installed = value.installed;
  const lifecycleVersion = value.lifecycleVersion;
  const lifecycleState = value.lifecycleState;
  const enabled = value.enabled;
  const activated = value.activated;
  const operationIsValid =
    typeof operation === "string" &&
    ["install", "enable", "disable", "activate", "uninstall"].includes(operation);
  const installedLifecycleIsCoherent =
    installed === true &&
    isBoundedText(lifecycleVersion) &&
    PLUGIN_VERSION.test(lifecycleVersion) &&
    typeof lifecycleState === "string" &&
    ["installed", "enabled", "disabled"].includes(lifecycleState) &&
    typeof enabled === "boolean" &&
    enabled === (lifecycleState === "enabled") &&
    typeof activated === "boolean" &&
    (!activated || (lifecycleState === "enabled" && enabled));
  const uninstalledLifecycleIsCoherent =
    installed === false &&
    lifecycleVersion === null &&
    lifecycleState === null &&
    enabled === false &&
    activated === false;
  const operationIsEligible =
    operation === "install" ||
    ((operation === "enable" || operation === "disable" || operation === "uninstall") &&
      installed === true) ||
    (operation === "activate" &&
      installed === true &&
      enabled === true);
  const discoveredSourceIdentityIsCoherent =
    value.sourceDiscovered === true &&
    isBoundedText(sourceVersion) &&
    PLUGIN_VERSION.test(sourceVersion) &&
    typeof sourceManifestDigest === "string" &&
    DIGEST.test(sourceManifestDigest);
  const absentSourceIdentityIsCoherent =
    value.sourceDiscovered === false &&
    sourceVersion === null &&
    sourceManifestDigest === null &&
    installed === true &&
    (operation === "enable" || operation === "disable" || operation === "uninstall");
  if (
    !operationIsValid ||
    !isBoundedText(pluginId) ||
    !PLUGIN_ID.test(pluginId) ||
    (!discoveredSourceIdentityIsCoherent &&
      !absentSourceIdentityIsCoherent) ||
    (!installedLifecycleIsCoherent && !uninstalledLifecycleIsCoherent) ||
    !operationIsEligible
  ) {
    throw new Error("Managed runtime verification subject is invalid.");
  }
  return Object.freeze({
    operation: operation as ManagedRuntimeVerificationSubject["operation"],
    pluginId,
    sourceDiscovered: value.sourceDiscovered as boolean,
    sourceVersion,
    sourceManifestDigest,
    installed,
    lifecycleVersion,
    lifecycleState,
    enabled,
    activated,
  });
}

function requireMatchingActiveCustody(
  value: unknown,
  binding: ActiveBrowserBindingRecord,
): void {
  if (value === undefined) {
    throw new Error("Browser-binding active custody changed.");
  }
  const existing = parseActive(value, binding.shellOrigin);
  if (
    !sameBindingMaterial(existing, binding) ||
    existing.installationId !== binding.installationId ||
    existing.activatedAt !== binding.activatedAt
  ) {
    throw new Error("Browser-binding active custody changed.");
  }
}

function requireRecord<T extends BrowserBindingRecord>(
  record: T,
  shellOrigin: string,
): T {
  if (
    typeof record !== "object" ||
    record === null ||
    (record.state !== "pending" && record.state !== "active") ||
    !CANONICAL_UUID.test(record.bindingId) ||
    !CANONICAL_UUID.test(record.registrationRequestId) ||
    record.bindingId === record.registrationRequestId ||
    record.shellOrigin !== shellOrigin ||
    record.credentialSchema !== BROWSER_BINDING_CREDENTIAL_SCHEMA ||
    !isCanonicalBase64Url(record.publicSpkiBase64url, 91) ||
    !isLocalTimestamp(record.createdAt) ||
    (record.state === "active" &&
      (!CANONICAL_UUID.test(record.installationId) ||
        !isLocalTimestamp(record.activatedAt)))
  ) {
    throw new Error("Stored browser binding is invalid.");
  }
  requireShellOrigin(record.shellOrigin);
  requirePrivateKey(record.privateKey);
  return record;
}

function sameBindingMaterial(
  existing: BrowserBindingRecord,
  pending: BrowserBindingRecordBase,
): boolean {
  return (
    existing.bindingId === pending.bindingId &&
    existing.registrationRequestId === pending.registrationRequestId &&
    existing.shellOrigin === pending.shellOrigin &&
    existing.credentialSchema === pending.credentialSchema &&
    existing.publicSpkiBase64url === pending.publicSpkiBase64url &&
    existing.createdAt === pending.createdAt
  );
}

function requirePrivateKey(key: CryptoKey): void {
  if (
    typeof key !== "object" ||
    key === null ||
    key.type !== "private" ||
    key.extractable ||
    key.usages.length !== 1 ||
    key.usages[0] !== "sign"
  ) {
    throw new Error("Browser-binding private-key custody is invalid.");
  }
  const algorithm = key.algorithm as EcKeyAlgorithm;
  if (algorithm.name !== "ECDSA" || algorithm.namedCurve !== "P-256") {
    throw new Error("Browser-binding private-key custody is invalid.");
  }
}

function requireShellOrigin(value: string): void {
  try {
    const parsed = new URL(value);
    const port = Number(parsed.port);
    if (
      parsed.protocol !== "http:" ||
      parsed.hostname !== "127.0.0.1" ||
      parsed.username !== "" ||
      parsed.password !== "" ||
      parsed.pathname !== "/" ||
      parsed.search !== "" ||
      parsed.hash !== "" ||
      parsed.origin !== value ||
      !Number.isInteger(port) ||
      port < 1 ||
      port > 65_535
    ) {
      throw new Error();
    }
  } catch {
    throw new Error("Browser-binding Shell origin is invalid.");
  }
}

function localTimestamp(value: Date): string {
  if (!(value instanceof Date) || !Number.isFinite(value.getTime())) {
    throw new Error("Browser-binding custody clock is invalid.");
  }
  return value.toISOString();
}

function isLocalTimestamp(value: string): boolean {
  return (
    CANONICAL_LOCAL_TIMESTAMP.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(Date.parse(value)).toISOString() === value
  );
}

function requireCanonicalUuid(value: string): string {
  if (!CANONICAL_UUID.test(value)) {
    throw new Error("Browser-binding identity is invalid.");
  }
  return value;
}

function requireCanonicalUuidV4(value: string): string {
  if (!CANONICAL_UUID_V4.test(value)) {
    throw new Error("Browser-binding supervisor lifetime identity is invalid.");
  }
  return value;
}

function requireCanonicalNoticeId(value: string): string {
  if (!CANONICAL_UUID_V4.test(value)) {
    throw new Error("Managed runtime recovery notice identity is invalid.");
  }
  return value;
}

function isCryptoKeyPair(value: CryptoKey | CryptoKeyPair): value is CryptoKeyPair {
  return "privateKey" in value && "publicKey" in value;
}

function isCanonicalBase64Url(value: string, expectedBytes: number): boolean {
  if (!CANONICAL_BASE64URL.test(value) || value.includes("=")) return false;
  try {
    const bytes = decodeBase64Url(value);
    return bytes.byteLength === expectedBytes && encodeBase64Url(bytes) === value;
  } catch {
    return false;
  }
}

function encodeBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

function decodeBase64Url(value: string): Uint8Array {
  const remainder = value.length % 4;
  if (remainder === 1) throw new Error("invalid base64url");
  const decoded = atob(
    value.replace(/-/g, "+").replace(/_/g, "/") +
      (remainder === 0 ? "" : "=".repeat(4 - remainder)),
  );
  return Uint8Array.from(decoded, (character) => character.charCodeAt(0));
}

function requireString(value: unknown): string {
  if (typeof value !== "string") {
    throw new Error("Stored browser-binding text is invalid.");
  }
  return value;
}

function isBoundedText(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length >= 1 &&
    value.length <= 255 &&
    value === value.trim() &&
    !value.includes("\0")
  );
}

function hasExactFields(
  value: unknown,
  fields: readonly string[],
): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const keys = Object.keys(value).sort();
  const expected = [...fields].sort();
  return (
    keys.length === expected.length &&
    keys.every((key, index) => key === expected[index])
  );
}

export {
  CANONICAL_UUID,
  encodeBase64Url,
  isCryptoKeyPair,
  localTimestamp,
  MANAGED_RUNTIME_HOLD_SCOPE,
  managedRuntimeHoldFromPersisted,
  managedRuntimeRecoveryNoticeFromPersisted,
  oneActive,
  onePending,
  parseManagedRuntimeState,
  parsePending,
  requireCanonicalNoticeId,
  requireCanonicalUuid,
  requireCanonicalUuidV4,
  requireManagedRuntimeVerificationSubject,
  requireMatchingActiveCustody,
  requirePrivateKey,
  requireRecord,
  requireShellOrigin,
  sameBindingMaterial,
  toPersistedActive,
  toPersistedManagedRuntimeHold,
  toPersistedManagedRuntimeRecoveryNotice,
  toPersistedPending,
};
