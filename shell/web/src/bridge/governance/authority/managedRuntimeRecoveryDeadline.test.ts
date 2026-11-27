import { describe, expect, test, vi } from "vitest";

import { ShellAuthorityRecoveryError } from "./browserBindingRecovery";
import {
  createStableShellAuthorityController,
  ManagedRuntimeReconciliationPendingError,
} from "./stableShellAuthority";
import { deferred, fakeRecovery, fakeSession, mutationResult, MUTATION_OPTIONS } from "./stableShellAuthority.test.fixture";
import type { TrustedShellSession } from "./trustedShellSession";

describe("managed runtime recovery deadline", () => {
  test("retires a failed review when its release changed, with a healthy new Core and no mounted copy", async () => {
    vi.useFakeTimers();
    const changed = { ...MUTATION_OPTIONS.plugin, sourceManifestDigest: "sha256:" + "c".repeat(64), runtimeReconciliationRequired: false };
    const inspect = vi.fn(async () => ({
      runtimeGenerationId: "runtime-fresh", entries: [changed], runtimeStarted: true, sourceErrorCount: 0, sourceConflictCount: 0,
      sourceDiscoveredCount: 1, lifecycleRecordCount: 1, lifecycleError: null, activationError: null,
      runtimeSourceErrorCount: 0, runtimeSourceConflictCount: 0, runtimeLifecycleError: null, runtimeActivationError: null,
      activatedRuntimeIdentities: [], activatedRuntimeIdentityOmittedCount: 0,
    }));
    const first = fakeSession("first", { inspectPluginInventory: inspect, lifecycleMutation: async () => { throw new Error("lost acceptance"); } });
    const fresh = fakeSession("fresh", { inspectPluginInventory: inspect });
    const recovery = fakeRecovery(async () => fresh.session);
    const requestId = "10000000-0000-4000-8000-000000000005";
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ request_id: requestId, phase: "failed", reason: "approval_changed",
      completed: 1, total: 2, stop_requested: false, attempt_id: null, resume_id: null }, { headers: { "Cache-Control": "no-store" } })));
    const controller = createStableShellAuthorityController(first.session, { ...recovery.value, retainPreparationReceipt: vi.fn() });
    try {
      const verify = vi.fn(async () => false);
      const pending = controller.reconcileManagedRuntime({ kind: "mutation", operation: "activate", options: MUTATION_OPTIONS, verify });
      await vi.advanceTimersByTimeAsync(3_000);
      expect(await pending).toMatchObject({ resolution: "preparation_interrupted", phase: "failed", reason: "approval_changed" });
      expect(controller.snapshot().state).toBe("active");
      expect(first.activatePlugin).toHaveBeenCalledOnce();
      expect(fresh.activatePlugin).not.toHaveBeenCalled();
      expect(verify).not.toHaveBeenCalled();
    } finally { controller.dispose(); vi.unstubAllGlobals(); vi.useRealTimers(); }
  });
  test("discovers a lost acceptance by its precommitted seed and waits for the exact replacement", async () => {
    vi.useFakeTimers();
    const first = fakeSession("first", { lifecycleMutation: async () => { throw new Error("response lost after dispatch"); } });
    const fresh = fakeSession("fresh");
    const recovery = fakeRecovery(async () => fresh.session);
    let phase = "preparing", stopRequested = false;
    const requestId = "10000000-0000-4000-8000-000000000005";
    const read = vi.fn<typeof fetch>(async () => Response.json({
      request_id: requestId, phase, completed: 1, total: 2, stop_requested: stopRequested,
      attempt_id: phase === "preparing" ? requestId : null, resume_id: null,
    }, { headers: { "Cache-Control": "no-store" } }));
    vi.stubGlobal("fetch", read);
    const controller = createStableShellAuthorityController(first.session, { ...recovery.value, retainPreparationReceipt: vi.fn() });
    try {
      const observer = vi.fn(), stopped = vi.fn(), verify = vi.fn(async () => true);
      const pending = controller.reconcileManagedRuntime({
        kind: "mutation", operation: "activate", options: MUTATION_OPTIONS, verify, onPreparationAccepted: observer, onPreparationStop: stopped,
      });
      await vi.advanceTimersByTimeAsync(6 * 60_000);
      expect(observer).toHaveBeenCalledOnce();
      expect(verify).not.toHaveBeenCalled();
      expect(recovery.renew).not.toHaveBeenCalled();
      expect(controller.snapshot().state).toBe("reconnecting");
      const token = (recovery.armManagedRuntimeHold.mock.calls[0] as unknown[])[3];
      expect(token).toEqual(expect.stringMatching(/^[A-Za-z0-9_-]{43}$/));
      expect(first.activatePlugin).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ preparationToken: token }));
      expect(read.mock.calls.every(([path, init]) => String(path).endsWith("/status") && new Headers(init?.headers).get("Authorization") === "Bearer " + token)).toBe(true);
      // The user can stop from another paired tab while the original batch stays open.
      stopRequested = true;
      await vi.advanceTimersByTimeAsync(4_001);
      expect(stopped).toHaveBeenCalledOnce();
      phase = "reconnecting";
      await vi.advanceTimersByTimeAsync(2_001);
      expect(await pending).toMatchObject({ resolution: "verified", responseLost: true });
      expect(verify).toHaveBeenCalledOnce();
    } finally {
      controller.dispose();
      vi.unstubAllGlobals();
      vi.useRealTimers();
    }
  });
  test.each([false, true])("waits for accepted database preparation through a slow restart (early invalidation: %s)", async (earlyInvalidation) => {
    vi.useFakeTimers();
    const receipt = mutationResult({ preparationAccepted: true, activated: null });
    const response = deferred<typeof receipt>();
    const first = fakeSession("first", { lifecycleMutation: () => response.promise });
    const fresh = fakeSession("fresh");
    const started = performance.now();
    const recovery = fakeRecovery(async () => {
      if (performance.now() - started < 89_000) throw new ShellAuthorityRecoveryError("transient");
      return fresh.session;
    });
    const controller = createStableShellAuthorityController(first.session, recovery.value);
    try {
      const verify = vi.fn(async () => true);
      const onPreparationAccepted = vi.fn();
      const result = controller.reconcileManagedRuntime({
        kind: "mutation", operation: "activate", options: MUTATION_OPTIONS, verify, onPreparationAccepted,
      }).catch((error) => error);
      await vi.advanceTimersByTimeAsync(0);
      if (earlyInvalidation) first.invalidate();
      response.resolve(receipt);
      await vi.advanceTimersByTimeAsync(75_001);
      expect(controller.snapshot().state).toBe("reconnecting");
      expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
      expect(verify).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(20_000);
      expect(await result).toMatchObject({ resolution: "verified", result: receipt });
      expect(onPreparationAccepted).toHaveBeenCalledOnce();
      expect(verify).toHaveBeenCalledExactlyOnceWith(fresh.session.commands, fresh.session.runtimeGenerationId, receipt);
      expect(first.activatePlugin).toHaveBeenCalledOnce();
      expect(recovery.clearManagedRuntimeHold).toHaveBeenCalledOnce();
    } finally {
      controller.dispose();
      vi.useRealTimers();
    }
  });

  test.each(["offline", "old generation"])("a known preparation can take over five minutes before verification (%s)", async (condition) => {
    vi.useFakeTimers();
    const receipt = mutationResult({ preparationAccepted: true, activated: null });
    const first = fakeSession("first", { lifecycleMutation: async () => receipt });
    const fresh = fakeSession("fresh");
    let ready = false;
    const recovery = fakeRecovery(async () => {
      if (!ready && condition === "old generation") return fakeSession("old", { runtimeGenerationId: first.session.runtimeGenerationId }).session;
      if (!ready) throw new ShellAuthorityRecoveryError("transient");
      return fresh.session;
    });
    const controller = createStableShellAuthorityController(first.session, recovery.value);
    try {
      const verify = vi.fn(async () => true);
      let settled = false;
      const pending = controller.reconcileManagedRuntime({
        kind: "mutation", operation: "activate", options: MUTATION_OPTIONS, verify,
      }).catch((error) => { settled = true; return error; });
      await vi.advanceTimersByTimeAsync(20 * 60_000);
      expect(settled).toBe(false);
      expect(verify).not.toHaveBeenCalled();
      expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
      ready = true;
      await vi.advanceTimersByTimeAsync(5_001);
      expect(await pending).toMatchObject({ resolution: "verified", result: receipt });
      expect(first.activatePlugin).toHaveBeenCalledOnce();
    } finally {
      controller.dispose();
      vi.useRealTimers();
    }
  });

  test("a sibling waits beyond30s for its owner's hold to clear without claiming it", async () => {
    vi.useFakeTimers();
    const first = fakeSession("sibling");
    const fresh = fakeSession("recovered");
    const started = performance.now();
    const recovery = fakeRecovery(async () => {
      if (performance.now() - started < 35_000) {
        throw new ShellAuthorityRecoveryError("managed_runtime_held");
      }
      return fresh.session;
    });
    const controller = createStableShellAuthorityController(first.session, recovery.value);
    try {
      first.invalidate();
      await vi.advanceTimersByTimeAsync(30_000);
      expect(controller.snapshot()).toEqual({ generation: 1, state: "reconnecting" });
      await vi.advanceTimersByTimeAsync(10_000);
      expect(controller.snapshot().state).toBe("active");
      await vi.advanceTimersByTimeAsync(75_000);
      expect(controller.snapshot().state).toBe("active");
      expect(first.activatePlugin).not.toHaveBeenCalled();
      expect(recovery.armManagedRuntimeHold).not.toHaveBeenCalled();
      expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
    } finally {
      controller.dispose();
      vi.useRealTimers();
    }
  });

  test("an open sibling discovering accepted preparation during rollover waits beyond its ordinary deadline", async () => {
    vi.useFakeTimers();
    const sibling = fakeSession("sibling"), fresh = fakeSession("fresh"), started = performance.now();
    const monitor = { read: vi.fn(), stop: vi.fn(), resume: vi.fn() };
    const recovery = fakeRecovery(async () => {
      const elapsed = performance.now() - started;
      if (elapsed < 2_000) throw new ShellAuthorityRecoveryError("managed_runtime_held");
      if (elapsed < 175_000) throw new ShellAuthorityRecoveryError("managed_runtime_held", monitor);
      return fresh.session;
    });
    const controller = createStableShellAuthorityController(sibling.session, recovery.value);
    try {
      sibling.invalidate();
      await vi.advanceTimersByTimeAsync(120_000);
      expect(controller.snapshot()).toMatchObject({ state: "reconnecting", preparation: monitor });
      await vi.advanceTimersByTimeAsync(70_000);
      expect(controller.snapshot()).toMatchObject({ state: "active" });
      expect(controller.snapshot().preparation).toBeUndefined();
      expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
      expect(sibling.activatePlugin).not.toHaveBeenCalled();
      expect(monitor.resume).not.toHaveBeenCalled();
    } finally { controller.dispose(); vi.useRealTimers(); }
  });

  test("waits through a supported drain before verifying the replacement without replay", async () => {
    vi.useFakeTimers();
    const first = fakeSession("first");
    const fresh = fakeSession("fresh");
    const started = performance.now();
    const recovery = fakeRecovery(async () => {
      if (performance.now() - started < 35_000) {
        throw new ShellAuthorityRecoveryError("transient");
      }
      return fresh.session;
    });
    const controller = createStableShellAuthorityController(first.session, recovery.value);
    try {
      const verify = vi.fn(async () => true);
      let settled = false;
      const result = controller.reconcileManagedRuntime({
        kind: "mutation", operation: "activate", options: MUTATION_OPTIONS, verify,
      }).then((value) => { settled = true; return value; }, (error) => {
        settled = true;
        return error;
      });
      await vi.advanceTimersByTimeAsync(30_000);
      expect(settled).toBe(false);
      expect(controller.snapshot().state).toBe("reconnecting");
      expect(verify).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(10_000);
      expect(await result).toMatchObject({ resolution: "verified" });
      expect(verify).toHaveBeenCalledOnce();
      expect(first.activatePlugin).toHaveBeenCalledOnce();
      expect(controller.snapshot().state).toBe("active");
    } finally {
      controller.dispose();
      vi.useRealTimers();
    }
  });

  test("expires a pending renewal at the shared deadline and retires its late session", async () => {
    vi.useFakeTimers();
    const first = fakeSession("first");
    const late = fakeSession("late");
    const renewal = deferred<TrustedShellSession>();
    const recovery = fakeRecovery(() => renewal.promise);
    const controller = createStableShellAuthorityController(first.session, recovery.value);
    try {
      const verify = vi.fn(async () => true);
      let result: unknown;
      const pending = controller.reconcileManagedRuntime({
        kind: "mutation", operation: "activate", options: MUTATION_OPTIONS, verify,
      }).catch((error) => { result = error; });
      await vi.advanceTimersByTimeAsync(74_999);
      expect(result).toBeUndefined();
      await vi.advanceTimersByTimeAsync(1);
      expect(result).toBeInstanceOf(ManagedRuntimeReconciliationPendingError);
      await pending;
      renewal.resolve(late.session);
      await vi.advanceTimersByTimeAsync(0);
      expect(late.isActive()).toBe(false);
      expect(verify).not.toHaveBeenCalled();
      expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
      expect(controller.snapshot().state).toBe("reconnecting");
      expect(first.activatePlugin).toHaveBeenCalledOnce();
    } finally {
      controller.dispose();
      vi.useRealTimers();
    }
  });

  test("verification retry waits for the prior renewal to retire before renewing again", async () => {
    vi.useFakeTimers();
    const first = fakeSession("first");
    const late = fakeSession("late");
    const fresh = fakeSession("fresh");
    const renewal = deferred<TrustedShellSession>();
    let oldRenewalSettled = false;
    const recovery = fakeRecovery(() => oldRenewalSettled
      ? Promise.resolve(fresh.session) : renewal.promise);
    const controller = createStableShellAuthorityController(first.session, recovery.value);
    try {
      const firstAttempt = controller.reconcileManagedRuntime({
        kind: "mutation", operation: "activate", options: MUTATION_OPTIONS,
        verify: async () => true,
      }).catch((error) => error);
      await vi.advanceTimersByTimeAsync(75_000);
      expect(await firstAttempt).toBeInstanceOf(ManagedRuntimeReconciliationPendingError);
      const retry = controller.reconcileManagedRuntime({
        kind: "verification", verify: async () => true,
      });
      const retryResult = retry.catch((error) => error);
      await vi.advanceTimersByTimeAsync(250);
      expect(recovery.renew).toHaveBeenCalledOnce();
      oldRenewalSettled = true;
      renewal.resolve(late.session);
      await vi.advanceTimersByTimeAsync(0);
      expect(await retryResult).toMatchObject({ resolution: "verified" });
      expect(late.isActive()).toBe(false);
      expect(fresh.isActive()).toBe(true);
      expect(recovery.renew).toHaveBeenCalledTimes(2);
      expect(first.activatePlugin).toHaveBeenCalledOnce();
    } finally {
      controller.dispose();
      vi.useRealTimers();
    }
  });

  test("rejects an elapsed-deadline reply even before the deadline timer is delivered", async () => {
    vi.useFakeTimers();
    const clock = vi.spyOn(performance, "now").mockReturnValue(0);
    const first = fakeSession("first");
    const late = fakeSession("late");
    const renewal = deferred<TrustedShellSession>();
    const recovery = fakeRecovery(() => renewal.promise);
    const controller = createStableShellAuthorityController(first.session, recovery.value);
    try {
      const verify = vi.fn(async () => true);
      const result = controller.reconcileManagedRuntime({
        kind: "mutation", operation: "activate", options: MUTATION_OPTIONS, verify,
      }).catch((error) => error);
      await vi.advanceTimersByTimeAsync(250);
      clock.mockReturnValue(75_001);
      renewal.resolve(late.session);
      await vi.advanceTimersByTimeAsync(0);
      expect(await result).toBeInstanceOf(ManagedRuntimeReconciliationPendingError);
      expect(late.isActive()).toBe(false);
      expect(verify).not.toHaveBeenCalled();
      expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
    } finally {
      controller.dispose();
      clock.mockRestore();
      vi.useRealTimers();
    }
  });
});
