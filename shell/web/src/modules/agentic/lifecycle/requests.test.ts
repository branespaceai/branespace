import { afterEach, describe, expect, test, vi } from "vitest";
import { RequestScope } from "./requests";

describe("Agentic view request lifetime", () => {
  afterEach(() => vi.useRealTimers());

  test("view disposal aborts independent owner requests without aborting the parent", () => {
    vi.useFakeTimers();
    const parent = new AbortController();
    const scope = new RequestScope(parent.signal);
    const catalog = scope.request(8_000);
    const media = scope.request(60_000);

    scope.abortAll();

    expect(catalog.signal.aborted).toBe(true);
    expect(media.signal.aborted).toBe(true);
    expect(parent.signal.aborted).toBe(false);
    catalog.finish();
    media.finish();
    expect(vi.getTimerCount()).toBe(0);
  });

  test("finishing one owner request detaches its deadline and parent cancellation", () => {
    vi.useFakeTimers();
    const parent = new AbortController();
    const scope = new RequestScope(parent.signal);
    const completed = scope.request(8_000);
    const pending = scope.request(60_000);
    completed.finish();
    completed.finish();

    parent.abort();
    vi.advanceTimersByTime(8_000);

    expect(completed.signal.aborted).toBe(false);
    expect(pending.signal.aborted).toBe(true);
    pending.finish();
    expect(vi.getTimerCount()).toBe(0);
  });
});
