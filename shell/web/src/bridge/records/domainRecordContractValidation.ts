import type {
  DomainRecordDocument,
  DomainRecordJsonValue,
  DomainRecordType,
  DomainRecordTypeField,
} from "../../contracts/records/domainRecords";

const MAX_ID_LENGTH = 255;
export const MAX_VALUE_LENGTH = 32_768;
const MAX_DOCUMENT_DEPTH = 8;
const MAX_DOCUMENT_NODES = 2_048;
const MAX_DOCUMENT_MEMBERS = 128;
const ACTION_ID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const ROUTE_ID = /^[a-z0-9](?:[a-z0-9._-]{0,254})$/;

/**
 * Validate the catalog's available field constraints without requiring an
 * inert form. The catalog contains presentation fields, not the full schema:
 * other JSON members remain intact and Core validates the complete document.
 */
export function validateRecordDocument(
  document: DomainRecordDocument,
  declared: DomainRecordType,
): void {
  for (const field of declared.fields) {
    if (field.required && !Object.hasOwn(document, field.fieldId)) {
      throw new TypeError(`Required domain record field ${field.fieldId} is missing.`);
    }
    if (Object.hasOwn(document, field.fieldId)) serializeFieldValue(document[field.fieldId], field);
  }
}

export function validatePresentedDocument(
  document: DomainRecordDocument,
  declared: DomainRecordType,
  operation: "create" | "update",
): void {
  const known = new Map(declared.fields.map((field) => [field.fieldId, field]));
  const presentation = declared.presentations.find(
    (candidate) => candidate.operation === operation,
  );
  if (presentation === undefined) {
    throw new TypeError(`Domain record ${operation} presentation is unavailable.`);
  }
  for (const field of presentation.fields) {
    const schemaField = known.get(field.name);
    if (schemaField === undefined) {
      throw new TypeError("Domain record presentation field is unavailable.");
    }
    if (schemaField.required && !Object.hasOwn(document, field.name)) {
      throw new TypeError(`Required domain record field ${field.label} is missing.`);
    }
    if (Object.hasOwn(document, field.name)) {
      serializeFieldValue(document[field.name], schemaField);
    }
  }
}

function serializeFieldValue(
  value: unknown,
  field: DomainRecordTypeField,
): string | string[] | number {
  if (field.valueKind === "text") {
    const result = requireScalarString(
      value,
      Math.max(field.required ? 1 : 0, field.minLength),
      field.maxLength,
      "Record field value",
    );
    if (field.enumValues !== undefined && !field.enumValues.includes(result)) {
      throw new TypeError("Record field value is not in the declared enum.");
    }
    return result;
  }
  if (field.valueKind === "integer") {
    return requireInteger(
      value,
      field.minimum ?? Number.MIN_SAFE_INTEGER,
      field.maximum ?? Number.MAX_SAFE_INTEGER,
      "Record integer value",
    );
  }
  const items = requireArray(value, field.maxItems ?? 0, "Record list value").map(
    (item) => requireScalarString(item, 1, field.maxLength, "Record list item"),
  );
  requireUnique(items, "Record list value contains duplicate items.");
  if (field.required && items.length === 0) {
    throw new TypeError("Required record list value is empty.");
  }
  return items;
}

export function serializeDocument(
  value: DomainRecordDocument,
): DomainRecordDocument {
  return parseDocument(value);
}

export function parseDocument(value: unknown): DomainRecordDocument {
  const budget = { nodes: 0 };
  const parsed = parseJsonValue(value, 0, budget);
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new TypeError("Domain record document must be an object.");
  }
  return parsed as DomainRecordDocument;
}

function parseJsonValue(
  value: unknown,
  depth: number,
  budget: { nodes: number },
): DomainRecordJsonValue {
  budget.nodes += 1;
  if (budget.nodes > MAX_DOCUMENT_NODES || depth > MAX_DOCUMENT_DEPTH) {
    throw new TypeError("Domain record document is too complex.");
  }
  if (value === null || typeof value === "boolean") return value;
  if (typeof value === "number") {
    if (!Number.isFinite(value)) {
      throw new TypeError("Domain record document number is invalid.");
    }
    return value;
  }
  if (typeof value === "string") {
    return requireScalarString(value, 0, MAX_VALUE_LENGTH, "Record document string");
  }
  if (Array.isArray(value)) {
    if (value.length > MAX_DOCUMENT_MEMBERS) {
      throw new TypeError("Domain record document array is too large.");
    }
    return value.map((item) => parseJsonValue(item, depth + 1, budget));
  }
  const record = requireRecord(value, "Domain record document member");
  const entries = Object.entries(record);
  if (entries.length > MAX_DOCUMENT_MEMBERS) {
    throw new TypeError("Domain record document object is too large.");
  }
  const result: Record<string, DomainRecordJsonValue> = {};
  for (const [key, member] of entries) {
    const safeKey = requireUnpaddedScalarString(
      key,
      1,
      MAX_ID_LENGTH,
      "Record document member name",
    );
    // JSON members are data, including a literal "__proto__" member. Ordinary
    // assignment would reinterpret that key and silently change the document.
    Object.defineProperty(result, safeKey, {
      value: parseJsonValue(member, depth + 1, budget),
      enumerable: true,
      configurable: true,
      writable: true,
    });
  }
  return result;
}

export function requireTypeIdentity(
  record: Record<string, unknown>,
  declared: DomainRecordType,
): void {
  if (
    record.declaring_plugin_id !== declared.declaringPluginId ||
    record.record_type_id !== declared.recordTypeId ||
    record.declaration_digest !== declared.declarationDigest
  ) {
    throw new TypeError("Domain record type identity is inconsistent.");
  }
}

