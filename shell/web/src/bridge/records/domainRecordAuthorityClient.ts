import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  DomainRecordAuthorityMutationError,
  type DomainRecordAuthority,
  type DomainRecordAuthorityDisclosureCode,
  type DomainRecordAuthorityKind,
  type DomainRecordAuthorityList,
  type DomainRecordAuthorityMode,
  type DomainRecordAuthorityOperations,
} from "../../contracts/records/domainRecordAuthorities";

const MAX_RESPONSE_BYTES = 524_288;
const MAX_AUTHORITIES = 128;
const MAX_RECORD_TYPES = 64;
const MAX_BLOCKERS = 16;
const IDENTIFIER = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const DISCLOSURE_CODES = Object.freeze([
  "remote_canonical_ownership",
  "user_owned_remote_egress",
  "remote_record_mutation",
  "no_synchronization",
  "dataset_switch",
] as const satisfies readonly DomainRecordAuthorityDisclosureCode[]);
const AUTHORITY_KINDS = new Set<DomainRecordAuthorityKind>([
  "core_local",
  "plugin_local_provider",
  "external_provider",
]);

type InspectOptions = Parameters<
  DomainRecordAuthorityOperations["inspectDomainRecordAuthority"]
>[0];
type ExternalOptions = Parameters<
  DomainRecordAuthorityOperations["selectExternalDomainRecordAuthority"]
>[0];
type LocalOptions = Parameters<
  DomainRecordAuthorityOperations["selectLocalDomainRecordAuthority"]
>[0];

