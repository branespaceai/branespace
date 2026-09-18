import { describe, expect, test, vi } from "vitest";

import type {
  AgenticSpatialSurfaceV3,
  SpatialSemanticMessagePresentation,
} from "../../../contracts/relevance/spatial";
import { SpatialPresentationMedia } from "./presentationMedia";
import type { SpatialMediaTarget } from "./types";

type Request = Parameters<AgenticSpatialSurfaceV3["resolveMessagePresentation"]>[0];

function target(id: string, watermark = 1): SpatialMediaTarget {
  return {
    target: { sessionId: "session", turnId: "turn", messageBraneId: id },
    sourceWatermark: watermark,
  };
}

function presentation(id: string): SpatialSemanticMessagePresentation {
  return {
    files: [{ versionId: id, displayName: `${id}.txt`, mediaType: "text/plain" }],
    media: [],
  };
}

function deferred() {
  let resolve!: (value: SpatialSemanticMessagePresentation) => void;
  const promise = new Promise<SpatialSemanticMessagePresentation>((finish) => { resolve = finish; });
  return { promise, resolve };
}

describe("Spatial presentation-media lifetime", () => {
  test("retains exact ordered targets across equivalent updates without repeating reads", async () => {
    const pending = deferred();
    const requests: Request[] = [];
    const resolve = vi.fn((request: Request) => {
      requests.push(request);
      return requests.length === 1 ? pending.promise : Promise.resolve(presentation("second"));
    });
    const changed = vi.fn();
    const owner = new SpatialPresentationMedia(resolve, changed);
    const first = target("first");
    const second = target("second");
    try {
      owner.sync([first, second]);
      owner.sync([target("first"), target("second")]);
      expect(resolve).toHaveBeenCalledTimes(1);
      expect(requests[0]?.signal?.aborted).toBe(false);
      expect(requests[0]?.target).toEqual(first.target);
      expect(requests[0]?.sourceWatermark).toBe(1);
      pending.resolve(presentation("first"));
      await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(2));
      expect(requests.map((request) => request.target.messageBraneId)).toEqual(["first", "second"]);
      expect(owner.filesFor(first)[0]?.versionId).toBe("first");
      expect(owner.filesFor(second)[0]?.versionId).toBe("second");
      owner.sync([first, second]);
      expect(resolve).toHaveBeenCalledTimes(2);
    } finally {
      owner.dispose();
    }
    expect(owner.filesFor(first)).toEqual([]);
    expect(owner.filesFor(second)).toEqual([]);
  });

  test("rejects a late result for the same message under an older watermark", async () => {
    const pending = deferred();
    const requests: Request[] = [];
    const resolve = vi.fn((request: Request) => {
      requests.push(request);
      return requests.length === 1 ? pending.promise : Promise.resolve(presentation("current"));
    });
    const changed = vi.fn();
    const owner = new SpatialPresentationMedia(resolve, changed);
    const old = target("message", 1);
    const current = target("message", 2);
    try {
      owner.sync([old]);
      owner.sync([current]);
      expect(requests[0]?.signal?.aborted).toBe(true);
      pending.resolve(presentation("stale"));
      await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(1));
      expect(requests.map((request) => request.sourceWatermark)).toEqual([1, 2]);
      expect(owner.filesFor(old)).toEqual([]);
      expect(owner.filesFor(current)[0]?.versionId).toBe("current");
    } finally {
      owner.dispose();
    }
  });

  test("disposal aborts pending reads and prevents late publication or new work", async () => {
    const pending = deferred();
    const requests: Request[] = [];
    const resolve = vi.fn((request: Request) => {
      requests.push(request);
      return pending.promise;
    });
    const changed = vi.fn();
    const owner = new SpatialPresentationMedia(resolve, changed);
    const first = target("first");
    owner.sync([first, target("queued")]);
    owner.dispose();
    owner.dispose();
    expect(requests[0]?.signal?.aborted).toBe(true);
    pending.resolve(presentation("late"));
    await pending.promise;
    await new Promise<void>((finish) => setTimeout(finish, 0));
    owner.sync([target("new")]);
    expect(resolve).toHaveBeenCalledTimes(1);
    expect(changed).not.toHaveBeenCalled();
    expect(owner.filesFor(first)).toEqual([]);
    expect(owner.previewsFor(first)).toEqual([]);
  });
});
