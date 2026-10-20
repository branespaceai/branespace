import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { BrowserBindingStore } from "../../browserBindings/browserBindingStore";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type { TrustedShellSession } from "../governance/authority/trustedShellSession";
import { renewBrowserBinding } from "../governance/authority/browserBindingClient";
import { ApiClientError } from "../transport/apiClient";
import { restartBranespace } from "./runtimeRestartClient";
import { createRuntimeRestartRequest, RUNTIME_RESTART_UNAVAILABLE } from "./runtimeRestartRequest";

vi.mock("../governance/authority/browserBindingClient", () => ({ renewBrowserBinding: vi.fn() }));
const renew = vi.mocked(renewBrowserBinding);
const store = { load: vi.fn(async () => ({ state: "active", bindingId: "binding" })) } as unknown as BrowserBindingStore;

function session(generation = "old", lifetime = "old-lifetime", restart = vi.fn(async () => undefined)) {
  return { runtimeGenerationId: generation, supervisorLifetimeId: lifetime,
    requestRuntimeRestart: restart, invalidate: vi.fn() } as unknown as TrustedShellSession;
}
function renewal(value: TrustedShellSession) { return { session: value } as Awaited<ReturnType<typeof renewBrowserBinding>>; }

beforeEach(() => { vi.useFakeTimers(); renew.mockReset(); });
afterEach(() => { vi.useRealTimers(); });

test("the fixed request binds confirmation to one exact generation and rejects malformed receipts", async () => {
  const post = vi.fn(async () => ({ state: "restarting", generation_id: "generation" }));
  const request = createRuntimeRestartRequest({ post } as unknown as TrustedRouteClient, "generation");
  await request();
  expect(post).toHaveBeenCalledWith("/api/v1/shell/runtime/restart", expect.objectContaining({
    body: { expected_generation_id: "generation", confirmed: true }, acceptedStatuses: [202],
    errorDetails: { 503: [RUNTIME_RESTART_UNAVAILABLE] },
  }));
  post.mockResolvedValueOnce({ state: "restarting", generation_id: "wrong" });
  await expect(request()).rejects.toThrow("could not be verified");
});

test.each([
  new ApiClientError("lost", "network"),
  new ApiClientError("service unavailable", "http", 503),
])("an uncertain response (%s) never repeats restart and only new generation plus lifetime permit reload", async error => {
  const restart = vi.fn().mockRejectedValue(error);
  const initial = session("old", "old-lifetime", restart);
  const old = session();
  const pluginRollover = session("new", "old-lifetime");
  const replacement = session("newer", "new-lifetime");
  renew.mockResolvedValueOnce(renewal(initial)).mockResolvedValueOnce(renewal(old))
    .mockResolvedValueOnce(renewal(pluginRollover)).mockResolvedValueOnce(renewal(replacement));
  const reload = vi.fn();
  const pending = restartBranespace({ store, reload });
  await vi.advanceTimersByTimeAsync(1_500);
  expect(reload).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(2_000);
  await pending;
  expect(restart).toHaveBeenCalledTimes(1);
  expect(reload).toHaveBeenCalledTimes(1);
  for (const item of [initial, old, pluginRollover, replacement]) expect(item.invalidate).toHaveBeenCalledOnce();
  // Recovery never mutates or clears the durable hold store.
  expect(Object.keys(store)).toEqual(["load"]);
});

test.each([401, 403, 404, 409, 422, 503])("definite HTTP %s rejection makes no retry or reload", async status => {
  const initial = session("old", "life", vi.fn().mockRejectedValue(new ApiClientError(
    "rejected", "http", status, status === 503 ? RUNTIME_RESTART_UNAVAILABLE : undefined,
  )));
  renew.mockResolvedValue(renewal(initial));
  const reload = vi.fn();
  await expect(restartBranespace({ store, reload })).rejects.toThrow(status === 409 ? "already changed" : "not accepted");
  expect(renew).toHaveBeenCalledOnce();
  expect(initial.requestRuntimeRestart).toHaveBeenCalledOnce();
  expect(initial.invalidate).toHaveBeenCalledOnce();
  expect(reload).not.toHaveBeenCalled();
});

test("an unchanged Core reaches a bounded unverified outcome without repeat effects", async () => {
  const initial = session();
  renew.mockResolvedValue(renewal(initial));
  const reload = vi.fn();
  const pending = restartBranespace({ store, reload });
  const checked = expect(pending).rejects.toThrow("restart could not be verified");
  await vi.advanceTimersByTimeAsync(250_000);
  await checked;
  expect(initial.requestRuntimeRestart).toHaveBeenCalledOnce();
  expect(reload).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
});

test("disposing the page stops verification without replaying an admitted restart", async () => {
  const initial = session();
  renew.mockResolvedValue(renewal(initial));
  const controller = new AbortController();
  const reload = vi.fn();
  const pending = restartBranespace({ store, reload, signal: controller.signal });
  const checked = expect(pending).rejects.toThrow();
  await vi.advanceTimersByTimeAsync(100);
  controller.abort();
  await checked;
  expect(initial.requestRuntimeRestart).toHaveBeenCalledOnce();
  expect(reload).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
});

test("missing binding or unavailable Core cannot dispatch restart", async () => {
  await expect(restartBranespace({ store: { load: async () => undefined } as unknown as BrowserBindingStore })).rejects.toThrow("Reconnect");
  expect(renew).not.toHaveBeenCalled();
  renew.mockRejectedValue(new Error("network down"));
  await expect(restartBranespace({ store })).rejects.toThrow("could not be reached");
});
