import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import type { DomainRecordDocument } from "../../contracts/records/domainRecords";
import { canonicalJsonV1Bytes, presentationJsonByteLength, type CanonicalJsonValue } from "../../presenter/canonicalJson";

export const SANDBOX_VIEW_PROTOCOL = "branespace.sandbox_view.bridge.v1";
export const SANDBOX_VIEW_PROTOCOL_V2 = "branespace.sandbox_view.bridge.v2";
export const SANDBOX_VIEW_PROTOCOL_V4 = "branespace.sandbox_view.bridge.v4";
export const SANDBOX_VIEW_PROTOCOL_V3 = "branespace.sandbox_view.bridge.v3";
export const SANDBOX_VIEW_PROTOCOL_V5 = "branespace.sandbox_view.bridge.v5";
export const SANDBOX_VIEW_PROTOCOL_V6 = "branespace.sandbox_view.bridge.v6";
export const SANDBOX_VIEW_PROTOCOL_V7 = "branespace.sandbox_view.bridge.v7";
function isAppProtocol(protocol: unknown): boolean {
  return protocol === SANDBOX_VIEW_PROTOCOL_V5 || protocol === SANDBOX_VIEW_PROTOCOL_V6;
}
export const SANDBOX_VIEW_HOST_PROTOCOL = "branespace.sandbox_view.host.v1";
const MAX_MESSAGE_BYTES = 1_048_576;
const MAX_REQUEST_ID_LENGTH = 128;
const MAX_CURSOR_LENGTH = 512;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const ROUTE_ID = /^[a-z0-9](?:[a-z0-9._-]{0,254})$/;
const MIME_TOKEN = "[!#$%&'*+.^_`|~0-9A-Za-z-]+";
// File metadata is bounded before matching; parameters (including charset)
// are ordinary Blob type hints, never network headers or execution authority.
const FILE_MEDIA_TYPE = new RegExp("^" + MIME_TOKEN + "/" + MIME_TOKEN +
  '(?: *; *' + MIME_TOKEN + '=(?:' + MIME_TOKEN + '|"(?:[\\x20-\\x21\\x23-\\x5b\\x5d-\\x7e]|\\\\[\\x20-\\x7e])*"))* *$');

const METHODS = new Set<SandboxViewMethod>([
  "files.open",
  "files.save",
  "files.export",
  "files.release",
  "assets.read",
  "host.appearance.subscribe",
  "context.read",
  "domain_records.propose_update",
  "plugin.operation",
  "domain_records.query",
  "domain_records.read",
  "domain_records.present_create",
  "domain_records.present_update",
  "domain_records.present_delete",
]);

export type SandboxViewMethod =
  | "files.open"
  | "files.save"
  | "files.export"
  | "files.release"
  | "assets.read"
  | "host.appearance.subscribe"
  | "context.read"
  | "domain_records.propose_update"
  | "plugin.operation"
  | "domain_records.query"
  | "domain_records.read"
  | "domain_records.present_create"
  | "domain_records.present_update"
  | "domain_records.present_delete";

export type ParsedRequest = RecordRequest | OperationRequest | ContextReadRequest | RecordProposalRequest | AppearanceSubscriptionRequest | FilesRequest | AssetReadRequest;
export type FilesRequest = FilesOpenRequest | FilesWriteRequest | FilesReleaseRequest;
interface FilesReleaseRequest {
  readonly requestId: string;
  readonly method: "files.release";
  readonly target: string;
}
interface FilesOpenRequest {
  readonly requestId: string;
  readonly method: "files.open";
}
type FilesWriteRequest = FilesWriteFields & (
  { readonly method: "files.save" } | { readonly method: "files.export" }
);
interface FilesWriteFields {
  readonly requestId: string;
  readonly name: string;
  readonly mediaType: string;
  readonly blob: Blob;
  readonly target?: string;
}
interface AssetReadRequest {
  readonly requestId: string;
  readonly method: "assets.read";
  readonly resourceId: string;
}
interface AppearanceSubscriptionRequest {
  readonly requestId: string;
  readonly method: "host.appearance.subscribe";
}
interface ContextReadRequest {
  readonly requestId: string;
  readonly method: "context.read";
  readonly includeRecordLabels?: true;
}
interface RecordProposalRequest {
  readonly requestId: string;
  readonly method: "domain_records.propose_update";
  readonly expectedRevision: number;
  readonly document: DomainRecordDocument;
}
interface OperationRequest {
  readonly requestId: string;
  readonly method: "plugin.operation";
  readonly operationId: string;
  readonly payload: Readonly<Record<string, JsonValue>>;
}
interface RecordRequest {
  readonly requestId: string;
  readonly method: Exclude<SandboxViewMethod, "plugin.operation" | "context.read" | "domain_records.propose_update" | "host.appearance.subscribe" | "files.open" | "files.save" | "files.export" | "files.release" | "assets.read">;
  readonly recordTypeId: string;
  readonly limit?: number;
  readonly cursor?: string;
  readonly recordId?: string;
}