export function createDomainRecordAuthorityOperations(
  client: TrustedRouteClient,
): DomainRecordAuthorityOperations {
  return Object.freeze({
    async listDomainRecordAuthorities(
      options: { signal?: AbortSignal } = {},
    ) {
      return parseDomainRecordAuthorityList(
        await client.get("/api/v1/domain-record-authorities", {
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
    },

    async inspectDomainRecordAuthority(options: InspectOptions) {
      const pluginId = requirePluginId(options.pluginId);
      const projection = parseDomainRecordAuthority(
        await client.get(
          `/api/v1/domain-record-authorities/${encodeURIComponent(pluginId)}`,
          {
            signal: options.signal,
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        ),
      );
      if (projection.pluginId !== pluginId) {
        throw new TypeError("Domain-record authority identity is inconsistent.");
      }
      return projection;
    },

    async selectExternalDomainRecordAuthority(options: ExternalOptions) {
      let pluginId: string;
      let modeId: string;
      let expectedSettingsRevision: string | null;
      try {
        pluginId = requirePluginId(options.pluginId);
        modeId = requireIdentifier(options.modeId, "Authority mode");
        expectedSettingsRevision = requireNullableRevision(
          options.expectedSettingsRevision,
        );
        if (options.authorizeExactScope !== true) {
          throw new TypeError("Exact authority scope was not authorized.");
        }
      } catch (error) {
        throw refusedMutation(error);
      }
      let response: unknown;
      try {
        response = await client.post(
          `/api/v1/domain-record-authorities/${encodeURIComponent(pluginId)}/select-external`,
          {
            body: {
              expected_settings_revision: expectedSettingsRevision,
              mode_id: modeId,
              authorize_exact_scope: true,
            },
            signal: options.signal,
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        );
      } catch (error) {
        throw classifyMutationFailure(error);
      }
      try {
        const projection = parseDomainRecordAuthority(response);
        if (
          projection.pluginId !== pluginId ||
          projection.selectedModeId !== modeId ||
          projection.modes.find((mode) => mode.modeId === modeId)?.kind !==
            "external_provider" ||
          projection.modes.find((mode) => mode.modeId === modeId)?.ready !== true
        ) {
          throw new TypeError("External authority result is inconsistent.");
        }
        return projection;
      } catch {
        throw unknownMutation();
      }
    },

    async selectLocalDomainRecordAuthority(options: LocalOptions) {
      let pluginId: string;
      let expectedSettingsRevision: string | null;
      try {
        pluginId = requirePluginId(options.pluginId);
        expectedSettingsRevision = requireNullableRevision(
          options.expectedSettingsRevision,
        );
      } catch (error) {
        throw refusedMutation(error);
      }
      let response: unknown;
      try {
        response = await client.post(
          `/api/v1/domain-record-authorities/${encodeURIComponent(pluginId)}/select-local`,
          {
            body: { expected_settings_revision: expectedSettingsRevision },
            signal: options.signal,
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        );
      } catch (error) {
        throw classifyMutationFailure(error);
      }
      try {
        const projection = parseDomainRecordAuthority(response);
        const selected = projection.modes.find(
          (mode) => mode.modeId === projection.selectedModeId,
        );
        if (projection.pluginId !== pluginId || selected?.kind !== "core_local") {
          throw new TypeError("Local authority result is inconsistent.");
        }
        return projection;
      } catch {
        throw unknownMutation();
      }
    },
  });
}

export function parseDomainRecordAuthorityList(
  value: unknown,
): DomainRecordAuthorityList {
  const record = exactRecord(
    value,
    ["authorities"],
    "Domain-record authority list response is invalid.",
  );
  const authorities = boundedArray(
    record.authorities,
    0,
    MAX_AUTHORITIES,
    "Domain-record authority list",
  ).map(parseDomainRecordAuthority);
  requireUnique(
    authorities.map((authority) => authority.pluginId),
    "Domain-record authority identities",
  );
  return Object.freeze({ authorities: Object.freeze(authorities) });
}

export function parseDomainRecordAuthority(
  value: unknown,
): DomainRecordAuthority {
  const record = exactRecord(
    value,
    [
      "plugin_id",
      "plugin_version",
      "manifest_digest",
      "settings_revision",
      "selected_mode_id",
      "record_type_ids",
      "disclosure_codes",
      "modes",
      ...(typeof value === "object" && value !== null && "authority_scope_digest" in value
        ? ["authority_scope_digest"] : []),
    ],
    "Domain-record authority response is invalid.",
  );
  const pluginId = requirePluginId(record.plugin_id);
  const pluginVersion = boundedString(
    record.plugin_version,
    1,
    255,
    "Module version",
  );
  const manifestDigest = boundedString(
    record.manifest_digest,
    71,
    71,
    "Manifest digest",
  );
  if (!DIGEST.test(manifestDigest)) {
    throw new TypeError("Manifest digest is invalid.");
  }
  const settingsRevision = requireNullableRevision(record.settings_revision);
  const authorityScopeDigest = record.authority_scope_digest;
  if (authorityScopeDigest !== undefined && authorityScopeDigest !== null &&
      (typeof authorityScopeDigest !== "string" || !DIGEST.test(authorityScopeDigest))) {
    throw new TypeError("Authority scope digest is invalid.");
  }
  const selectedModeId = requireIdentifier(
    record.selected_mode_id,
    "Selected authority mode",
  );
  const recordTypeIds = boundedArray(
    record.record_type_ids,
    1,
    MAX_RECORD_TYPES,
    "Domain-record type identities",
  ).map((item) => requireIdentifier(item, "Domain-record type"));
  requireUnique(recordTypeIds, "Domain-record type identities");
  const disclosureCodes = parseDisclosureCodes(record.disclosure_codes);
  const modes = boundedArray(
    record.modes,
    1,
    8,
    "Domain-record authority modes",
  ).map(parseMode);
  requireUnique(
    modes.map((mode) => mode.modeId),
    "Domain-record authority mode identities",
  );
  const localModes = modes.filter((mode) => mode.kind !== "external_provider");
  const selectedModes = modes.filter((mode) => mode.selected);
  if (
    localModes.length !== 1 ||
    selectedModes.length !== 1 ||
    selectedModes[0]?.modeId !== selectedModeId ||
    (selectedModes[0]?.kind === "external_provider" && settingsRevision === null)
  ) {
    throw new TypeError("Domain-record authority mode projection is inconsistent.");
  }
  return Object.freeze({
    pluginId,
    pluginVersion,
    manifestDigest,
    settingsRevision,
    ...(authorityScopeDigest === undefined ? {} : { authorityScopeDigest }),
    selectedModeId,
    recordTypeIds: Object.freeze(recordTypeIds),
    disclosureCodes,
    modes: Object.freeze(modes),
  });
}

function parseMode(value: unknown): DomainRecordAuthorityMode {
  const record = exactRecord(
    value,
    ["mode_id", "kind", "selected", "ready", "blocker_codes"],
    "Domain-record authority mode response is invalid.",
  );
  const modeId = requireIdentifier(record.mode_id, "Authority mode");
  if (
    typeof record.kind !== "string" ||
    !AUTHORITY_KINDS.has(record.kind as DomainRecordAuthorityKind) ||
    typeof record.selected !== "boolean" ||
    typeof record.ready !== "boolean"
  ) {
    throw new TypeError("Domain-record authority mode response is invalid.");
  }
  const blockerCodes = boundedArray(
    record.blocker_codes,
    0,
    MAX_BLOCKERS,
    "Authority blocker codes",
  ).map((item) => requireIdentifier(item, "Authority blocker"));
  requireUnique(blockerCodes, "Authority blocker codes");
  if (
    record.ready !== (blockerCodes.length === 0) ||
    (record.kind === "core_local" && (!record.ready || blockerCodes.length > 0))
  ) {
    throw new TypeError("Domain-record authority readiness is inconsistent.");
  }
  return Object.freeze({
    modeId,
    kind: record.kind as DomainRecordAuthorityKind,
    selected: record.selected,
    ready: record.ready,
    blockerCodes: Object.freeze(blockerCodes),
  });
}

function parseDisclosureCodes(
  value: unknown,
): readonly DomainRecordAuthorityDisclosureCode[] {
  const items = boundedArray(
    value,
    DISCLOSURE_CODES.length,
    DISCLOSURE_CODES.length,
    "Authority disclosure codes",
  ).map((item) => requireIdentifier(item, "Authority disclosure"));
  requireUnique(items, "Authority disclosure codes");
  if (
    items.some(
      (item) =>
        !DISCLOSURE_CODES.includes(item as DomainRecordAuthorityDisclosureCode),
    )
  ) {
    throw new TypeError("Domain-record authority disclosures are incomplete.");
  }
  return DISCLOSURE_CODES;
}

function classifyMutationFailure(
  error: unknown,
): DomainRecordAuthorityMutationError {
  if (error instanceof DomainRecordAuthorityMutationError) return error;
  if (error instanceof ApiClientError && error.status === 409) {
    return new DomainRecordAuthorityMutationError(
      "conflict",
      "Core has a newer data-authority revision. Refresh before choosing again.",
    );
  }
  if (
    error instanceof ApiClientError &&
    (error.status === 404 || error.status === 422)
  ) {
    return new DomainRecordAuthorityMutationError(
      "refused",
      "Core refused the data-authority selection before it completed.",
    );
  }
  return unknownMutation();
}

function refusedMutation(error: unknown): DomainRecordAuthorityMutationError {
  return new DomainRecordAuthorityMutationError(
    "refused",
    error instanceof Error
      ? error.message
      : "Data-authority selection was refused before transport.",
  );
}

function unknownMutation(): DomainRecordAuthorityMutationError {
  return new DomainRecordAuthorityMutationError(
    "outcome_unknown",
    "The data-authority selection outcome is unknown. Refresh before deciding whether to try again.",
  );
}

function requirePluginId(value: unknown): string {
  const pluginId = boundedString(value, 1, 255, "Module identity");
  if (!IDENTIFIER.test(pluginId)) {
    throw new TypeError("Module identity is invalid.");
  }
  return pluginId;
}

function requireIdentifier(value: unknown, label: string): string {
  const identity = boundedString(value, 1, 255, label);
  if (!IDENTIFIER.test(identity)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return identity;
}

function requireNullableRevision(value: unknown): string | null {
  return value === null
    ? null
    : boundedString(value, 1, 255, "Settings revision");
}

function boundedString(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): string {
  if (
    typeof value !== "string" ||
    value.length < minimum ||
    value.length > maximum ||
    value !== value.trim() ||
    value.includes("\0")
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function boundedArray(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): unknown[] {
  if (
    !Array.isArray(value) ||
    value.length < minimum ||
    value.length > maximum
  ) {
    throw new TypeError(`${label} are invalid.`);
  }
  return value;
}

function requireUnique(values: readonly string[], label: string): void {
  if (new Set(values).size !== values.length) {
    throw new TypeError(`${label} must be unique.`);
  }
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
  const actualKeys = Object.keys(record);
  if (
    actualKeys.length !== expectedKeys.length ||
    !expectedKeys.every((key) => Object.hasOwn(record, key))
  ) {
    throw new TypeError(message);
  }
  return record;
}
