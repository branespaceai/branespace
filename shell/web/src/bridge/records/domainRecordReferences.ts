import type {
  DomainRecordHistoricalReference, DomainRecordReference,
} from "../../contracts/records/domainRecords";
import {
  requireArray, requireInteger, requireKeys, requireRecord, requireRouteId,
  requireScalarString,
} from "./domainRecordContractValidation";

type Reference = DomainRecordReference | DomainRecordHistoricalReference;

function path(value: unknown): readonly (string | null)[] {
  const parts = requireArray(value, 16, "Historical reference path").map((part) => {
    if (part === null) return null;
    const name = requireScalarString(part, 1, 128, "Reference path field");
    if (new TextEncoder().encode(name).length > 128) throw new TypeError("Reference path field is too long.");
    return name;
  });
  if (parts.length === 0 || parts.at(-1) === null) throw new TypeError("Historical reference leaf is invalid.");
  return parts;
}

export function parseRecordReference(value: unknown, schema: { readonly properties: Readonly<Record<string, unknown>>; readonly required: ReadonlySet<string> }): Reference {
  const properties = schema.properties;
  const record = requireRecord(value, "Domain record reference");
  const identity = {
    targetRecordTypeId: requireRouteId(record.target_record_type_id, "Record reference target type"),
    relationType: requireRouteId(record.relation_type, "Record reference relation type"),
  };
  if (!Object.hasOwn(record, "record_id_path")) {
    requireKeys(record, ["field", "target_record_type_id", "relation_type"]);
    const fieldId = requireRouteId(record.field, "Record reference field");
    if (requireRecord(properties[fieldId], "Reference field schema").type !== "string") {
      throw new TypeError("Record references require string schema fields.");
    }
    return { fieldId, ...identity };
  }
  requireKeys(record, ["record_id_path", "revision_path", "target_record_type_id", "relation_type"]);
  const recordIdPath = path(record.record_id_path);
  const revisionPath = path(record.revision_path);
  if (JSON.stringify(recordIdPath.slice(0, -1)) !== JSON.stringify(revisionPath.slice(0, -1)) ||
      recordIdPath.at(-1) === revisionPath.at(-1)) {
    throw new TypeError("Historical ID and revision require distinct fields in one object.");
  }
  let node: Record<string, unknown> = { type: "object", properties, required: [...schema.required] };
  for (const part of recordIdPath.slice(0, -1)) {
    if (part === null) {
      if (node.type !== "array") throw new TypeError("Historical path does not identify an array.");
      requireInteger(node.maxItems, 0, 10_000, "Historical array bound");
      node = requireRecord(node.items, "Historical array item");
    } else {
      if (node.type !== "object") throw new TypeError("Historical path does not identify an object.");
      node = requireRecord(requireRecord(node.properties, "Historical object fields")[part], "Historical path field");
    }
  }
  if (node.type !== "object") throw new TypeError("Historical reference parent must be an object.");
  const fields = requireRecord(node.properties, "Historical object fields");
  const idField = recordIdPath.at(-1) as string;
  const revisionField = revisionPath.at(-1) as string;
  const idSchema = requireRecord(fields[idField], "Historical ID schema");
  const revisionSchema = requireRecord(fields[revisionField], "Historical revision schema");
  const required = requireArray(node.required, 128, "Historical required fields");
  if (idSchema.type !== "string" || revisionSchema.type !== "integer" ||
      typeof revisionSchema.minimum !== "number" || revisionSchema.minimum < 1 ||
      !required.includes(idField) || !required.includes(revisionField)) {
    throw new TypeError("Historical references require a complete typed ID/revision pair.");
  }
  return { recordIdPath, revisionPath, ...identity };
}
