import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type {
  AgenticViewOperations,
  ImportedLocalArtifact,
} from "../../../../contracts/agents/agentic";
import { ArtifactContentCache, type CachedArtifactContent } from "./content";

type ReadContent = NonNullable<
  AgenticViewOperations["getAgentSessionArtifactContent"]
>;

const originalCreateUrl = Object.getOwnPropertyDescriptor(URL, "createObjectURL");
const originalRevokeUrl = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL");
const createUrl = vi.fn((_content: Blob) => `blob:artifact-${++urlSequence}`);
const revokeUrl = vi.fn((_url: string) => undefined);
const caches: ArtifactContentCache[] = [];
let urlSequence = 0;

beforeEach(() => {
  vi.useFakeTimers();
  urlSequence = 0;
  createUrl.mockClear();
  revokeUrl.mockClear();
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: createUrl,
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: revokeUrl,
  });
});

afterEach(() => {
  for (const cache of caches.splice(0)) cache.dispose();
  restoreUrlMethod("createObjectURL", originalCreateUrl);
  restoreUrlMethod("revokeObjectURL", originalRevokeUrl);
  vi.useRealTimers();
});

describe("Agentic artifact content cache", () => {
  test("coalesces exact versions and forwards the original typed read arguments", async () => {
    const response = deferred<Blob>();
    const readContent = vi.fn<ReadContent>(() => response.promise);
    const cache = makeCache(readContent);
    const artifact = artifactWithVersion("first");
    const content = new Blob(["exact bytes"], { type: "text/plain" });

    const first = cache.read("turn-first", artifact);
    const concurrent = cache.read("turn-other", { ...artifact });

    expect(concurrent).toBe(first);
    expect(readContent).toHaveBeenCalledExactlyOnceWith({
      sessionId: "session-current",
      turnId: "turn-first",
      artifact,
      signal: expect.any(AbortSignal),
    });
    expect(readContent.mock.calls[0][0].artifact).toBe(artifact);
    expect(cache.get(artifact.versionId)).toBeUndefined();

    response.resolve(content);
    const entry = await first;
    expect(entry).toEqual({ artifact, content, url: "blob:artifact-1" });
    expect(cache.get(artifact.versionId)).toBe(entry);
    expect(await cache.read("turn-third", artifact)).toBe(entry);
    expect(createUrl).toHaveBeenCalledExactlyOnceWith(content);
    expect(readContent).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });

  test("keeps 24 entries, promotes reads, and does not promote lookups", async () => {
    const readContent = vi.fn<ReadContent>(async () => new Blob(["content"]));
    const cache = makeCache(readContent);
    const entries = await fillCache(cache, 24);

    expect(cache.get("version-0")).toBe(entries[0]);
    expect(await cache.read("turn-current", artifactWithVersion(1))).toBe(
      entries[1],
    );
    await cache.read("turn-current", artifactWithVersion(24));

    expect(cache.get("version-0")).toBeUndefined();
    expect(cache.get("version-1")).toBe(entries[1]);
    expect(cache.get("version-2")).toBe(entries[2]);
    expect(revokeUrl).toHaveBeenCalledExactlyOnceWith(entries[0].url);

    await cache.read("turn-current", artifactWithVersion(25));
    expect(cache.get("version-2")).toBeUndefined();
    expect(cache.get("version-1")).toBe(entries[1]);
    expect(revokeUrl.mock.calls).toEqual([[entries[0].url], [entries[2].url]]);
    expect(readContent).toHaveBeenCalledTimes(26);

    cache.dispose();
    cache.dispose();
    expect(revokeUrl).toHaveBeenCalledTimes(26);
    expect(new Set(revokeUrl.mock.calls.map(([url]) => url)).size).toBe(26);
  });

  test("protects only the exact current pinned entry and rechecks the pin", async () => {
    let pinned: CachedArtifactContent | undefined;
    const cache = makeCache(undefined, undefined, () => pinned);
    const entries = await fillCache(cache, 24);
    pinned = entries[0];

    await cache.read("turn-current", artifactWithVersion(24));
    expect(cache.get("version-0")).toBe(pinned);
    expect(cache.get("version-1")).toBeUndefined();

    pinned = { ...entries[0] };
    await cache.read("turn-current", artifactWithVersion(25));
    expect(cache.get("version-0")).toBeUndefined();
    expect(revokeUrl.mock.calls).toEqual([[entries[1].url], [entries[0].url]]);
  });

  test("prunes by the 48 MiB content size even when metadata declares fewer bytes", async () => {
    const content = new Blob([new Uint8Array(16 * 1024 * 1024)]);
    const cache = makeCache(async () => content);
    const entries = await fillCache(cache, 3);
    expect(revokeUrl).not.toHaveBeenCalled();

    await cache.read("turn-current", artifactWithVersion(3));
    expect(cache.get("version-0")).toBeUndefined();
    expect(cache.get("version-1")).toBe(entries[1]);
    expect(cache.get("version-2")).toBe(entries[2]);
    expect(cache.get("version-3")?.content).toBe(content);
    expect(revokeUrl).toHaveBeenCalledExactlyOnceWith(entries[0].url);
  });

  test("preserves a newly read oversized entry and the active pin until they are evictable", async () => {
    const oversized = new Blob([new Uint8Array(49 * 1024 * 1024)]);
    let pinned: CachedArtifactContent | undefined;
    const cache = makeCache(
      async ({ artifact }) =>
        artifact.versionId === "version-large" ? oversized : new Blob(["small"]),
      undefined,
      () => pinned,
    );
    pinned = await cache.read("turn-current", artifactWithVersion("pinned"));
    const large = await cache.read("turn-current", artifactWithVersion("large"));
    expect(cache.get("version-pinned")).toBe(pinned);
    expect(cache.get("version-large")).toBe(large);
    expect(revokeUrl).not.toHaveBeenCalled();

    const formerPin = pinned;
    pinned = undefined;
    await cache.read("turn-current", artifactWithVersion("newest"));
    expect(cache.get("version-pinned")).toBeUndefined();
    expect(cache.get("version-large")).toBeUndefined();
    expect(cache.get("version-newest")).toBeDefined();
    expect(revokeUrl.mock.calls).toEqual([[formerPin.url], [large.url]]);
  });

  test("aborts an exact read at 60 seconds and releases a failed request for a later read", async () => {
    const readContent = vi.fn<ReadContent>(abortAwareRead);
    const cache = makeCache(readContent);
    const artifact = artifactWithVersion("slow");
    const pending = cache.read("turn-current", artifact);
    const rejected = expect(pending).rejects.toMatchObject({ name: "AbortError" });
    const signal = readContent.mock.calls[0][0].signal!;

    await vi.advanceTimersByTimeAsync(59_999);
    expect(signal.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await rejected;
    expect(signal.aborted).toBe(true);
    expect(cache.get(artifact.versionId)).toBeUndefined();
    expect(createUrl).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);

    readContent.mockResolvedValueOnce(new Blob(["ready"]));
    await cache.read("turn-current", artifact);
    expect(readContent).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(readContent.mock.calls[1][0].signal?.aborted).toBe(false);
  });

  test("keeps the existing signal-only deadline for a handler that ignores cancellation", async () => {
    const response = deferred<Blob>();
    const readContent = vi.fn<ReadContent>(() => response.promise);
    const cache = makeCache(readContent);
    const artifact = artifactWithVersion("slow");
    const pending = cache.read("turn-current", artifact);
    const settled = vi.fn();
    void pending.then(settled);

    await vi.advanceTimersByTimeAsync(60_000);
    expect(readContent.mock.calls[0][0].signal?.aborted).toBe(true);
    expect(settled).not.toHaveBeenCalled();
    expect(cache.read("turn-current", artifact)).toBe(pending);

    response.resolve(new Blob(["late but view remains open"]));
    const entry = await pending;
    expect(cache.get(artifact.versionId)).toBe(entry);
  });

  test("parent abort closes the cache, aborts reads, and revokes retained URLs once", async () => {
    const parent = new AbortController();
    const readContent = vi.fn<ReadContent>(abortAwareRead);
    readContent.mockResolvedValueOnce(new Blob(["cached"]));
    const cache = makeCache(readContent, parent.signal);
    const retained = await cache.read("turn-current", artifactWithVersion("ready"));
    const pending = cache.read("turn-current", artifactWithVersion("pending"));
    const rejected = expect(pending).rejects.toMatchObject({ name: "AbortError" });

    parent.abort();
    await rejected;
    cache.dispose();

    expect(readContent.mock.calls[1][0].signal?.aborted).toBe(true);
    expect(cache.get("version-ready")).toBeUndefined();
    expect(revokeUrl).toHaveBeenCalledExactlyOnceWith(retained.url);
    expect(vi.getTimerCount()).toBe(0);
    await expect(
      cache.read("turn-current", artifactWithVersion("ready")),
    ).rejects.toMatchObject({ name: "AbortError" });
    expect(readContent).toHaveBeenCalledTimes(2);
  });

  test("disposal rejects late completion before allocating another URL", async () => {
    const response = deferred<Blob>();
    const readContent = vi.fn<ReadContent>(() => response.promise);
    readContent.mockResolvedValueOnce(new Blob(["cached"]));
    const cache = makeCache(readContent);
    const retained = await cache.read("turn-current", artifactWithVersion("ready"));
    const pending = cache.read("turn-current", artifactWithVersion("late"));

    cache.dispose();
    cache.dispose();
    expect(vi.getTimerCount()).toBe(0);
    expect(readContent.mock.calls[1][0].signal?.aborted).toBe(true);
    response.resolve(new Blob(["late"]));
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });

    expect(cache.get("version-ready")).toBeUndefined();
    expect(cache.get("version-late")).toBeUndefined();
    expect(createUrl).toHaveBeenCalledTimes(1);
    expect(revokeUrl).toHaveBeenCalledExactlyOnceWith(retained.url);
  });

  test("an already aborted parent prevents dispatch", async () => {
    const parent = new AbortController();
    parent.abort();
    const readContent = vi.fn<ReadContent>(async () => new Blob(["unreachable"]));
    const cache = makeCache(readContent, parent.signal);

    await expect(
      cache.read("turn-current", artifactWithVersion("closed")),
    ).rejects.toMatchObject({ name: "AbortError" });
    expect(readContent).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });

  test("releases a synchronously failed read so a later read can succeed", async () => {
    const readContent = vi.fn<ReadContent>().mockImplementationOnce(() => {
      throw new TypeError("Read unavailable.");
    });
    readContent.mockResolvedValueOnce(new Blob(["ready"]));
    const cache = makeCache(readContent);
    const artifact = artifactWithVersion("retry");

    await expect(cache.read("turn-current", artifact)).rejects.toThrow(
      "Read unavailable.",
    );
    expect(vi.getTimerCount()).toBe(0);
    await expect(cache.read("turn-current", artifact)).resolves.toHaveProperty(
      "artifact",
      artifact,
    );
    expect(readContent).toHaveBeenCalledTimes(2);
  });

  test("reports a missing read handler without allocating request state", async () => {
    const cache = new ArtifactContentCache({
      sessionId: "session-current",
      readContent: undefined,
      signal: new AbortController().signal,
      getPinnedEntry: () => undefined,
    });
    caches.push(cache);

    await expect(
      cache.read("turn-current", artifactWithVersion("missing")),
    ).rejects.toThrow("Conversation artifact delivery is unavailable.");
    expect(createUrl).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });
});

