/** Strict browser-binding wire values, bounded JSON and closed protocol errors. */

export const PROTOCOL_VERSION = 2;

const MAX_RESPONSE_BYTES = 64 * 1024;

export const NO_STORE_DIRECTIVE = /(?:^|,)\s*no-store\s*(?:,|$)/i;

export const CANONICAL_UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

export const CANONICAL_UUID_V4 =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

const CANONICAL_MICROSECOND_TIMESTAMP =
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$/;

const CANONICAL_BASE64URL = /^[A-Za-z0-9_-]+$/;

export const HMAC_SHA256 = /^hmac-sha256:([0-9a-f]{64})$/;

const ERROR_CONTRACT = {
  invalid_request: [400, "The browser-binding request is invalid."],
  schema_unsupported: [400, "The browser-binding schema is unsupported."],
  authority_required: [401, "Current command authority is required."],
  proof_invalid: [401, "The browser-binding proof is invalid."],
  origin_mismatch: [403, "The trusted Shell origin is required."],
  binding_revoked: [403, "The browser binding is unavailable."],
  pairing_not_authorized: [403, "Trusted pairing authority is required."],
  not_found: [404, "The browser binding was not found."],
  route_not_found: [404, "The browser-binding route was not found."],
  method_unsupported: [405, "The browser-binding method is unsupported."],
  challenge_unknown: [404, "The browser-binding challenge is unknown."],
  challenge_consumed: [409, "The browser-binding challenge was already consumed."],
  idempotency_conflict: [409, "The request identity conflicts."],
  registration_conflict: [409, "The browser-binding registration conflicts."],
  registration_committed: [409, "The browser-binding registration is committed."],
  registration_grant_consumed: [
    409,
    "The registration grant was already consumed.",
  ],
  expired: [410, "The browser-binding challenge expired."],
  media_type_unsupported: [415, "Content-Type application/json is required."],
  host_misdirected: [421, "The Shell proxy host is misdirected."],
  quota_exceeded: [429, "The browser-binding quota was exceeded."],
  coordinator_unavailable: [503, "Browser-binding authority is unavailable."],
} as const;

export type BrowserBindingProtocolErrorCode = keyof typeof ERROR_CONTRACT;

export type BrowserBindingClientErrorCode =
  | BrowserBindingProtocolErrorCode
  | "transport_failure"
  | "protocol_failure";

export class BrowserBindingClientError extends Error {
  constructor(
    readonly code: BrowserBindingClientErrorCode,
    readonly status?: number,
  ) {
    super(`Browser-binding operation failed (${code}).`);
    this.name = "BrowserBindingClientError";
  }
}

export function parseError(payload: unknown, status: number): BrowserBindingClientError {
  if (
    !isExactRecord(payload, [
      "schema",
      "version",
      "code",
      "message",
      "retryable",
    ]) ||
    payload.schema !== "shell.browser_binding.error.v2" ||
    payload.version !== PROTOCOL_VERSION ||
    payload.retryable !== false ||
    typeof payload.code !== "string" ||
    !(payload.code in ERROR_CONTRACT)
  ) {
    return new BrowserBindingClientError("protocol_failure", status);
  }
  const code = payload.code as BrowserBindingProtocolErrorCode;
  const [expectedStatus, expectedMessage] = ERROR_CONTRACT[code];
  if (status !== expectedStatus || payload.message !== expectedMessage) {
    return new BrowserBindingClientError("protocol_failure", status);
  }
  return new BrowserBindingClientError(code, status);
}

export function requireNoStoreJson(response: Response): void {
  const cacheControl = response.headers.get("Cache-Control");
  if (cacheControl === null || !NO_STORE_DIRECTIVE.test(cacheControl)) {
    throw new BrowserBindingClientError("protocol_failure", response.status);
  }
  if (response.headers.get("Content-Type") !== "application/json") {
    throw new BrowserBindingClientError("protocol_failure", response.status);
  }
}

