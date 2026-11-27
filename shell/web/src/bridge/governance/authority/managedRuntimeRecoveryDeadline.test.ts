import { describe, expect, test, vi } from "vitest";

import { ShellAuthorityRecoveryError } from "./browserBindingRecovery";
import {
  createStableShellAuthorityController,
  ManagedRuntimeReconciliationPendingError,
} from "./stableShellAuthority";
import { deferred, fakeRecovery, fakeSession, mutationResult, MUTATION_OPTIONS } from "./stableShellAuthority.test.fixture";
import type { TrustedShellSession } from "./trustedShellSession";

describe("managed runtime recovery deadline", () => {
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

  test.each(["offline", "old generation"])("a stalled database preparation supports read-only verification (%s)", async (condition) => {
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
      await vi.advanceTimersByTimeAsync(5 * 60_000 - 1);
      expect(settled).toBe(false);
      await vi.advanceTimersByTimeAsync(1);
      expect(await pending).toBeInstanceOf(ManagedRuntimeReconciliationPendingError);
      expect(verify).not.toHaveBeenCalled();
      expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
      ready = true;
      const retry = controller.reconcileManagedRuntime({ kind: "verification", verify });
      await vi.advanceTimersByTimeAsync(250);
      expect(await retry).toMatchObject({ resolution: "verified", result: receipt });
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