export function parseRequest(value: unknown, mountNonce: string, protocol = SANDBOX_VIEW_PROTOCOL): ParsedRequest {
  const record = requireObject(value);
  if (isAppProtocol(protocol)) acceptV5RequestSequence(record.request_id, 0);
  const method = requireEnum(record.method, METHODS);
  if (protocol === SANDBOX_VIEW_PROTOCOL_V7 && method !== "context.read" && method !== "host.appearance.subscribe") throw new TypeError();
  if (method === "files.open" || method === "files.save" || method === "files.export" || method === "files.release" || method === "assets.read") {
    const common = ["protocol", "kind", "mount_nonce", "request_id", "method"];
    requireExactKeys(record, [...common,
      ...(method === "assets.read" ? ["resource_id"] : method === "files.release" ? ["target"] : method === "files.open" ? [] : ["name", "media_type", "blob"])],
    method === "files.save" ? ["target"] : []);
    if (!isAppProtocol(protocol) || record.protocol !== protocol || record.kind !== "request" ||
        record.mount_nonce !== mountNonce || !messageWithinBound(record)) throw new TypeError();
    const requestId = requireText(record.request_id, 1, MAX_REQUEST_ID_LENGTH);
    if (method === "files.open") return { method, requestId };
    if (method === "files.release") return { method, requestId, target: requireUnpaddedText(record.target, 1, 128) };
    if (method === "assets.read") return { method, requestId, resourceId: requireMatchingText(record.resource_id, ROUTE_ID) };
    const name = requireText(record.name, 1, 255);
    if (name === "." || name === ".." || /[/\\\u0000-\u001f\u007f]/.test(name)) throw new TypeError();
    const mediaType = requireText(record.media_type, 1, 255);
    if (/[^\x20-\x7e]/.test(mediaType) || !FILE_MEDIA_TYPE.test(mediaType)) throw new TypeError();
    return { method, requestId, name, mediaType, blob: requireBlob(record.blob),
      ...(record.target === undefined ? {} : { target: requireUnpaddedText(record.target, 1, 128) }) };
  }
  if (method === "host.appearance.subscribe") {
    requireExactKeys(record, ["protocol", "kind", "mount_nonce", "request_id", "method"]);
    if (record.protocol !== protocol || record.kind !== "request" || record.mount_nonce !== mountNonce)
      throw new TypeError();
    return { method, requestId: requireText(record.request_id, 1, MAX_REQUEST_ID_LENGTH) };
  }
  if (method === "context.read" || method === "domain_records.propose_update") {
    const labels = protocol === SANDBOX_VIEW_PROTOCOL_V4 && method === "context.read" && record.include_record_labels === true;
    requireExactKeys(record, ["protocol", "kind", "mount_nonce", "request_id", "method",
      ...(labels ? ["include_record_labels"] : []), ...(method === "context.read" ? [] : ["expected_revision", "document"])]);
    if ((protocol !== SANDBOX_VIEW_PROTOCOL_V3 && !((protocol === SANDBOX_VIEW_PROTOCOL_V4 || protocol === SANDBOX_VIEW_PROTOCOL_V7) && method === "context.read")) || record.protocol !== protocol ||
        record.kind !== "request" || record.mount_nonce !== mountNonce) throw new TypeError();
    const requestId = requireText(record.request_id, 1, MAX_REQUEST_ID_LENGTH);
    if (method === "context.read") return { method, requestId, ...(labels ? { includeRecordLabels: true as const } : {}) };
    const document = requireObject(record.document);
    requireStrictJson(document);
    if (canonicalJsonV1Bytes(document as CanonicalJsonValue).byteLength > 65_536) throw new TypeError();
    return { method, requestId, document: document as DomainRecordDocument,
      expectedRevision: requireInteger(record.expected_revision, 1, Number.MAX_SAFE_INTEGER) };
  }
  if (method === "plugin.operation") {
    requireExactKeys(record, ["protocol", "kind", "mount_nonce", "request_id", "method", "operation_id", "payload"]);
    if ((protocol !== SANDBOX_VIEW_PROTOCOL_V2 && protocol !== SANDBOX_VIEW_PROTOCOL_V3 && !isAppProtocol(protocol)) || record.protocol !== protocol || record.kind !== "request" || record.mount_nonce !== mountNonce) throw new TypeError();
    const payload = requireObject(record.payload);
    if (canonicalJsonV1Bytes(payload as CanonicalJsonValue).byteLength > 65_536) throw new TypeError();
    return { method, requestId: requireText(record.request_id, 1, MAX_REQUEST_ID_LENGTH),
      operationId: requireMatchingText(record.operation_id, ROUTE_ID), payload: payload as Record<string, JsonValue> };
  }
  // Contextual grants disclose one host-bound subject. Broader reads and
  // workflows require a separately declared typed plugin operation.
  if (protocol === SANDBOX_VIEW_PROTOCOL_V3 || protocol === SANDBOX_VIEW_PROTOCOL_V4) throw new TypeError();
  const common = ["protocol", "kind", "mount_nonce", "request_id", "method", "record_type_id"];
  const optional: string[] = [];
  if (method === "domain_records.query") {
    common.push("limit");
    optional.push("cursor");
  } else if (method !== "domain_records.present_create") {
    common.push("record_id");
  }
  requireExactKeys(record, common, optional);
  if (
    record.protocol !== protocol ||
    record.kind !== "request" ||
    record.mount_nonce !== mountNonce
  ) throw new TypeError();
  const requestId = requireText(record.request_id, 1, MAX_REQUEST_ID_LENGTH);
  const recordTypeId = requireMatchingText(record.record_type_id, ROUTE_ID);
  if (method === "domain_records.query") {
    return {
      requestId,
      method,
      recordTypeId,
      limit: requireInteger(record.limit, 1, 50),
      ...(record.cursor === undefined
        ? {}
        : { cursor: requireUnpaddedText(record.cursor, 1, MAX_CURSOR_LENGTH) }),
    };
  }
  return {
    requestId,
    method,
    recordTypeId,
    ...(method === "domain_records.present_create"
      ? {}
      : { recordId: requireMatchingText(record.record_id, UUID) }),
  };
}