function makeCache(
  readContent: ReadContent = async () => new Blob(["content"]),
  signal: AbortSignal = new AbortController().signal,
  getPinnedEntry: () => CachedArtifactContent | undefined = () => undefined,
): ArtifactContentCache {
  const cache = new ArtifactContentCache({
    sessionId: "session-current",
    readContent,
    signal,
    getPinnedEntry,
  });
  caches.push(cache);
  return cache;
}

async function fillCache(cache: ArtifactContentCache, count: number) {
  const entries: CachedArtifactContent[] = [];
  for (let index = 0; index < count; index += 1) {
    entries.push(await cache.read("turn-current", artifactWithVersion(index)));
  }
  return entries;
}

function artifactWithVersion(identity: string | number): ImportedLocalArtifact {
  return {
    artifactId: `artifact-${identity}`,
    versionId: `version-${identity}`,
    contentObjectId: `content-${identity}`,
    contentSizeBytes: 1,
    displayName: `${identity}.txt`,
    mediaType: "text/plain",
  };
}

function abortAwareRead({ signal }: Parameters<ReadContent>[0]): Promise<Blob> {
  return new Promise((_resolve, reject) => {
    signal!.addEventListener(
      "abort",
      () => reject(new DOMException("Read aborted.", "AbortError")),
      { once: true },
    );
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

function restoreUrlMethod(
  name: "createObjectURL" | "revokeObjectURL",
  descriptor: PropertyDescriptor | undefined,
) {
  if (descriptor === undefined) Reflect.deleteProperty(URL, name);
  else Object.defineProperty(URL, name, descriptor);
}
