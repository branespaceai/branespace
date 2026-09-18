import type {
  MemoryForgetOptions,
  MemoryForgetOutcome,
  MemoryForgetResult,
  MemoryManagerItem,
  MemoryManagerOperations,
  MemoryManagerPage,
  MemoryManagerQueryOptions,
} from "../../contracts/memory/memoryManager";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const MAX_RESPONSE_BYTES = 1_048_576;
const MAX_ITEMS = 50;
const MAX_TEXT_LENGTH = 8_192;
const MAX_SEARCH_LENGTH = 256;
const MAX_CURSOR_LENGTH = 512;
const MAX_ID_LENGTH = 255;
const ACTION_ID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const FORGET_OUTCOMES = new Set<MemoryForgetOutcome>([
  "forgotten",
  "already_forgotten",
  "not_found",
  "revision_conflict",
  "revectorization_in_progress",
]);

export function createMemoryManagerOperations(
  client: TrustedRouteClient,
): MemoryManagerOperations {
  return Object.freeze({
    async queryMemoryItems(
      options: MemoryManagerQueryOptions,
    ): Promise<MemoryManagerPage> {
      const limit = requireInteger(options.limit, 1, MAX_ITEMS, "Memory limit");
      const search = optionalScalarString(
        options.search,
        MAX_SEARCH_LENGTH,
        "Memory search",
      );
      const cursor = optionalUnpaddedScalarString(
        options.cursor,
        MAX_CURSOR_LENGTH,
        "Memory cursor",
      );
      const response = await client.post("/api/v1/memory/items/query", {
        body: {
          limit,
          ...(search === undefined ? {} : { search }),
          ...(cursor === undefined ? {} : { cursor }),
        },
        signal: options.signal,
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
      return parseMemoryPage(response);
    },

    async forgetMemoryItem(
      options: MemoryForgetOptions,
    ): Promise<MemoryForgetResult> {
      if (!ACTION_ID.test(options.actionId)) {
        throw new TypeError("Memory action identity is invalid.");
      }
      const memoryId = requireOpaqueId(options.memoryId, "Memory identity");
      const memoryScopeId = requireOpaqueId(
        options.memoryScopeId,
        "Memory scope identity",
      );
      const expectedRevision = requireInteger(
        options.expectedRevision,
        1,
        Number.MAX_SAFE_INTEGER,
        "Memory revision",
      );
      const response = await client.post("/api/v1/memory/items/forget", {
        body: {
          action_id: options.actionId,
          memory_id: memoryId,
          memory_scope_id: memoryScopeId,
          expected_revision: expectedRevision,
        },
        signal: options.signal,
        maxResponseBytes: 16_384,
      });
      return parseForgetResult(
        response,
        memoryId,
        memoryScopeId,
        expectedRevision,
      );
    },
  });
}

function parseMemoryPage(value: unknown): MemoryManagerPage {
  const record = requireRecord(value, "Memory page");
  requireKeys(record, ["schema_version", "items"], ["next_cursor"]);
  if (record.schema_version !== 1) {
    throw new TypeError("Memory page schema version is unsupported.");
  }
  if (!Array.isArray(record.items) || record.items.length > MAX_ITEMS) {
    throw new TypeError("Memory page items are invalid.");
  }
  const items = record.items.map(parseMemoryItem);
  const identities = new Set<string>();
  for (const item of items) {
    const identity = JSON.stringify([item.memoryScopeId, item.memoryId]);
    if (identities.has(identity)) {
      throw new TypeError("Memory page contains duplicate identities.");
    }
    identities.add(identity);
  }
  const nextCursor = optionalUnpaddedScalarString(
    record.next_cursor,
    MAX_CURSOR_LENGTH,
    "Memory next cursor",
  );
  return {
    schemaVersion: 1,
    items,
    ...(nextCursor === undefined ? {} : { nextCursor }),
  };
}

function parseMemoryItem(value: unknown): MemoryManagerItem {
  const record = requireRecord(value, "Memory item");
  requireKeys(record, [
    "memory_id",
    "memory_scope_id",
    "revision",
    "retained_sequence",
    "text",
  ]);
  return {
    memoryId: requireOpaqueId(record.memory_id, "Memory identity"),
    memoryScopeId: requireOpaqueId(
      record.memory_scope_id,
      "Memory scope identity",
    ),
    revision: requireInteger(
      record.revision,
      1,
      Number.MAX_SAFE_INTEGER,
      "Memory revision",
    ),
    retainedSequence: requireInteger(
      record.retained_sequence,
      1,
      Number.MAX_SAFE_INTEGER,
      "Memory retained sequence",
    ),
    text: requireScalarString(record.text, 1, MAX_TEXT_LENGTH, "Memory text"),
  };
}

function parseForgetResult(
  value: unknown,
  expectedMemoryId: string,
  expectedScopeId: string,
  expectedRevision: number,
): MemoryForgetResult {
  const record = requireRecord(value, "Memory forget result");
  requireKeys(record, [
    "schema_version",
    "memory_id",
    "memory_scope_id",
    "expected_revision",
    "outcome",
  ]);
  if (record.schema_version !== 1) {
    throw new TypeError("Memory forget schema version is unsupported.");
  }
  const memoryId = requireOpaqueId(record.memory_id, "Memory identity");
  const memoryScopeId = requireOpaqueId(
    record.memory_scope_id,
    "Memory scope identity",
  );
  const revision = requireInteger(
    record.expected_revision,
    1,
    Number.MAX_SAFE_INTEGER,
    "Memory revision",
  );
  if (
    memoryId !== expectedMemoryId ||
    memoryScopeId !== expectedScopeId ||
    revision !== expectedRevision
  ) {
    throw new TypeError("Memory forget response identity is inconsistent.");
  }
  if (
    typeof record.outcome !== "string" ||
    !FORGET_OUTCOMES.has(record.outcome as MemoryForgetOutcome)
  ) {
    throw new TypeError("Memory forget outcome is invalid.");
  }
  return {
    schemaVersion: 1,
    memoryId,
    memoryScopeId,
    expectedRevision: revision,
    outcome: record.outcome as MemoryForgetOutcome,
  };
}

function requireRecord(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as Record<string, unknown>;
}

function requireKeys(
  record: Record<string, unknown>,
  required: readonly string[],
  optional: readonly string[] = [],
): void {
  const allowed = new Set([...required, ...optional]);
  if (
    !required.every((key) => Object.hasOwn(record, key)) ||
    Object.keys(record).some((key) => !allowed.has(key))
  ) {
    throw new TypeError("Memory response shape is invalid.");
  }
}

function requireOpaqueId(value: unknown, label: string): string {
  return requireUnpaddedScalarString(value, 1, MAX_ID_LENGTH, label);
}

function requireScalarString(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): string {
  if (typeof value !== "string") {
    throw new TypeError(`${label} is invalid.`);
  }
  let scalarCount = 0;
  for (const character of value) {
    const codePoint = character.codePointAt(0);
    if (
      codePoint === undefined ||
      (codePoint >= 0xd800 && codePoint <= 0xdfff)
    ) {
      throw new TypeError(`${label} is invalid.`);
    }
    scalarCount += 1;
    if (scalarCount > maximum) throw new TypeError(`${label} is invalid.`);
  }
  if (scalarCount < minimum) throw new TypeError(`${label} is invalid.`);
  return value;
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

function optionalScalarString(
  value: unknown,
  maximum: number,
  label: string,
): string | undefined {
  return value === undefined
    ? undefined
    : requireScalarString(value, 1, maximum, label);
}

function optionalUnpaddedScalarString(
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

function requireInteger(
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