export function safeRequestAddress(value: unknown, mountNonce: string, protocol = SANDBOX_VIEW_PROTOCOL): string | undefined {
  try {
    const record = requireObject(value);
    if (
      record.protocol !== protocol ||
      record.kind !== "request" ||
      record.mount_nonce !== mountNonce
    ) return undefined;
    return requireText(record.request_id, 1, MAX_REQUEST_ID_LENGTH);
  } catch {
    return undefined;
  }
}

export function isReadyMessage(value: unknown, mountNonce: string, protocol = SANDBOX_VIEW_PROTOCOL): boolean {
  try {
    const record = requireObject(value);
    requireExactKeys(record, ["protocol", "kind", "mount_nonce"]);
    return record.protocol === protocol &&
      record.kind === "ready" &&
      record.mount_nonce === mountNonce;
  } catch {
    return false;
  }
}

export function messageWithinBound(value: unknown, maximumBytes = MAX_MESSAGE_BYTES): boolean {
  try {
    const metadata = blobMessageMetadata(value);
    requireStrictJson(metadata);
    return canonicalJsonV1Bytes(metadata as CanonicalJsonValue).byteLength <=
      maximumBytes;
  } catch {
    return false;
  }
}

export function toolResultReplyWithinBound(response: Record<string, unknown>, maximumBytes = MAX_MESSAGE_BYTES): boolean {
  try {
    const result = requireObject(response.result);
    requirePlainDataObject(result);
    const data = requireObject(result.data);
    const dataBytes = presentationJsonByteLength(data as CanonicalJsonValue);
    // Count the strict envelope separately, replacing the display object with the four bytes of null.
    return messageWithinBound({ ...response, result: { ...result, data: null } }, maximumBytes - dataBytes + 4);
  } catch {
    return false;
  }
}

