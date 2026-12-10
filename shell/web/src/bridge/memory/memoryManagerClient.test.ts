// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createMemoryManagerOperations } from "./memoryManagerClient";

const ACTION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";

describe("Memory manager trusted route bridge", () => {
  test("queries through a fixed private-selector-free URL and parses a bounded page", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      schema_version: 1,
      items: [
        {
          memory_id: "memory-1",
          memory_scope_id: "scope-1",
          revision: 2,
          retained_sequence: 17,
          text: "John prefers concise reports.",
        },
      ],
      next_cursor: "opaque-cursor",
    });
    const operations = createMemoryManagerOperations(
      { post } as unknown as TrustedRouteClient,
    );

    await expect(
      operations.queryMemoryItems({
        limit: 50,
        search: "concise",
        cursor: "prior-cursor",
      }),
    ).resolves.toEqual({
      schemaVersion: 1,
      items: [
        {
          memoryId: "memory-1",
          memoryScopeId: "scope-1",
          revision: 2,
          retainedSequence: 17,
          text: "John prefers concise reports.",
        },
      ],
      nextCursor: "opaque-cursor",
    });
    expect(post).toHaveBeenCalledWith("/api/v1/memory/items/query", {
      body: {
        limit: 50,
        search: "concise",
        cursor: "prior-cursor",
      },
      signal: undefined,
      maxResponseBytes: 1_048_576,
    });
  });

  test("omits absent search and cursor and requires omission at pagination exhaustion", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      schema_version: 1,
      items: [],
    });
    const operations = createMemoryManagerOperations(
      { post } as unknown as TrustedRouteClient,
    );

    await expect(operations.queryMemoryItems({ limit: 1 })).resolves.toEqual({
      schemaVersion: 1,
      items: [],
    });
    expect(post.mock.calls[0]?.[1].body).toEqual({ limit: 1 });

    post.mockResolvedValueOnce({
      schema_version: 1,
      items: [],
      next_cursor: null,
    });
    await expect(operations.queryMemoryItems({ limit: 1 })).rejects.toThrow(
      "Memory next cursor is invalid",
    );
  });

  test("sends one canonical action identity and binds the echoed forget result", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      schema_version: 1,
      memory_id: "memory-1",
      memory_scope_id: "scope-1",
      expected_revision: 2,
      outcome: "forgotten",
    });
    const operations = createMemoryManagerOperations(
      { post } as unknown as TrustedRouteClient,
    );

    await expect(
      operations.forgetMemoryItem({
        actionId: ACTION_ID,
        memoryId: "memory-1",
        memoryScopeId: "scope-1",
        expectedRevision: 2,
      }),
    ).resolves.toEqual({
      schemaVersion: 1,
      memoryId: "memory-1",
      memoryScopeId: "scope-1",
      expectedRevision: 2,
      outcome: "forgotten",
    });
    expect(post).toHaveBeenCalledWith("/api/v1/memory/items/forget", {
      body: {
        action_id: ACTION_ID,
        memory_id: "memory-1",
        memory_scope_id: "scope-1",
        expected_revision: 2,
      },
      signal: undefined,
      maxResponseBytes: 16_384,
    });
  });

  test("accepts the full canonical UUID space used by the Core contract", async () => {
    const nilActionId = "00000000-0000-0000-0000-000000000000";
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      schema_version: 1,
      memory_id: "memory-1",
      memory_scope_id: "scope-1",
      expected_revision: 2,
      outcome: "already_forgotten",
    });
    const operations = createMemoryManagerOperations(
      { post } as unknown as TrustedRouteClient,
    );

    await expect(
      operations.forgetMemoryItem({
        actionId: nilActionId,
        memoryId: "memory-1",
        memoryScopeId: "scope-1",
        expectedRevision: 2,
      }),
    ).resolves.toMatchObject({ outcome: "already_forgotten" });
    expect(post.mock.calls[0]?.[1].body).toMatchObject({
      action_id: nilActionId,
    });
  });

  test("rejects noncanonical actions, oversized queries, duplicate items, and identity drift", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const operations = createMemoryManagerOperations(
      { post } as unknown as TrustedRouteClient,
    );

    await expect(
      operations.forgetMemoryItem({
        actionId: ACTION_ID.toUpperCase(),
        memoryId: "memory-1",
        memoryScopeId: "scope-1",
        expectedRevision: 2,
      }),
    ).rejects.toThrow("action identity");
    await expect(
      operations.queryMemoryItems({ limit: 50, search: "x".repeat(257) }),
    ).rejects.toThrow("Memory search");
    expect(post).not.toHaveBeenCalled();

    post.mockResolvedValueOnce({
      schema_version: 1,
      items: [
        memoryItem(),
        memoryItem(),
      ],
    });
    await expect(operations.queryMemoryItems({ limit: 50 })).rejects.toThrow(
      "duplicate identities",
    );

    post.mockResolvedValueOnce({
      schema_version: 1,
      memory_id: "memory-other",
      memory_scope_id: "scope-1",
      expected_revision: 2,
      outcome: "forgotten",
    });
    await expect(
      operations.forgetMemoryItem({
        actionId: ACTION_ID,
        memoryId: "memory-1",
        memoryScopeId: "scope-1",
        expectedRevision: 2,
      }),
    ).rejects.toThrow("identity is inconsistent");
  });

  test("keeps distinct opaque identity tuples injective when IDs contain NUL", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      schema_version: 1,
      items: [
        {
          ...memoryItem(),
          memory_scope_id: "a",
          memory_id: "b\0c",
        },
        {
          ...memoryItem(),
          memory_scope_id: "a\0b",
          memory_id: "c",
          revision: 3,
          retained_sequence: 18,
        },
      ],
    });
    const operations = createMemoryManagerOperations(
      { post } as unknown as TrustedRouteClient,
    );

    await expect(
      operations.queryMemoryItems({ limit: 50 }),
    ).resolves.toMatchObject({
      items: [
        { memoryScopeId: "a", memoryId: "b\0c" },
        { memoryScopeId: "a\0b", memoryId: "c" },
      ],
    });
  });

  test("counts Unicode scalar values exactly and rejects lone surrogates", async () => {
    const emoji = "🧠";
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      schema_version: 1,
      items: [
        {
          ...memoryItem(),
          text: emoji.repeat(8_192),
        },
      ],
    });
    const operations = createMemoryManagerOperations(
      { post } as unknown as TrustedRouteClient,
    );

    await expect(
      operations.queryMemoryItems({
        limit: 50,
        search: emoji.repeat(256),
      }),
    ).resolves.toMatchObject({
      items: [{ text: emoji.repeat(8_192) }],
    });
    expect(post).toHaveBeenCalledOnce();

    await expect(
      operations.queryMemoryItems({
        limit: 50,
        search: emoji.repeat(257),
      }),
    ).rejects.toThrow("Memory search");

    post.mockResolvedValueOnce({
      schema_version: 1,
      items: [{ ...memoryItem(), text: emoji.repeat(8_193) }],
    });
    await expect(operations.queryMemoryItems({ limit: 50 })).rejects.toThrow(
      "Memory text",
    );

    await expect(
      operations.queryMemoryItems({ limit: 50, search: "\ud800" }),
    ).rejects.toThrow("Memory search");
  });
});

function memoryItem() {
  return {
    memory_id: "memory-1",
    memory_scope_id: "scope-1",
    revision: 2,
    retained_sequence: 17,
    text: "A retained proposition.",
  };
}
