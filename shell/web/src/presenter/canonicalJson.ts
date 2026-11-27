export type CanonicalJsonValue =
  | null
  | boolean
  | string
  | number
  | bigint
  | readonly CanonicalJsonValue[]
  | { readonly [key: string]: CanonicalJsonValue };

const SIGNED_64_MIN = -(1n << 63n);
const SIGNED_64_MAX = (1n << 63n) - 1n;

export function canonicalJsonV1(value: CanonicalJsonValue): string {
  return encodeValue(value);
}

export function canonicalJsonV1Bytes(
  value: CanonicalJsonValue,
): Uint8Array<ArrayBuffer> {
  return new Uint8Array(new TextEncoder().encode(canonicalJsonV1(value)));
}

/** Private display data uses JSON numbers. Signed command envelopes use canonicalJsonV1. */
export function presentationJsonByteLength(value: CanonicalJsonValue): number {
  return new TextEncoder().encode(encodeValue(value, 0)).byteLength;
}

function encodeValue(value: CanonicalJsonValue, presentationDepth?: number): string {
  if (presentationDepth !== undefined && presentationDepth > 32) {
    throw new TypeError("Presentation data is too deeply nested.");
  }
  if (value === null) {
    return "null";
  }
  if (typeof value === "boolean") {
    return value ? "true" : "false";
  }
  if (typeof value === "string") {
    return encodeString(value);
  }
  if (typeof value === "number") {
    if (presentationDepth !== undefined && Number.isFinite(value) &&
        (!Number.isInteger(value) || Object.is(value, -0))) {
      return JSON.stringify(value);
    }
    if (!Number.isSafeInteger(value) || Object.is(value, -0)) {
      throw new TypeError("Canonical JSON v1 accepts only exact integers.");
    }
    return value.toString(10);
  }
  if (typeof value === "bigint") {
    if (presentationDepth !== undefined) throw new TypeError("Presentation data must be JSON.");
    if (value < SIGNED_64_MIN || value > SIGNED_64_MAX) {
      throw new TypeError("Canonical JSON v1 integer is outside signed 64-bit.");
    }
    return value.toString(10);
  }
  const childDepth = presentationDepth === undefined ? undefined : presentationDepth + 1;
  if (Array.isArray(value)) {
    requireCanonicalArray(value, presentationDepth !== undefined);
    return `[${value.map((item) => encodeValue(item, childDepth)).join(",")}]`;
  }
  if (!isPlainRecord(value)) {
    throw new TypeError("Canonical JSON v1 accepts only plain objects.");
  }

  const keys = Object.keys(value);
  keys.sort(compareUnicodeScalarSequences);
  return `{${keys
    .map((key) => `${encodeString(key)}:${encodeValue(value[key], childDepth)}`)
    .join(",")}}`;
}

function encodeString(value: string): string {
  assertUnicodeScalars(value);
  let result = '"';
  for (const scalar of value) {
    const codePoint = scalar.codePointAt(0);
    if (codePoint === undefined) {
      throw new TypeError("Canonical JSON v1 string is invalid.");
    }
    if (scalar === '"') {
      result += '\\"';
    } else if (scalar === "\\") {
      result += "\\\\";
    } else if (codePoint <= 0x1f) {
      result += `\\u${codePoint.toString(16).padStart(4, "0")}`;
    } else {
      result += scalar;
    }
  }
  return `${result}"`;
}

function requireCanonicalArray(value: readonly CanonicalJsonValue[], presentation: boolean): void {
  const keys = Reflect.ownKeys(value);
  if (
    keys.some((key) => typeof key !== "string") ||
    keys.some(
      (key) =>
        key !== "length" &&
        (!/^(?:0|[1-9][0-9]*)$/.test(key as string) ||
          Number(key) >= value.length),
    )
  ) {
    throw new TypeError("Canonical JSON v1 array shape is invalid.");
  }
  for (let index = 0; index < value.length; index += 1) {
    if (!Object.hasOwn(value, index)) {
      throw new TypeError("Canonical JSON v1 arrays cannot contain holes.");
    }
    if (presentation) {
      const item = Object.getOwnPropertyDescriptor(value, index);
      if (!item?.enumerable || !("value" in item)) throw new TypeError("Invalid presentation array element.");
    }
  }
}

function isPlainRecord(
  value: CanonicalJsonValue,
): value is { readonly [key: string]: CanonicalJsonValue } {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const prototype = Object.getPrototypeOf(value);
  if (prototype !== Object.prototype && prototype !== null) {
    return false;
  }
  for (const key of Reflect.ownKeys(value)) {
    if (typeof key !== "string") {
      return false;
    }
    const descriptor = Object.getOwnPropertyDescriptor(value, key);
    if (
      descriptor === undefined ||
      !descriptor.enumerable ||
      !("value" in descriptor)
    ) {
      return false;
    }
  }
  return true;
}

function compareUnicodeScalarSequences(left: string, right: string): number {
  assertUnicodeScalars(left);
  assertUnicodeScalars(right);
  const leftScalars = Array.from(left, (value) => value.codePointAt(0) as number);
  const rightScalars = Array.from(right, (value) => value.codePointAt(0) as number);
  const sharedLength = Math.min(leftScalars.length, rightScalars.length);
  for (let index = 0; index < sharedLength; index += 1) {
    const difference = leftScalars[index] - rightScalars[index];
    if (difference !== 0) {
      return difference;
    }
  }
  return leftScalars.length - rightScalars.length;
}

function assertUnicodeScalars(value: string): void {
  for (let index = 0; index < value.length; index += 1) {
    const codeUnit = value.charCodeAt(index);
    if (codeUnit >= 0xd800 && codeUnit <= 0xdbff) {
      const next = value.charCodeAt(index + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) {
        throw new TypeError("Canonical JSON v1 rejects lone surrogates.");
      }
      index += 1;
    } else if (codeUnit >= 0xdc00 && codeUnit <= 0xdfff) {
      throw new TypeError("Canonical JSON v1 rejects lone surrogates.");
    }
  }
}