/** One scalar per mount rejects consumed identities without retaining a lifetime set. */
export function acceptV5RequestSequence(requestId: unknown, previous: number): number {
  if (!Number.isSafeInteger(previous) || previous < 0 || typeof requestId !== "string" ||
      !/^[1-9][0-9]{0,15}$/.test(requestId)) throw new TypeError();
  const sequence = Number(requestId);
  if (!Number.isSafeInteger(sequence) || sequence <= previous) throw new TypeError();
  return sequence;
}

function requireBlob(value: unknown): Blob {
  const getter = Object.getOwnPropertyDescriptor(Blob.prototype, "size")?.get;
  if (!getter) throw new TypeError();
  const size: unknown = getter.call(value);
  if (typeof size !== "number" || !Number.isSafeInteger(size) || size < 0) throw new TypeError();
  return value as Blob;
}

function blobMetadata(value: unknown): Readonly<Record<string, unknown>> {
  const blob = requireBlob(value);
  const metadata: Record<string, unknown> = {
    size: Object.getOwnPropertyDescriptor(Blob.prototype, "size")!.get!.call(blob),
    type: Object.getOwnPropertyDescriptor(Blob.prototype, "type")!.get!.call(blob),
  };
  // File is a Blob carrier with additional structured-cloned native metadata.
  if (typeof File !== "undefined") {
    try {
      metadata.name = Object.getOwnPropertyDescriptor(File.prototype, "name")!.get!.call(blob);
      metadata.lastModified = Object.getOwnPropertyDescriptor(File.prototype, "lastModified")!.get!.call(blob);
    } catch { /* Ordinary Blob values do not carry File metadata. */ }
  }
  return metadata;
}

function blobMessageMetadata(value: unknown): unknown {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return value;
  const record = value as Record<string, unknown>;
  if (record.protocol === SANDBOX_VIEW_PROTOCOL_V7 && record.kind === "response" && record.method === "context.read" && record.outcome === "completed") {
    requirePlainDataObject(record);
    const result = requireObject(record.result);
    requirePlainDataObject(result);
    requireExactKeys(result, ["name", "mediaType", "sizeBytes", "sha256", "capturedAt", "blob"]);
    const native = blobMetadata(result.blob);
    requireMatchingText(result.sha256, /^[0-9a-f]{64}$/);
    requireText(result.capturedAt, 1, 64);
    const name = requireText(result.name, 1, 255);
    if (Object.hasOwn(native, "name") || native.size !== requireInteger(result.sizeBytes, 1, 16 * 1024 * 1024) ||
        native.type !== requireText(result.mediaType, 1, 127) || /[/\\\x00-\x1f\x7f]/.test(name)) throw new TypeError();
    return { ...record, result: { ...result, blob: native } };
  }
  if (!isAppProtocol(record.protocol)) return value;
  if (record.kind === "request" && (record.method === "files.save" || record.method === "files.export")) {
    requirePlainDataObject(record);
    return { ...record, blob: blobMetadata(record.blob) };
  }
  if (record.kind === "response" && (record.method === "files.open" || record.method === "assets.read")) {
    if (typeof record.result !== "object" || record.result === null || Array.isArray(record.result)) return value;
    const result = record.result as Record<string, unknown>;
    if (Object.hasOwn(result, "blob")) {
      requirePlainDataObject(record);
      requirePlainDataObject(result);
      return { ...record, result: { ...result, blob: blobMetadata(result.blob) } };
    }
  }
  return value;
}