export async function readStrictJson(response: Response): Promise<unknown> {
  let source: string;
  try {
    source = await response.text();
  } catch {
    throw new BrowserBindingClientError("transport_failure", response.status);
  }
  if (
    source.length === 0 ||
    new TextEncoder().encode(source).byteLength > MAX_RESPONSE_BYTES
  ) {
    throw new BrowserBindingClientError("protocol_failure", response.status);
  }
  try {
    assertNoDuplicateJsonKeys(source);
    return JSON.parse(source) as unknown;
  } catch {
    throw new BrowserBindingClientError("protocol_failure", response.status);
  }
}

function assertNoDuplicateJsonKeys(source: string): void {
  let index = 0;
  const whitespace = () => {
    while (/\s/.test(source[index] ?? "")) index += 1;
  };
  const stringToken = (): string => {
    const start = index;
    if (source[index] !== '"') throw new Error("invalid JSON");
    index += 1;
    while (index < source.length) {
      const character = source[index];
      if (character === '"') {
        index += 1;
        return JSON.parse(source.slice(start, index)) as string;
      }
      if (character === "\\") {
        index += 1;
        if (source[index] === "u") {
          const scalar = source.slice(index + 1, index + 5);
          if (!/^[0-9a-fA-F]{4}$/.test(scalar)) throw new Error("invalid JSON");
          index += 5;
          continue;
        }
        if (!/["\\/bfnrt]/.test(source[index] ?? "")) {
          throw new Error("invalid JSON");
        }
      } else if ((character?.charCodeAt(0) ?? 0) < 0x20) {
        throw new Error("invalid JSON");
      }
      index += 1;
    }
    throw new Error("invalid JSON");
  };
  const value = () => {
    whitespace();
    if (source[index] === "{") {
      index += 1;
      whitespace();
      const names = new Set<string>();
      if (source[index] === "}") {
        index += 1;
        return;
      }
      while (true) {
        const name = stringToken();
        if (names.has(name)) throw new Error("duplicate JSON key");
        names.add(name);
        whitespace();
        if (source[index] !== ":") throw new Error("invalid JSON");
        index += 1;
        value();
        whitespace();
        if (source[index] === "}") {
          index += 1;
          return;
        }
        if (source[index] !== ",") throw new Error("invalid JSON");
        index += 1;
        whitespace();
      }
    }
    if (source[index] === "[") {
      index += 1;
      whitespace();
      if (source[index] === "]") {
        index += 1;
        return;
      }
      while (true) {
        value();
        whitespace();
        if (source[index] === "]") {
          index += 1;
          return;
        }
        if (source[index] !== ",") throw new Error("invalid JSON");
        index += 1;
      }
    }
    if (source[index] === '"') {
      stringToken();
      return;
    }
    const remainder = source.slice(index);
    const token = remainder.match(
      /^(?:true|false|null|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)/,
    )?.[0];
    if (token === undefined) throw new Error("invalid JSON");
    index += token.length;
  };
  value();
  whitespace();
  if (index !== source.length) throw new Error("invalid JSON");
}

export function isOrderedMicrosecondRange(
  issued: unknown,
  expires: unknown,
  expectedMilliseconds: number,
): boolean {
  if (
    typeof issued !== "string" ||
    typeof expires !== "string" ||
    !isCanonicalMicrosecondTimestamp(issued) ||
    !isCanonicalMicrosecondTimestamp(expires)
  ) {
    return false;
  }
  return Date.parse(expires) - Date.parse(issued) === expectedMilliseconds;
}

export function isCanonicalMicrosecondTimestamp(value: string): boolean {
  if (!CANONICAL_MICROSECOND_TIMESTAMP.test(value)) return false;
  const epoch = Date.parse(value);
  return (
    Number.isFinite(epoch) &&
    new Date(epoch).toISOString() === `${value.slice(0, 23)}Z`
  );
}

export function optionalTimestamp(value: unknown): boolean {
  return (
    value === undefined ||
    (typeof value === "string" && isCanonicalMicrosecondTimestamp(value))
  );
}

export function isLoopbackShellOrigin(value: string): boolean {
  try {
    const parsed = new URL(value);
    return (
      parsed.protocol === "http:" &&
      parsed.hostname === "127.0.0.1" &&
      parsed.port !== "" &&
      parsed.pathname === "/" &&
      parsed.search === "" &&
      parsed.hash === "" &&
      parsed.origin === value
    );
  } catch {
    return false;
  }
}

export function isTrustedLaunchUrl(value: string, shellOrigin: string): boolean {
  try {
    const parsed = new URL(value);
    const fragment = parsed.hash.slice(1).split("&");
    if (
      parsed.origin !== shellOrigin ||
      parsed.pathname !== "/" ||
      parsed.search !== "" ||
      fragment.length !== 2
    ) {
      return false;
    }
    const handoffs = new Map<string, string>();
    for (const field of fragment) {
      const [name, code, trailing] = field.split("=");
      if (
        trailing !== undefined ||
        handoffs.has(name) ||
        ![
          "branespace_handoff",
          "branespace_presenter_handoff",
        ].includes(name) ||
        !/^[A-Za-z0-9_-]{43}$/.test(code ?? "")
      ) {
        return false;
      }
      handoffs.set(name, code);
    }
    return (
      handoffs.size === 2 &&
      handoffs.get("branespace_handoff") !==
        handoffs.get("branespace_presenter_handoff")
    );
  } catch {
    return false;
  }
}

export function isValidAuthorityScope(value: unknown): value is string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value !== value.trim() ||
    value.includes("\0") ||
    new TextEncoder().encode(value).byteLength > 8_192
  ) {
    return false;
  }
  for (let index = 0; index < value.length; index += 1) {
    const unit = value.charCodeAt(index);
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = value.charCodeAt(index + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) return false;
      index += 1;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) {
      return false;
    }
  }
  return true;
}

