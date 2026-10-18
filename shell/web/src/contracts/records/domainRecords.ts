export type DomainRecordJsonValue =
  | null
  | boolean
  | number
  | string
  | readonly DomainRecordJsonValue[]
  | DomainRecordDocument;

export interface DomainRecordDocument {
  readonly [member: string]: DomainRecordJsonValue;
}

export type DomainRecordFieldValueKind = "text" | "tags" | "integer";

export type DomainRecordControlKind =
  | "text"
  | "email"
  | "tel"
  | "multiline_text"
  | "tags"
  | "select"
  | "integer"
  | "record_reference";

export type DomainRecordOperation = "create" | "read" | "update" | "delete";

export interface DomainRecordTypeField {
  readonly fieldId: string;
  readonly valueKind: DomainRecordFieldValueKind;
  readonly required: boolean;
  readonly minLength: number;
  readonly maxLength: number;
  readonly maxItems?: number;
  readonly enumValues?: readonly string[];
  readonly minimum?: number;
  readonly maximum?: number;
}

export interface DomainRecordReference {
  readonly fieldId: string;
  readonly targetRecordTypeId: string;
  readonly relationType: string;
}

export interface DomainRecordHistoricalReference {
  readonly recordIdPath: readonly (string | null)[];
  readonly revisionPath: readonly (string | null)[];
  readonly targetRecordTypeId: string;
  readonly relationType: string;
}

export interface DomainRecordPresentationField {
  readonly name: string;
  readonly label: string;
  readonly control: DomainRecordControlKind;
}

export interface DomainRecordPresentation {
  readonly id: string;
  readonly operation: DomainRecordOperation;
  readonly title: string;
  readonly description: string;
  readonly fields: readonly DomainRecordPresentationField[];
  readonly actionLabel?: string;
  readonly confirmation?: string;
}

/**
 * One Core-cross-validated join of an activated record declaration and the
 * same release's inert presentation declarations. The Shell never joins
 * independently drifting plugin metadata.
 */
export interface DomainRecordType {
  readonly declaringPluginId: string;
  readonly recordTypeId: string;
  readonly declarationDigest: string;
  /** Exact durable identities retained from Core's cross-validated catalog. */
  readonly stableBraneType: string;
  readonly versionBraneType: string;
  readonly hasVersionRelationType: string;
  readonly recordSchemaId: string;
  readonly fields: readonly DomainRecordTypeField[];
  readonly references: readonly DomainRecordReference[];
  readonly historicalReferences?: readonly DomainRecordHistoricalReference[];
  readonly presentations: readonly DomainRecordPresentation[];
}

export interface DomainRecordTypeCatalog {
  readonly schemaVersion: 1;
  readonly recordTypes: readonly DomainRecordType[];
}

export type DomainRecordLifecycleState = "active" | "tombstoned";

export interface DomainRecord {
  readonly declaringPluginId: string;
  readonly recordTypeId: string;
  readonly declarationDigest: string;
  readonly recordId: string;
  readonly versionBraneId: string;
  readonly revision: number;
  readonly lifecycleState: DomainRecordLifecycleState;
  readonly label: string;
  readonly summary: string;
  readonly createdEventSequence: number;
  readonly createdAt: string;
  readonly changedEventSequence: number;
  readonly changedAt: string;
  readonly corpusRevision: number;
  readonly document: DomainRecordDocument | null;
}

export interface DomainRecordSummary {
  readonly recordId: string;
  readonly revision: number;
  readonly lifecycleState: DomainRecordLifecycleState;
  readonly label: string;
  readonly summary: string;
  readonly createdEventSequence: number;
  readonly createdAt: string;
  readonly changedEventSequence: number;
  readonly changedAt: string;
}

export interface DomainRecordPage {
  readonly schemaVersion: 1;
  readonly declaringPluginId: string;
  readonly recordTypeId: string;
  readonly declarationDigest: string;
  readonly corpusRevision: number;
  readonly records: readonly DomainRecordSummary[];
  readonly nextCursor?: string;
}

