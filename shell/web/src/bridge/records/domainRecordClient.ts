import { DomainRecordAuthorityConflictError } from "../../contracts/records/domainRecords";
import type {
  DomainRecord,
  DomainRecordAuthorityExpectation,
  DomainRecordControlKind,
  DomainRecordLifecycleState,
  DomainRecordMutationResult,
  DomainRecordOperation,
  DomainRecordOperations,
  DomainRecordPage,
  DomainRecordPresentation,
  DomainRecordPresentationField,
  DomainRecordSummary,
  DomainRecordType,
  DomainRecordTypeCatalog,
  DomainRecordTypeField,
} from "../../contracts/records/domainRecords";
import {
  MAX_VALUE_LENGTH,
  optionalUnpaddedScalarString,
  parseDocument,
  parseTopLevelPointer,
  requireActionId,
  requireArray,
  requireDisplayText,
  requireEnum,
  requireInteger,
  requireKeys,
  requireMatchingString,
  requireOpaqueId,
  requireRecord,
  requireRecordId,
  requireRouteId,
  requireScalarString,
  requireSchemaVersion,
  requireTimestamp,
  requireTypeIdentity,
  requireUnique,
  serializeDocument,
  typeKey,
  validatePresentedDocument,
  validateRecordDocument,
} from "./domainRecordContractValidation";
import {
  parseDomainRecordMutation,
  recoverDomainRecordMutationOutcome,
} from "./domainRecordMutationRecovery";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const MAX_RESPONSE_BYTES = 1_048_576;
const MAX_RECORD_TYPES = 32;
const MAX_FIELDS = 32;
const MAX_PRESENTATIONS = 16;
const MAX_OPTIONS = 64;
const MAX_PAGE_ITEMS = 50;
const MAX_LABEL_LENGTH = 160;
const MAX_DESCRIPTION_LENGTH = 1_024;
const MAX_CURSOR_LENGTH = 512;
const MAX_TAG_ITEMS = 64;
const ACCEPTED_MUTATION_STATUSES = [200, 201, 202, 404, 409, 503] as const;
const SHA256_DIGEST = /^sha256:[0-9a-f]{64}$/;
const FIELD_CONTROLS = new Set<DomainRecordControlKind>([
  "text",
  "email",
  "tel",
  "multiline_text",
  "tags",
  "select",
  "integer",
  "record_reference",
]);
const OPERATIONS = new Set<DomainRecordOperation>([
  "create",
  "read",
  "update",
  "delete",
]);

/**
 * Builds fixed domain-record operations inside the trusted-session closure.
 * The returned facade has no raw transport and rejects any type that was not
 * observed in Core's cross-validated activated catalog.
 */