export function typeKey(
  declaringPluginId: string,
  recordTypeId: string,
): string {
  return JSON.stringify([declaringPluginId, recordTypeId]);
}

export function requireRecord(
  value: unknown,
  label: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as Record<string, unknown>;
}

export function requireKeys(
  record: Record<string, unknown>,
  required: readonly string[],
  optional: readonly string[] = [],
): void {
  const allowed = new Set([...required, ...optional]);
  if (
    !required.every((key) => Object.hasOwn(record, key)) ||
    Object.keys(record).some((key) => !allowed.has(key))
  ) {
    throw new TypeError("Domain record response shape is invalid.");
  }
}

export function requireArray(
  value: unknown,
  maximum: number,
  label: string,
): readonly unknown[] {
  if (!Array.isArray(value) || value.length > maximum) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

export function requireUnique(
  values: readonly string[],
  message: string,
): void {
  if (new Set(values).size !== values.length) throw new TypeError(message);
}

export function requireRouteId(value: unknown, label: string): string {
  const result = requireUnpaddedScalarString(value, 1, MAX_ID_LENGTH, label);
  if (!ROUTE_ID.test(result)) throw new TypeError(`${label} is invalid.`);
  return result;
}

export function requireOpaqueId(value: unknown, label: string): string {
  return requireUnpaddedScalarString(value, 1, MAX_ID_LENGTH, label);
}

export function requireActionId(value: unknown): string {
  if (typeof value !== "string" || !ACTION_ID.test(value)) {
    throw new TypeError("Domain record action identity is invalid.");
  }
  return value;
}

export function requireRecordId(value: unknown): string {
  if (typeof value !== "string" || !ACTION_ID.test(value)) {
    throw new TypeError("Domain record identity is invalid.");
  }
  return value;
}

export function requireMatchingString(
  value: unknown,
  pattern: RegExp,
  label: string,
): string {
  if (typeof value !== "string" || !pattern.test(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

export function requireEnum<T extends string>(
  value: unknown,
  allowed: ReadonlySet<T>,
  label: string,
): T {
  if (typeof value !== "string" || !allowed.has(value as T)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as T;
}

export function requireInteger(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): number {
  if (
    typeof value !== "number" ||
    !Number.isSafeInteger(value) ||
    value < minimum ||
    value > maximum
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

export function requireTimestamp(value: unknown, label: string): string {
  const result = requireScalarString(value, 1, 64, label);
  if (!Number.isFinite(Date.parse(result))) throw new TypeError(`${label} is invalid.`);
  return result;
}

export function requireScalarString(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): string {
  if (typeof value !== "string") throw new TypeError(`${label} is invalid.`);
  let count = 0;
  for (const character of value) {
    const codePoint = character.codePointAt(0);
    if (
      codePoint === undefined ||
      (codePoint >= 0xd800 && codePoint <= 0xdfff)
    ) {
      throw new TypeError(`${label} is invalid.`);
    }
    count += 1;
    if (count > maximum) throw new TypeError(`${label} is invalid.`);
  }
  if (count < minimum) throw new TypeError(`${label} is invalid.`);
  return value;
}

export function requireDisplayText(
  value: unknown,
  minimum: number,
  maximum: number,
  allowHostSeparators: boolean,
  label: string,
): string {
  const result = requireScalarString(value, minimum, maximum, label);
  if (result.normalize("NFC") !== result) throw new TypeError(`${label} is invalid.`);
  for (const character of result) {
    if (allowHostSeparators && character === "\n") continue;
    if (character !== " " && /[\p{C}\p{Z}]/u.test(character)) {
      throw new TypeError(`${label} is invalid.`);
    }
  }
  return result;
}

function requireUnpaddedScalarString(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): string {
  const result = requireScalarString(value, minimum, maximum, label);
  const scalars = [...result];
  if (
    isContractPadding(scalars[0]?.codePointAt(0)) ||
    isContractPadding(scalars.at(-1)?.codePointAt(0))
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return result;
}

export function optionalUnpaddedScalarString(
  value: unknown,
  maximum: number,
  label: string,
): string | undefined {
  return value === undefined
    ? undefined
    : requireUnpaddedScalarString(value, 1, maximum, label);
}

function isContractPadding(codePoint: number | undefined): boolean {
  return (
    codePoint !== undefined &&
    ((codePoint >= 0x0009 && codePoint <= 0x000d) ||
      (codePoint >= 0x001c && codePoint <= 0x0020) ||
      codePoint === 0x0085 ||
      codePoint === 0x00a0 ||
      codePoint === 0x1680 ||
      (codePoint >= 0x2000 && codePoint <= 0x200a) ||
      codePoint === 0x2028 ||
      codePoint === 0x2029 ||
      codePoint === 0x202f ||
      codePoint === 0x205f ||
      codePoint === 0x3000)
  );
}

export function requireSchemaVersion(value: unknown, label: string): void {
  if (value !== 1) throw new TypeError(`${label} schema version is unsupported.`);
}

export function parseTopLevelPointer(value: unknown, label: string): string {
  const pointer = requireUnpaddedScalarString(value, 2, MAX_ID_LENGTH, label);
  if (!pointer.startsWith("/") || pointer.indexOf("/", 1) !== -1) {
    throw new TypeError(`${label} must be one top-level JSON Pointer.`);
  }
  const decoded = pointer.slice(1).replace(/~1/gu, "/").replace(/~0/gu, "~");
  if (decoded.includes("~") || decoded.includes("/")) {
    // Record property identities use the manifest identity vocabulary, so an
    // escaped nested separator cannot be smuggled into a presentation field.
    throw new TypeError(`${label} is invalid.`);
  }
  return requireRouteId(decoded, label);
}
