export type DomainRecordAuthorityKind =
  | "core_local"
  | "plugin_local_provider"
  | "external_provider";

export type DomainRecordAuthorityDisclosureCode =
  | "remote_canonical_ownership"
  | "user_owned_remote_egress"
  | "remote_record_mutation"
  | "no_synchronization"
  | "dataset_switch";

export interface DomainRecordAuthorityMode {
  readonly modeId: string;
  readonly kind: DomainRecordAuthorityKind;
  readonly selected: boolean;
  readonly ready: boolean;
  readonly blockerCodes: readonly string[];
}

export interface DomainRecordAuthority {
  readonly pluginId: string;
  readonly pluginVersion: string;
  readonly manifestDigest: string;
  readonly settingsRevision: string | null;
  /** Absent on older hosts; contextual views require the exact current digest. */
  readonly authorityScopeDigest?: string | null;
  readonly selectedModeId: string;
  readonly recordTypeIds: readonly string[];
  readonly disclosureCodes: readonly DomainRecordAuthorityDisclosureCode[];
  readonly modes: readonly DomainRecordAuthorityMode[];
}

export interface DomainRecordAuthorityList {
  readonly authorities: readonly DomainRecordAuthority[];
}

export type DomainRecordAuthorityMutationFailureOutcome =
  | "conflict"
  | "refused"
  | "outcome_unknown";

/**
 * A mode-selection command is never retried automatically. A conflict or
 * refusal is proven not to have changed the requested revision; an unknown
 * result must be reconciled by reading the current Core projection.
 */
export class DomainRecordAuthorityMutationError extends Error {
  readonly outcome: DomainRecordAuthorityMutationFailureOutcome;

  constructor(
    outcome: DomainRecordAuthorityMutationFailureOutcome,
    message: string,
  ) {
    super(message);
    this.name = "DomainRecordAuthorityMutationError";
    this.outcome = outcome;
  }
}

export interface DomainRecordAuthorityOperations {
  listDomainRecordAuthorities(options?: {
    readonly signal?: AbortSignal;
  }): Promise<DomainRecordAuthorityList>;

  inspectDomainRecordAuthority(options: {
    readonly pluginId: string;
    readonly signal?: AbortSignal;
  }): Promise<DomainRecordAuthority>;

  selectExternalDomainRecordAuthority(options: {
    readonly pluginId: string;
    readonly expectedSettingsRevision: string | null;
    readonly modeId: string;
    readonly authorizeExactScope: true;
    readonly signal?: AbortSignal;
  }): Promise<DomainRecordAuthority>;

  selectLocalDomainRecordAuthority(options: {
    readonly pluginId: string;
    readonly expectedSettingsRevision: string | null;
    readonly signal?: AbortSignal;
  }): Promise<DomainRecordAuthority>;
}
