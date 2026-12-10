// @vitest-environment node
import { afterEach, expect, test, vi } from "vitest";
import { fetchJson, startRequestDeadline } from "./apiClient";

afterEach(() => vi.useRealTimers());

function abortedFetch(_input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  return new Promise((_resolve, reject) => {
    const abort = () => reject(init?.signal?.reason);
    init?.signal?.addEventListener("abort", abort, { once: true });
    if (init?.signal?.aborted) abort();
  });
}

test("transport distinguishes a deadline from caller cancellation without exposing its reason", async () => {
  vi.useFakeTimers();
  for (const timeout of [true, false]) {
    const controller = new AbortController();
    const dispose = startRequestDeadline(controller, 100);
    const result = fetchJson("/read", { apiBase: "http://localhost", fetchImpl: abortedFetch, signal: controller.signal }).catch(error => error);
    if (timeout) await vi.advanceTimersByTimeAsync(100);
    else controller.abort(new Error("private cancellation context"));
    expect(await result).toMatchObject({ kind: "aborted", message: timeout
      ? "The local request timed out. Try again." : "The local request was cancelled." });
    dispose();
    expect(vi.getTimerCount()).toBe(0);
  }
});

test("completed reads clear their deadline and never later abort a reused signal", async () => {
  vi.useFakeTimers();
  const controller = new AbortController();
  const dispose = startRequestDeadline(controller, 100);
  dispose();
  await vi.advanceTimersByTimeAsync(100);
  expect(controller.signal.aborted).toBe(false);
  expect(vi.getTimerCount()).toBe(0);
});