export function requirePresenterKey(value: unknown): string {
  if (typeof value !== "string" || !HMAC_SHA256.test(value)) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return value;
}

export function requireSigningKey(key: CryptoKey, name: "ECDSA" | "HMAC"): void {
  if (
    typeof key !== "object" ||
    key === null ||
    key.extractable ||
    key.usages.length !== 1 ||
    key.usages[0] !== "sign"
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  if (name === "ECDSA") {
    const algorithm = key.algorithm as EcKeyAlgorithm;
    if (
      key.type !== "private" ||
      algorithm.name !== "ECDSA" ||
      algorithm.namedCurve !== "P-256"
    ) {
      throw new BrowserBindingClientError("protocol_failure");
    }
  } else {
    const algorithm = key.algorithm as HmacKeyAlgorithm;
    if (
      key.type !== "secret" ||
      algorithm.name !== "HMAC" ||
      algorithm.hash.name !== "SHA-256"
    ) {
      throw new BrowserBindingClientError("protocol_failure");
    }
  }
}

export function requireOpaqueToken(value: unknown): string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value !== value.trim() ||
    /\s/.test(value)
  ) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return value;
}

export function requireUuid(value: string): string {
  if (!CANONICAL_UUID.test(value)) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return value;
}

export function isCanonicalBase64Url(value: string): boolean {
  if (!CANONICAL_BASE64URL.test(value) || value.includes("=")) return false;
  try {
    const bytes = decodeCanonicalBase64Url(value);
    return encodeBase64Url(bytes) === value;
  } catch {
    return false;
  }
}

export function decodeCanonicalBase64Url(value: string): Uint8Array<ArrayBuffer> {
  const remainder = value.length % 4;
  if (remainder === 1) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  let decoded: string;
  try {
    decoded = atob(
      value.replace(/-/g, "+").replace(/_/g, "/") +
        (remainder === 0 ? "" : "=".repeat(4 - remainder)),
    );
  } catch {
    throw new BrowserBindingClientError("protocol_failure");
  }
  const bytes = new Uint8Array(new ArrayBuffer(decoded.length));
  for (let index = 0; index < decoded.length; index += 1) {
    bytes[index] = decoded.charCodeAt(index);
  }
  if (encodeBase64Url(bytes) !== value) {
    throw new BrowserBindingClientError("protocol_failure");
  }
  return bytes;
}

export function encodeBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

export function isExactRecord(
  value: unknown,
  fields: readonly string[],
): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const keys = Object.keys(value);
  return (
    keys.length === fields.length && fields.every((field) => keys.includes(field))
  );
}
