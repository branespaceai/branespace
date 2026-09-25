const IDENTITY = /^[a-z0-9]+(?:[._-][a-z0-9]+)*$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;

export const MAX_IDENTITY_LENGTH = 255;
const MAX_COLLECTION = 2_048;

export function requireExactRecord(
  value: unknown,
  keys: readonly string[],
): Record<string, unknown> {
  const record = requireRecord(value, "Core projection");
  const actual = Object.keys(record);
  if (
    actual.length !== keys.length ||
    !keys.every((key) => Object.hasOwn(record, key))
  ) {
    throw new TypeError("Core projection shape is invalid.");
  }
  return record;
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

export function requireArray(
  value: unknown,
  label: string,
): readonly unknown[] {
  if (!Array.isArray(value) || value.length > MAX_COLLECTION) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

export function requireString(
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

export function requireNullableString(
  value: unknown,
  maximum: number,
  label: string,
): string | null {
  return value === null ? null : requireString(value, 1, maximum, label);
}

export function requireBoundedText(
  value: unknown,
  maximum: number,
  label: string,
): string {
  // Core and JSON Schema measure text in Unicode code points, not UTF-16 units.
  if (typeof value !== "string" || Array.from(value).length > maximum) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

export function requireFreeFormText(
  value: unknown,
  maximum: number,
  label: string,
  allowWhitespaceOnly = false,
): string {
  const text = requireBoundedText(value, maximum, label);
  if (text.length === 0 || (!allowWhitespaceOnly && text.trim().length === 0)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return text;
}

export function requireIdentity(value: unknown, label: string): string {
  const identity = requireString(value, 1, MAX_IDENTITY_LENGTH, label);
  if (!IDENTITY.test(identity)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return identity;
}

export function requireNullableIdentity(
  value: unknown,
  label: string,
): string | null {
  return value === null ? null : requireIdentity(value, label);
}

export function requireNullableDigest(
  value: unknown,
  label: string,
): string | null {
  if (value === null) {
    return null;
  }
  const digest = requireString(value, 71, 71, label);
  if (!DIGEST.test(digest)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return digest;
}

export function requirePattern(
  value: unknown,
  pattern: RegExp,
  label: string,
): string {
  const candidate = requireString(value, 1, MAX_IDENTITY_LENGTH, label);
  if (!pattern.test(candidate)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return candidate;
}

export function requireBoolean(value: unknown, label: string): boolean {
  if (typeof value !== "boolean") {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

export function requireSequence(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

export function requireNullableSequence(value: unknown): number | null {
  return value === null ? null : requireSequence(value, "Trace event sequence");
}