export interface DomainRecordTypeReference {
  readonly declaringPluginId: string;
  readonly recordTypeId: string;
  readonly declarationDigest: string;
}

export interface DomainRecordQueryOptions extends DomainRecordTypeReference {
  readonly limit: number;
  readonly cursor?: string;
  readonly signal?: AbortSignal;
}

/** Equality fence for the dataset observed by the trusted host; never selects authority. */
export interface DomainRecordAuthorityExpectation {
  readonly modeId: string;
  readonly settingsRevision: string | null;
  readonly scopeDigest: string;
}

export interface DomainRecordReadOptions extends DomainRecordTypeReference {
  readonly expectedAuthority?: DomainRecordAuthorityExpectation;
  readonly recordId: string;
  readonly signal?: AbortSignal;
}

export interface DomainRecordCreateOptions extends DomainRecordTypeReference {
  readonly actionId: string;
  readonly document: DomainRecordDocument;
  readonly signal?: AbortSignal;
}

export interface DomainRecordReplaceOptions extends DomainRecordTypeReference {
  readonly expectedAuthority?: DomainRecordAuthorityExpectation;
  readonly actionId: string;
  readonly recordId: string;
  readonly expectedRevision: number;
  readonly document: DomainRecordDocument;
  readonly signal?: AbortSignal;
}

export interface DomainRecordTombstoneOptions extends DomainRecordTypeReference {
  readonly actionId: string;
  readonly recordId: string;
  readonly expectedRevision: number;
  readonly signal?: AbortSignal;
}

export type DomainRecordMutationResultState =
  | "created"
  | "updated"
  | "tombstoned"
  | "not_found"
  | "revision_conflict"
  | "already_tombstoned"
  | "duplicate_completed"
  | "duplicate_in_progress"
  | "duplicate_failed"
  | "idempotency_conflict";

export interface DomainRecordMutationResult extends DomainRecordTypeReference {
  readonly schemaVersion: 1;
  readonly actionId: string;
  readonly resultState: DomainRecordMutationResultState;
  readonly recordId?: string;
  readonly revision?: number;
  readonly lifecycleState?: DomainRecordLifecycleState;
  readonly corpusRevision?: number;
  readonly replayed: boolean;
}

export class DomainRecordAuthorityConflictError extends Error {
  readonly outcome = "conflict" as const;

  constructor() {
    super("Domain-record authority changed. Reopen the record.");
    this.name = "DomainRecordAuthorityConflictError";
  }
}

/**
 * Reports a mutation whose external effect could not be proven even after the
 * trusted Shell performed Core's one bounded read-only recovery inspection.
 * Recovery correlation remains private to the trusted bridge.
 */
export class DomainRecordMutationOutcomeUnknownError extends Error {
  readonly outcome = "outcome_unknown" as const;

  constructor() {
    super(
      "Domain record mutation outcome is unknown. Refresh before deciding whether to retry.",
    );
    this.name = "DomainRecordMutationOutcomeUnknownError";
  }
}

/**
 * Exact trusted-host facade for inert plugin record declarations. It exposes
 * neither bearer credentials nor a generic route/capability/runtime handle.
 */
export interface DomainRecordOperations {
  listDomainRecordTypes(options?: {
    readonly signal?: AbortSignal;
  }): Promise<DomainRecordTypeCatalog>;
  queryDomainRecords(options: DomainRecordQueryOptions): Promise<DomainRecordPage>;
  readDomainRecord(options: DomainRecordReadOptions): Promise<DomainRecord>;
  createDomainRecord(
    options: DomainRecordCreateOptions,
  ): Promise<DomainRecordMutationResult>;
  replaceDomainRecord(
    options: DomainRecordReplaceOptions,
  ): Promise<DomainRecordMutationResult>;
  tombstoneDomainRecord(
    options: DomainRecordTombstoneOptions,
  ): Promise<DomainRecordMutationResult>;
}
