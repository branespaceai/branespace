// @vitest-environment node
import { afterEach, expect, test, vi } from "vitest";
import { ApprovalObservation } from "./approvalObservation";

afterEach(() => vi.useRealTimers());
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}

test("a mode change waits for the old read and rejects its late result", async () => {
  const owner = new ApprovalObservation(), lifetime = new AbortController();
  owner.setActive(true);
  const old = deferred<string>();
  const read = vi.fn<(signal: AbortSignal, wait: number) => Promise<string>>()
    .mockReturnValueOnce(old.promise).mockResolvedValueOnce("current");
  const result = owner.read(lifetime.signal, read);
  expect(read.mock.calls[0]![1]).toBe(20_000);
  owner.setActive(false);
  expect(read.mock.calls[0]![0].aborted).toBe(true);
  await Promise.resolve();
  expect(read).toHaveBeenCalledTimes(1);
  old.resolve("stale");
  expect(await result).toBe("current");
  expect(read).toHaveBeenCalledTimes(2);
  expect(read.mock.calls[1]![1]).toBe(0);
});

test("genuine read failure remains a failure with no automatic retry", async () => {
  const owner = new ApprovalObservation(), lifetime = new AbortController();
  const error = new Error("read unavailable");
  const read = vi.fn(async () => { throw error; });
  await expect(owner.read(lifetime.signal, read)).rejects.toBe(error);
  expect(read).toHaveBeenCalledOnce();
});

test("repeated activity notifications preserve the same read and lifetime cancellation cannot restart it", async () => {
  const owner = new ApprovalObservation(), lifetime = new AbortController();
  owner.setActive(true);
  const old = deferred<string>();
  const read = vi.fn(() => old.promise);
  const result = owner.read(lifetime.signal, read);
  owner.setActive(true);
  lifetime.abort();
  owner.setActive(false);
  old.resolve("late");
  await expect(result).rejects.toMatchObject({ name: "AbortError" });
  expect(read).toHaveBeenCalledOnce();
});

test("background pause holds no request and activation or disposal releases it", async () => {
  vi.useFakeTimers();
  const owner = new ApprovalObservation(), lifetime = new AbortController();
  const resumed = vi.fn();
  const pause = owner.pause(lifetime.signal).then(resumed);
  await vi.advanceTimersByTimeAsync(4_999);
  expect(resumed).not.toHaveBeenCalled();
  owner.setActive(true);
  await pause;
  expect(resumed).toHaveBeenCalledOnce();
  owner.setActive(false);
  const stopped = owner.pause(lifetime.signal);
  lifetime.abort();
  await stopped;
  expect(vi.getTimerCount()).toBe(0);
});