export function createDomainRecordOperations(
  client: TrustedRouteClient,
): DomainRecordOperations {
  let catalogByType = new Map<string, DomainRecordType>();

  function declaredType(
    declaringPluginId: string,
    recordTypeId: string,
    declarationDigest: string,
  ): DomainRecordType {
    requireRouteId(declaringPluginId, "Declaring plugin identity");
    requireRouteId(recordTypeId, "Record type identity");
    const declared = catalogByType.get(typeKey(declaringPluginId, recordTypeId));
    if (
      declared === undefined ||
      requireMatchingString(
        declarationDigest,
        SHA256_DIGEST,
        "Record declaration digest",
      ) !== declared.declarationDigest
    ) {
      throw new TypeError("Domain record type is not in the current activated catalog.");
    }
    return declared;
  }

  const operations: DomainRecordOperations = {
    async listDomainRecordTypes(options = {}): Promise<DomainRecordTypeCatalog> {
      const response = await client.get("/api/v1/domain-record-types", {
        signal: options.signal,
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
      const catalog = parseCatalog(response);
      catalogByType = new Map(
        catalog.recordTypes.map((item) => [
          typeKey(item.declaringPluginId, item.recordTypeId),
          item,
        ]),
      );
      return catalog;
    },

    async queryDomainRecords(options): Promise<DomainRecordPage> {
      const declared = declaredType(
        options.declaringPluginId,
        options.recordTypeId,
        options.declarationDigest,
      );
      const limit = requireInteger(options.limit, 1, MAX_PAGE_ITEMS, "Record limit");
      const cursor = optionalUnpaddedScalarString(
        options.cursor,
        MAX_CURSOR_LENGTH,
        "Record cursor",
      );
      const response = await client.post("/api/v1/domain-records/query", {
        body: {
          declaring_plugin_id: declared.declaringPluginId,
          record_type_id: declared.recordTypeId,
          declaration_digest: declared.declarationDigest,
          limit,
          ...(cursor === undefined ? {} : { cursor }),
        },
        signal: options.signal,
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
      return parsePage(response, declared);
    },

    async readDomainRecord(options): Promise<DomainRecord> {
      const declared = declaredType(
        options.declaringPluginId,
        options.recordTypeId,
        options.declarationDigest,
      );
      const recordId = requireRecordId(options.recordId);
      const response = await client.post("/api/v1/domain-records/read", {
        body: {
          declaring_plugin_id: declared.declaringPluginId,
          record_type_id: declared.recordTypeId,
          declaration_digest: declared.declarationDigest,
          record_id: recordId,
          ...expectedAuthorityBody(options.expectedAuthority),
        },
        signal: options.signal,
        ...(options.expectedAuthority === undefined ? {} : { acceptedStatuses: [409] }),
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
      rejectAuthorityConflict(response);
      return parseRecord(response, declared, recordId);
    },

    async createDomainRecord(options): Promise<DomainRecordMutationResult> {
      const declared = declaredType(
        options.declaringPluginId,
        options.recordTypeId,
        options.declarationDigest,
      );
      const actionId = requireActionId(options.actionId);
      const document = serializeDocument(options.document);
      validatePresentedDocument(document, declared, "create");
      const response = await client.post("/api/v1/domain-records/create", {
        body: {
          declaring_plugin_id: declared.declaringPluginId,
          record_type_id: declared.recordTypeId,
          declaration_digest: declared.declarationDigest,
          action_id: actionId,
          document,
        },
        headers: { "Idempotency-Key": actionId },
        signal: options.signal,
        acceptedStatuses: ACCEPTED_MUTATION_STATUSES,
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
      const recovered = await recoverDomainRecordMutationOutcome({
        client,
        response,
        declared,
        operation: "create",
        actionId,
        signal: options.signal,
      });
      return recovered ?? parseDomainRecordMutation(response, declared, actionId);
    },

    async replaceDomainRecord(options): Promise<DomainRecordMutationResult> {
      const declared = declaredType(
        options.declaringPluginId,
        options.recordTypeId,
        options.declarationDigest,
      );
      const actionId = requireActionId(options.actionId);
      const recordId = requireRecordId(options.recordId);
      const expectedRevision = requireInteger(
        options.expectedRevision,
        1,
        Number.MAX_SAFE_INTEGER,
        "Record revision",
      );
      const document = serializeDocument(options.document);
      validateRecordDocument(document, declared);
      const response = await client.post(
        "/api/v1/domain-records/replace",
        {
          body: {
            declaring_plugin_id: declared.declaringPluginId,
            record_type_id: declared.recordTypeId,
            declaration_digest: declared.declarationDigest,
            action_id: actionId,
            record_id: recordId,
            expected_revision: expectedRevision,
            document,
            ...expectedAuthorityBody(options.expectedAuthority),
          },
          headers: { "Idempotency-Key": actionId },
          signal: options.signal,
          acceptedStatuses: ACCEPTED_MUTATION_STATUSES,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        },
      );
      rejectAuthorityConflict(response);
      const recovered = await recoverDomainRecordMutationOutcome({
        client,
        response,
        declared,
        operation: "replace",
        actionId,
        expectedRecordId: recordId,
        signal: options.signal,
      });
      return recovered ?? parseDomainRecordMutation(
        response,
        declared,
        actionId,
        recordId,
      );
    },

    async tombstoneDomainRecord(options): Promise<DomainRecordMutationResult> {
      const declared = declaredType(
        options.declaringPluginId,
        options.recordTypeId,
        options.declarationDigest,
      );
      const actionId = requireActionId(options.actionId);
      const recordId = requireRecordId(options.recordId);
      const expectedRevision = requireInteger(
        options.expectedRevision,
        1,
        Number.MAX_SAFE_INTEGER,
        "Record revision",
      );
      const response = await client.post(
        "/api/v1/domain-records/tombstone",
        {
          body: {
            declaring_plugin_id: declared.declaringPluginId,
            record_type_id: declared.recordTypeId,
            declaration_digest: declared.declarationDigest,
            action_id: actionId,
            record_id: recordId,
            expected_revision: expectedRevision,
          },
          headers: { "Idempotency-Key": actionId },
          signal: options.signal,
          acceptedStatuses: ACCEPTED_MUTATION_STATUSES,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        },
      );
      const recovered = await recoverDomainRecordMutationOutcome({
        client,
        response,
        declared,
        operation: "tombstone",
        actionId,
        expectedRecordId: recordId,
        signal: options.signal,
      });
      return recovered ?? parseDomainRecordMutation(
        response,
        declared,
        actionId,
        recordId,
      );
    },

  };
  return Object.freeze(operations);
}

function parseCatalog(value: unknown): DomainRecordTypeCatalog {
  const record = requireRecord(value, "Domain record catalog");
  requireKeys(record, ["schema_version", "record_types"]);
  if (record.schema_version !== 1) {
    throw new TypeError("Domain record catalog schema version is unsupported.");
  }
  const items = requireArray(
    record.record_types,
    MAX_RECORD_TYPES,
    "Domain record types",
  ).map(parseRecordType);
  requireUnique(
    items.map((item) => typeKey(item.declaringPluginId, item.recordTypeId)),
    "Domain record catalog contains duplicate type identities.",
  );
  const byType = new Map(
    items.map((item) => [typeKey(item.declaringPluginId, item.recordTypeId), item]),
  );
  for (const item of items) {
    for (const reference of item.references) {
      if (
        !byType.has(typeKey(item.declaringPluginId, reference.targetRecordTypeId))
      ) {
        throw new TypeError(
          "Domain record catalog contains an unavailable reference target.",
        );
      }
    }
  }
  requireUnique(
    items.map((item) => item.recordTypeId),
    "Domain record catalog contains ambiguous semantic type identities.",
  );
  return { schemaVersion: 1, recordTypes: items };
}

function parseRecordType(value: unknown): DomainRecordType {
  const record = requireRecord(value, "Domain record type");
  requireKeys(record, [
    "declaring_plugin_id",
    "declaration_digest",
    "record_type_id",
    "stable_brane_type",
    "version_brane_type",
    "has_version_relation_type",
    "version_content_relation_type",
    "created_event_type",
    "replaced_event_type",
    "tombstoned_event_type",
    "record_schema_id",
    "record_schema",
    "display",
    "semantic_fields",
    "presentations",
  ], ["record_references"]);
  const declaringPluginId = requireRouteId(
    record.declaring_plugin_id,
    "Declaring plugin identity",
  );
  const recordTypeId = requireRouteId(
    record.record_type_id,
    "Record type identity",
  );
  const declarationDigest = requireMatchingString(
    record.declaration_digest,
    SHA256_DIGEST,
    "Record declaration digest",
  );
  const recordSchemaId = requireOpaqueId(
    record.record_schema_id,
    "Record schema identity",
  );
  for (const [value, label] of [
    [record.stable_brane_type, "Stable record brane type"],
    [record.version_brane_type, "Version record brane type"],
    [record.has_version_relation_type, "Record version relation type"],
    [record.version_content_relation_type, "Version content relation type"],
    [record.created_event_type, "Record created event type"],
    [record.replaced_event_type, "Record replaced event type"],
    [record.tombstoned_event_type, "Record tombstoned event type"],
  ] as const) {
    requireRouteId(value, label);
  }
  const schema = parseRecordSchema(record.record_schema);
  parseDisplaySelection(record.display, schema);
  parseFieldSelection(record.semantic_fields, schema, "Semantic fields");
  const references = record.record_references === undefined
    ? []
    : requireArray(
      record.record_references,
      MAX_FIELDS,
      "Domain record references",
    ).map((item) => parseRecordReference(item, schema));
  requireUnique(
    references.map((item) => item.fieldId),
    "Domain record references contain duplicate fields.",
  );
  requireUnique(
    references.map((item) => item.relationType),
    "Domain record references contain duplicate relation identities.",
  );
  const presentations = requireArray(
    record.presentations,
    MAX_PRESENTATIONS,
    "Record presentations",
  ).map((item) => parsePresentation(item, recordTypeId, schema, references));
  requireUnique(
    presentations.map((item) => item.id),
    "Record type contains duplicate presentation identities.",
  );
  requireUnique(
    presentations.map((item) => item.operation),
    "Record type contains duplicate presentation operations.",
  );
  const fieldNames = [
    ...new Set(
      presentations.flatMap((presentation) =>
        presentation.fields.map((field) => field.name)
      ),
    ),
  ];
  const fields = fieldNames.map((fieldName) =>
    parsePresentedRecordField(fieldName, schema)
  );
  return {
    declaringPluginId,
    recordTypeId,
    declarationDigest,
    stableBraneType: requireRouteId(
      record.stable_brane_type,
      "Stable record brane type",
    ),
    versionBraneType: requireRouteId(
      record.version_brane_type,
      "Version record brane type",
    ),
    hasVersionRelationType: requireRouteId(
      record.has_version_relation_type,
      "Record version relation type",
    ),
    recordSchemaId,
    fields,
    references,
    presentations,
  };
}

function parseRecordReference(
  value: unknown,
  schema: ParsedRecordSchema,
): DomainRecordType["references"][number] {
  const record = requireRecord(value, "Domain record reference");
  requireKeys(record, ["field", "target_record_type_id", "relation_type"]);
  const fieldId = requireRouteId(record.field, "Record reference field");
  const property = requireRecord(
    schema.properties[fieldId],
    "Record reference field schema",
  );
  if (property.type !== "string") {
    throw new TypeError("Record references require string schema fields.");
  }
  return {
    fieldId,
    targetRecordTypeId: requireRouteId(
      record.target_record_type_id,
      "Record reference target type",
    ),
    relationType: requireRouteId(
      record.relation_type,
      "Record reference relation type",
    ),
  };
}

interface ParsedRecordSchema {
  readonly properties: Readonly<Record<string, unknown>>;
  readonly required: ReadonlySet<string>;
}

function parseRecordSchema(value: unknown): ParsedRecordSchema {
  const schema = requireRecord(value, "Domain record schema");
  requireKeys(schema, ["type", "additionalProperties", "properties"], ["required"]);
  if (schema.type !== "object" || schema.additionalProperties !== false) {
    throw new TypeError("Domain record schema must be a closed object.");
  }
  const properties = requireRecord(schema.properties, "Domain record properties");
  const propertyEntries = Object.entries(properties);
  if (propertyEntries.length === 0 || propertyEntries.length > MAX_FIELDS) {
    throw new TypeError("Domain record property count is invalid.");
  }
  const required = new Set(
    schema.required === undefined
      ? []
      : requireArray(schema.required, MAX_FIELDS, "Required record fields").map(
        (field) => requireRouteId(field, "Required record field"),
      ),
  );
  const fieldIds = new Set(propertyEntries.map(([fieldId, fieldSchema]) => {
    requireRouteId(fieldId, "Record field identity");
    requireRecord(fieldSchema, "Record field schema");
    return fieldId;
  }));
  if ([...required].some((fieldId) => !fieldIds.has(fieldId))) {
    throw new TypeError("Required record fields are not declared properties.");
  }
  return { properties, required };
}

function parsePresentedRecordField(
  rawFieldId: string,
  schema: ParsedRecordSchema,
): DomainRecordTypeField {
  const fieldId = requireRouteId(rawFieldId, "Record field identity");
  const property = requireRecord(
    schema.properties[fieldId],
    "Presented record field schema",
  );
  if (property.type === "string") {
    requireKeys(property, ["type"], ["minLength", "maxLength", "enum"]);
    const enumCandidates = property.enum === undefined
      ? undefined
      : requireArray(property.enum, MAX_OPTIONS, "Record field enum").map(
        (item) => requireScalarString(
          item,
          1,
          MAX_VALUE_LENGTH,
          "Record field enum value",
        ),
      );
    if (enumCandidates !== undefined && enumCandidates.length === 0) {
      throw new TypeError("Record field enum is empty.");
    }
    const enumMaximum = enumCandidates === undefined
      ? undefined
      : Math.max(...enumCandidates.map((item) => [...item].length));
    const maxLength = property.maxLength === undefined
      ? enumMaximum
      : requireInteger(
        property.maxLength,
        1,
        MAX_VALUE_LENGTH,
        "Record field maximum length",
      );
    if (maxLength === undefined) {
      throw new TypeError("Record field maximum length is missing.");
    }
    const minLength = property.minLength === undefined
      ? 0
      : requireInteger(
        property.minLength,
        0,
        maxLength,
        "Record field minimum length",
      );
    const enumValues = enumCandidates?.map((item) =>
      requireScalarString(
        item,
        minLength,
        maxLength,
        "Record field enum value",
      )
    );
    if (enumValues !== undefined) {
      requireUnique(enumValues, "Record field enum contains duplicate values.");
    }
    return {
      fieldId,
      valueKind: "text",
      required: schema.required.has(fieldId),
      minLength,
      maxLength,
      ...(enumValues === undefined ? {} : { enumValues }),
    };
  }
  if (property.type === "array") {
    requireKeys(property, ["type", "maxItems", "items"]);
    const itemSchema = requireRecord(property.items, "Record list item schema");
    requireKeys(itemSchema, ["type", "maxLength"], ["minLength"]);
    if (itemSchema.type !== "string") {
      throw new TypeError("Record list items must be strings.");
    }
    return {
      fieldId,
      valueKind: "tags",
      required: schema.required.has(fieldId),
      minLength: itemSchema.minLength === undefined
        ? 0
        : requireInteger(
          itemSchema.minLength,
          0,
          requireInteger(
            itemSchema.maxLength,
            1,
            MAX_VALUE_LENGTH,
            "Record list item maximum length",
          ),
          "Record list item minimum length",
        ),
      maxLength: requireInteger(
        itemSchema.maxLength,
        1,
        MAX_VALUE_LENGTH,
        "Record list item maximum length",
      ),
      maxItems: requireInteger(
        property.maxItems,
        1,
        MAX_TAG_ITEMS,
        "Record list maximum items",
      ),
    };
  }
  if (property.type === "integer") {
    requireKeys(property, ["type"], ["minimum", "maximum", "const"]);
    const minimum = property.minimum === undefined
      ? Number.MIN_SAFE_INTEGER
      : requireInteger(
        property.minimum,
        Number.MIN_SAFE_INTEGER,
        Number.MAX_SAFE_INTEGER,
        "Record field minimum",
      );
    const maximum = property.maximum === undefined
      ? Number.MAX_SAFE_INTEGER
      : requireInteger(
        property.maximum,
        minimum,
        Number.MAX_SAFE_INTEGER,
        "Record field maximum",
      );
    return {
      fieldId,
      valueKind: "integer",
      required: schema.required.has(fieldId),
      minLength: 0,
      maxLength: 0,
      minimum,
      maximum,
    };
  }
  throw new TypeError("Domain record field schema is unsupported.");
}

function parseFieldSelection(
  value: unknown,
  schema: ParsedRecordSchema,
  label: string,
): void {
  const known = new Set(Object.keys(schema.properties));
  const selected = requireArray(value, MAX_FIELDS, label).map((field) =>
    parseTopLevelPointer(field, label)
  );
  requireUnique(selected, `${label} contains duplicate fields.`);
  if (selected.some((field) => !known.has(field))) {
    throw new TypeError(`${label} contains an unknown field.`);
  }
}

function parseDisplaySelection(
  value: unknown,
  schema: ParsedRecordSchema,
): void {
  const display = requireRecord(value, "Domain record display selection");
  requireKeys(display, ["label_field", "summary_fields"]);
  const labelField = parseTopLevelPointer(
    display.label_field,
    "Display label field",
  );
  const summaryFields = requireArray(
    display.summary_fields,
    MAX_FIELDS,
    "Display summary fields",
  ).map((field) => parseTopLevelPointer(field, "Display summary field"));
  requireUnique(summaryFields, "Display summary fields contain duplicates.");
  const known = new Set(Object.keys(schema.properties));
  if (!known.has(labelField) || summaryFields.some((field) => !known.has(field))) {
    throw new TypeError("Domain record display selection contains an unknown field.");
  }
}

function parsePresentation(
  value: unknown,
  expectedRecordTypeId: string,
  schema: ParsedRecordSchema,
  references: DomainRecordType["references"],
): DomainRecordPresentation {
  const record = requireRecord(value, "Domain record presentation");
  const operation = requireEnum(
    record.operation,
    OPERATIONS,
    "Presentation operation",
  );
  const common = [
    "id",
    "domain_record_type_id",
    "operation",
    "title",
    "description",
  ];
  if (operation === "create" || operation === "update") {
    requireKeys(record, [...common, "fields", "action_label"]);
  } else if (operation === "read") {
    requireKeys(record, [...common, "fields"]);
  } else {
    requireKeys(record, [...common, "action_label", "confirmation"]);
  }
  const recordTypeId = requireRouteId(
    record.domain_record_type_id,
    "Presentation record type identity",
  );
  if (recordTypeId !== expectedRecordTypeId) {
    throw new TypeError("Presentation record type identity is inconsistent.");
  }
  const presentationFields = operation === "delete"
    ? []
    : requireArray(
      record.fields,
      MAX_FIELDS,
      "Presentation fields",
    ).map((item) => parsePresentationField(item, schema, references));
  requireUnique(
    presentationFields.map((item) => item.name),
    "Presentation contains duplicate fields.",
  );
  const actionLabel = record.action_label === undefined
    ? undefined
    : requireScalarString(
      record.action_label,
      1,
      MAX_LABEL_LENGTH,
      "Presentation action label",
    );
  const confirmation = record.confirmation === undefined
    ? undefined
    : requireScalarString(
      record.confirmation,
      1,
      MAX_DESCRIPTION_LENGTH,
      "Delete confirmation",
    );
  return {
    id: requireRouteId(record.id, "Presentation identity"),
    operation,
    title: requireScalarString(record.title, 1, MAX_LABEL_LENGTH, "Presentation title"),
    description: requireScalarString(
      record.description,
      1,
      MAX_DESCRIPTION_LENGTH,
      "Presentation description",
    ),
    fields: presentationFields,
    ...(actionLabel === undefined ? {} : { actionLabel }),
    ...(confirmation === undefined ? {} : { confirmation }),
  };
}

function parsePresentationField(
  value: unknown,
  schema: ParsedRecordSchema,
  references: DomainRecordType["references"],
): DomainRecordPresentationField {
  const record = requireRecord(value, "Presentation field");
  requireKeys(record, ["name", "label", "control"]);
  const fieldId = requireRouteId(record.name, "Presentation field identity");
  if (!Object.hasOwn(schema.properties, fieldId)) {
    throw new TypeError("Presentation references an unknown record field.");
  }
  const declared = parsePresentedRecordField(fieldId, schema);
  const control = requireEnum(
    record.control,
    FIELD_CONTROLS,
    "Presentation field control",
  );
  if ((control === "tags") !== (declared.valueKind === "tags")) {
    throw new TypeError("Presentation field is inconsistent with the record schema.");
  }
  if ((control === "select") !== (declared.enumValues !== undefined)) {
    throw new TypeError("Select presentation fields require a bounded schema enum.");
  }
  const isReference = references.some((item) => item.fieldId === fieldId);
  if ((control === "record_reference") !== isReference) {
    throw new TypeError(
      "Record reference fields and presentation controls are inconsistent.",
    );
  }
  if ((control === "integer") !== (declared.valueKind === "integer")) {
    throw new TypeError(
      "Integer presentation fields require integer record schemas.",
    );
  }
  return {
    name: fieldId,
    label: requireScalarString(record.label, 1, MAX_LABEL_LENGTH, "Presentation field label"),
    control,
  };
}

function parsePage(value: unknown, declared: DomainRecordType): DomainRecordPage {
  const record = requireRecord(value, "Domain record page");
  requireKeys(
    record,
    [
      "schema_version",
      "declaring_plugin_id",
      "record_type_id",
      "declaration_digest",
      "corpus_revision",
      "records",
    ],
    ["next_cursor"],
  );
  requireSchemaVersion(record.schema_version, "Domain record page");
  requireTypeIdentity(record, declared);
  const records = requireArray(
    record.records,
    MAX_PAGE_ITEMS,
    "Domain records",
  ).map(
    (item) => parseRecordSummary(item),
  );
  requireUnique(
    records.map((item) => item.recordId),
    "Domain record page contains duplicate identities.",
  );
  const nextCursor = optionalUnpaddedScalarString(
    record.next_cursor,
    MAX_CURSOR_LENGTH,
    "Domain record next cursor",
  );
  return {
    schemaVersion: 1,
    declaringPluginId: declared.declaringPluginId,
    recordTypeId: declared.recordTypeId,
    declarationDigest: declared.declarationDigest,
    corpusRevision: requireInteger(
      record.corpus_revision,
      0,
      Number.MAX_SAFE_INTEGER,
      "Domain record corpus revision",
    ),
    records,
    ...(nextCursor === undefined ? {} : { nextCursor }),
  };
}

function parseRecordSummary(value: unknown): DomainRecordSummary {
  const record = requireRecord(value, "Domain record summary");
  requireKeys(record, [
    "record_id",
    "revision",
    "lifecycle_state",
    "label",
    "summary",
    "created_event_sequence",
    "created_at",
    "changed_event_sequence",
    "changed_at",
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
    label: requireDisplayText(record.label, 1, 160, false, "Record label"),
    summary: requireDisplayText(record.summary, 0, 512, true, "Record summary"),
    createdEventSequence: requireInteger(
      record.created_event_sequence,
      1,
      Number.MAX_SAFE_INTEGER,
      "Record created event sequence",
    ),
    createdAt: requireTimestamp(record.created_at, "Record creation time"),
    changedEventSequence: requireInteger(
      record.changed_event_sequence,
      1,
      Number.MAX_SAFE_INTEGER,
      "Record changed event sequence",
    ),
    changedAt: requireTimestamp(record.changed_at, "Record change time"),
  };
}

function parseRecord(
  value: unknown,
  declared: DomainRecordType,
  expectedRecordId?: string,
): DomainRecord {
  const record = requireRecord(value, "Domain record");
  requireKeys(record, [
    "schema_version",
    "declaring_plugin_id",
    "record_type_id",
    "declaration_digest",
    "corpus_revision",
    "version_brane_id",
    "record",
    "document",
  ]);
  requireSchemaVersion(record.schema_version, "Domain record");
  requireTypeIdentity(record, declared);
  const display = parseRecordSummary(record.record);
  const recordId = display.recordId;
  if (expectedRecordId !== undefined && recordId !== expectedRecordId) {
    throw new TypeError("Domain record response identity is inconsistent.");
  }
  const document = record.document === null ? null : parseDocument(record.document);
  if (
    (display.lifecycleState === "active" && document === null) ||
    (display.lifecycleState === "tombstoned" && document !== null)
  ) {
    throw new TypeError("Domain record lifecycle content is inconsistent.");
  }
  return {
    declaringPluginId: declared.declaringPluginId,
    recordTypeId: declared.recordTypeId,
    declarationDigest: declared.declarationDigest,
    recordId,
    versionBraneId: requireRecordId(record.version_brane_id),
    revision: display.revision,
    lifecycleState: display.lifecycleState,
    label: display.label,
    summary: display.summary,
    createdEventSequence: display.createdEventSequence,
    createdAt: display.createdAt,
    changedEventSequence: display.changedEventSequence,
    changedAt: display.changedAt,
    corpusRevision: requireInteger(
      record.corpus_revision,
      0,
      Number.MAX_SAFE_INTEGER,
      "Domain record corpus revision",
    ),
    document,
  };
}

function expectedAuthorityBody(expected: DomainRecordAuthorityExpectation | undefined) {
  if (expected === undefined) return {};
  const settingsRevision = expected.settingsRevision === null
    ? null
    : requireScalarString(expected.settingsRevision, 1, 255, "Authority settings revision");
  return {
    expected_authority: {
      mode_id: requireRouteId(expected.modeId, "Authority mode"),
      settings_revision: settingsRevision,
      scope_digest: requireMatchingString(expected.scopeDigest, SHA256_DIGEST, "Authority scope digest"),
    },
  };
}

function rejectAuthorityConflict(response: unknown): void {
  if (
    typeof response === "object" && response !== null && "detail" in response &&
    response.detail === "Domain-record authority changed. Reopen the record."
  ) {
    throw new DomainRecordAuthorityConflictError();
  }
}
