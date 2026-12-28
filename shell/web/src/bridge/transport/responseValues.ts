export function requireRecord(
  value: unknown,
  label: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as Record<string, unknown>;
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

export function requireUnpaddedScalarString(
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

// These bounds count UTF-16 code units. Use requireScalarString for scalar limits.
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

export function boundedArray(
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

export function exactRecord(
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