function requirePlainDataObject(record: Record<string, unknown>): void {
  const prototype = Object.getPrototypeOf(record);
  if (prototype !== Object.prototype && prototype !== null) throw new TypeError();
  for (const key of Reflect.ownKeys(record)) {
    const descriptor = Object.getOwnPropertyDescriptor(record, key);
    if (typeof key !== "string" || !descriptor?.enumerable || !("value" in descriptor)) throw new TypeError();
  }
}

export function hostMessage(
  value: unknown,
  challenge: string,
): { readonly kind: "ready" | "installed" | "failed" } | undefined {
  try {
    const record = requireObject(value);
    const kind = requireEnum(
      record.kind,
      new Set(["ready", "installed", "failed"] as const),
    );
    requireExactKeys(
      record,
      kind === "failed"
        ? ["protocol", "kind", "challenge", "message"]
        : ["protocol", "kind", "challenge"],
    );
    if (
      record.protocol !== SANDBOX_VIEW_HOST_PROTOCOL ||
      record.challenge !== challenge
    ) return undefined;
    if (kind === "failed") requireText(record.message, 1, 256);
    return { kind };
  } catch {
    return undefined;
  }
}

function requireObject(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError();
  }
  return value as Record<string, unknown>;
}

function requireExactKeys(
  record: Record<string, unknown>,
  required: readonly string[],
  optional: readonly string[] = [],
): void {
  const allowed = new Set([...required, ...optional]);
  if (
    !required.every((key) => Object.hasOwn(record, key)) ||
    Object.keys(record).some((key) => !allowed.has(key))
  ) throw new TypeError();
}

function requireEnum<T extends string>(value: unknown, allowed: ReadonlySet<T>): T {
  if (typeof value !== "string" || !allowed.has(value as T)) throw new TypeError();
  return value as T;
}

function requireMatchingText(value: unknown, pattern: RegExp): string {
  if (typeof value !== "string" || !pattern.test(value)) throw new TypeError();
  return value;
}

function requireInteger(value: unknown, minimum: number, maximum: number): number {
  if (!Number.isSafeInteger(value) || (value as number) < minimum || (value as number) > maximum) {
    throw new TypeError();
  }
  return value as number;
}

function requireText(value: unknown, minimum: number, maximum: number): string {
  if (typeof value !== "string" || [...value].length < minimum || [...value].length > maximum) {
    throw new TypeError();
  }
  return value;
}

function requireUnpaddedText(
  value: unknown,
  minimum: number,
  maximum: number,
): string {
  const text = requireText(value, minimum, maximum);
  if (text.trim() !== text) throw new TypeError();
  return text;
}

function requireStrictJson(value: unknown, depth = 0): void {
  if (depth > 32) throw new TypeError();
  if (
    value === null ||
    typeof value === "boolean" ||
    typeof value === "string"
  ) return;
  if (typeof value === "number") {
    if (!Number.isSafeInteger(value) || Object.is(value, -0)) throw new TypeError();
    return;
  }
  if (Array.isArray(value)) {
    const keys = Reflect.ownKeys(value);
    if (keys.some((key) => typeof key !== "string")) throw new TypeError();
    for (let index = 0; index < value.length; index += 1) {
      if (!Object.hasOwn(value, index)) throw new TypeError();
      requireStrictJson(value[index], depth + 1);
    }
    return;
  }
  if (typeof value !== "object" || value === null) throw new TypeError();
  const prototype = Object.getPrototypeOf(value);
  if (prototype !== Object.prototype && prototype !== null) throw new TypeError();
  for (const key of Reflect.ownKeys(value)) {
    if (typeof key !== "string") throw new TypeError();
    const descriptor = Object.getOwnPropertyDescriptor(value, key);
    if (
      descriptor === undefined ||
      !descriptor.enumerable ||
      !("value" in descriptor)
    ) throw new TypeError();
    requireStrictJson(descriptor.value, depth + 1);
  }
}
