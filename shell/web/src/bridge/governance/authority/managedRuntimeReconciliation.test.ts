import { describe, expect, test, vi } from "vitest";

import type { FullRestartRecoveryNotice } from "../../../contracts/plugins/pluginLifecycle";
import { ApiClientError } from "../../transport/apiClient";
import { ShellAuthorityRecoveryError } from "./browserBindingRecovery";
import {
  ManagedRuntimeGenerationUnchangedError,
  ManagedRuntimeHoldUnavailableError,
  ManagedRuntimeReconciliationPendingError,
  ShellAuthorityUnavailableError,
  createStableShellAuthorityController,
  type StableShellAuthorityController,
} from "./stableShellAuthority";
import {
  MUTATION_OPTIONS,
  deferred,
  fakeRecovery,
  fakeSession,
  mutationResult,
} from "./stableShellAuthority.test.fixture";
import type { TrustedShellSession } from "./trustedShellSession";

describe("stable Shell authority controller", () => {
  test("releases the exact hold after an agent-busy refusal without retiring the running generation", async () => {
    const busy = new ApiClientError("Please try again after all agents finish.", "http", 422);
    const lifecycleMutation = vi.fn().mockRejectedValue(busy);
    const first = fakeSession("first", { lifecycleMutation });
    const recovery = fakeRecovery(async () => fakeSession("unused").session);
    const verify = vi.fn();
    const controller = createStableShellAuthorityController(first.session, recovery.value);
    try {
      await expect(controller.reconcileManagedRuntime({
        kind: "mutation", operation: "activate", options: MUTATION_OPTIONS, verify,
      })).rejects.toBe(busy);
      expect(controller.snapshot()).toEqual({ generation: 1, state: "active" });
      expect(first.isActive()).toBe(true);
      expect(recovery.clearManagedRuntimeHold).toHaveBeenCalledOnce();
      expect(recovery.renew).not.toHaveBeenCalled();
      expect(verify).not.toHaveBeenCalled();
      expect(lifecycleMutation).toHaveBeenCalledOnce();
      await expect(controller.commands.queryMemoryItems({ limit: 1 })).resolves.toBe("first");
    } finally {
      controller.dispose();
    }
  });

  test.each([false, true])("holds the recovered generation locked until managed runtime verification (preparation accepted: %s)", async (preparationAccepted) => {
    vi.useFakeTimers();
    try {
      const result = mutationResult(preparationAccepted ? { preparationAccepted: true, activated: null } : {});
      const first = fakeSession("first", { lifecycleMutation: async () => result });
      const second = fakeSession("second");
      const recoveryGate = deferred<TrustedShellSession>();
      const verificationGate = deferred<boolean>();
      const recovery = fakeRecovery(() => recoveryGate.promise);
      const verify = vi.fn(() => verificationGate.promise);
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );
      const reconciliation = controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify,
      });

      expect(controller.snapshot()).toEqual({
        generation: 1,
        state: "reconnecting",
      });
      await Promise.resolve();
      await Promise.resolve();
      expect(first.isActive()).toBe(false);
      expect(recovery.renew).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(249);
      expect(recovery.renew).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1);
      expect(recovery.renew).toHaveBeenCalledOnce();
      await expect(
        controller.commands.queryMemoryItems({ limit: 1 }),
      ).rejects.toBeInstanceOf(ShellAuthorityUnavailableError);

      recoveryGate.resolve(second.session);
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      expect(controller.snapshot()).toEqual({
        generation: 2,
        state: "reconnecting",
      });
      expect(verify).toHaveBeenCalledOnce();
      expect(verify).toHaveBeenCalledWith(second.session.commands, "runtime-second", result);
      expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
      await expect(
        controller.commands.queryMemoryItems({ limit: 1 }),
      ).rejects.toBeInstanceOf(ShellAuthorityUnavailableError);

      verificationGate.resolve(true);
      await reconciliation;

      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
      await expect(
        controller.commands.queryMemoryItems({ limit: 1 }),
      ).resolves.toBe("second");
      expect(recovery.renew).toHaveBeenCalledOnce();
      expect(first.activatePlugin).toHaveBeenCalledOnce();
      expect(second.activatePlugin).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  test("publishes the hold before exact lifecycle dispatch and rejects re-entrant commands", async () => {
    const result = mutationResult({ runtimeReconciliation: "not_required" });
    let controller!: StableShellAuthorityController;
    const lifecycleMutation = vi.fn(async () => {
      expect(recovery.armManagedRuntimeHold).toHaveBeenCalledWith(
        "supervisor-stable",
        "runtime-first",
        expect.objectContaining({
          operation: "activate",
          pluginId: "ai.branespace.example",
        }),
      );
      expect(controller.snapshot()).toEqual({
        generation: 1,
        state: "reconnecting",
      });
      await expect(
        controller.commands.queryMemoryItems({ limit: 1 }),
      ).rejects.toBeInstanceOf(ShellAuthorityUnavailableError);
      return result;
    });
    const first = fakeSession("first", { lifecycleMutation });
    const recovery = fakeRecovery(async () => fakeSession("unused").session);
    controller = createStableShellAuthorityController(
      first.session,
      recovery.value,
    );

    await expect(
      controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify: async () => false,
      }),
    ).resolves.toEqual({
      result,
      responseLost: false,
      resolution: "verified",
    });

    expect(lifecycleMutation).toHaveBeenCalledOnce();
    expect(recovery.armManagedRuntimeHold).toHaveBeenCalledOnce();
    expect(recovery.clearManagedRuntimeHold).toHaveBeenCalledWith(
      "50000000-0000-4000-8000-000000000005",
      "supervisor-stable",
      "runtime-first",
    );
    expect(controller.snapshot()).toEqual({ generation: 1, state: "active" });
    expect(recovery.renew).not.toHaveBeenCalled();
  });

  test("keeps a recovered generation locked after bounded verification and retries only readback", async () => {
    vi.useFakeTimers();
    try {
      const first = fakeSession("first");
      const second = fakeSession("second");
      const recovery = fakeRecovery(async () => second.session);
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );
      const verify = vi.fn(async () => false);
      const reconciliation = controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify,
      });
      const rejected = expect(reconciliation).rejects.toBeInstanceOf(
        ManagedRuntimeReconciliationPendingError,
      );

      await vi.advanceTimersByTimeAsync(9_000);
      await rejected;
      expect(verify).toHaveBeenCalledTimes(5);
      expect(controller.snapshot()).toEqual({
        generation: 2,
        state: "reconnecting",
      });
      await expect(
        controller.commands.queryMemoryItems({ limit: 1 }),
      ).rejects.toBeInstanceOf(ShellAuthorityUnavailableError);

      const retryVerify = vi.fn(async () => true);
      await controller.reconcileManagedRuntime({
        kind: "verification",
        verify: retryVerify,
      });
      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
      expect(retryVerify).toHaveBeenCalledOnce();
      expect(first.activatePlugin).toHaveBeenCalledOnce();
      expect(recovery.renew).toHaveBeenCalledOnce();
    } finally {
      vi.useRealTimers();
    }
  });

  test("bounds verification across repeatedly invalidated candidate sessions", async () => {
    vi.useFakeTimers();
    try {
      const first = fakeSession("first", { runtimeGenerationId: "runtime-a" });
      const candidates = Array.from({ length: 5 }, (_, index) =>
        fakeSession(`candidate-${index}`, {
          runtimeGenerationId: `runtime-${index + 1}`,
        }),
      );
      let renewalIndex = 0;
      const recovery = fakeRecovery(async () => {
        const next = candidates[renewalIndex];
        renewalIndex += 1;
        if (next === undefined) throw new Error("unexpected renewal");
        return next.session;
      });
      let verificationIndex = 0;
      const verify = vi.fn(async () => {
        candidates[verificationIndex]?.invalidate();
        verificationIndex += 1;
        return false;
      });
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );
      const reconciliation = controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify,
      });
      const rejected = expect(reconciliation).rejects.toBeInstanceOf(
        ManagedRuntimeReconciliationPendingError,
      );

      for (let attempt = 0; attempt < 5; attempt += 1) {
        await vi.advanceTimersByTimeAsync(250);
      }
      await rejected;

      expect(verify).toHaveBeenCalledTimes(5);
      expect(recovery.renew).toHaveBeenCalledTimes(5);
      expect(controller.snapshot().state).toBe("reconnecting");
      controller.dispose();
    } finally {
      vi.useRealTimers();
    }
  });

  test("treats a 503 after dispatch as response loss without retrying the mutation", async () => {
    vi.useFakeTimers();
    try {
      const mutate = vi.fn(async () => {
        throw new ApiClientError("response interrupted", "http", 503);
      });
      const first = fakeSession("first", { lifecycleMutation: mutate });
      const second = fakeSession("second");
      const recovery = fakeRecovery(async () => second.session);
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );
      const verify = vi.fn(async (_inventory, generationId: string) =>
        generationId === "runtime-second"
      );
      const reconciliation = controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify,
      });

      await vi.advanceTimersByTimeAsync(250);
      await expect(reconciliation).resolves.toEqual({
        result: undefined,
        responseLost: true,
        resolution: "verified",
      });
      expect(mutate).toHaveBeenCalledOnce();
      expect(verify).toHaveBeenCalledOnce();
      expect(recovery.armManagedRuntimeHold).toHaveBeenCalledOnce();
      expect(recovery.clearManagedRuntimeHold).toHaveBeenCalledWith(
        "50000000-0000-4000-8000-000000000005",
        "supervisor-stable",
        "runtime-first",
      );
      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
    } finally {
      vi.useRealTimers();
    }
  });

  test("retires the exact hold after a full supervisor restart without verifying the prior command", async () => {
    vi.useFakeTimers();
    try {
      const mutate = vi.fn(async () => {
        throw new ApiClientError("response interrupted", "http", 503);
      });
      const first = fakeSession("first", {
        supervisorLifetimeId: "supervisor-a",
        runtimeGenerationId: "runtime-a",
        lifecycleMutation: mutate,
      });
      const restarted = fakeSession("restarted", {
        supervisorLifetimeId: "supervisor-b",
        runtimeGenerationId: "runtime-a",
      });
      let renewalNotice!: FullRestartRecoveryNotice;
      const recovery = fakeRecovery(async () => ({
        session: restarted.session,
        recoveryNotice: renewalNotice,
      }));
      renewalNotice = recovery.recoveryNotice;
      const verify = vi.fn(async () => true);
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );

      const reconciliation = controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify,
      });
      await vi.advanceTimersByTimeAsync(250);

      await expect(reconciliation).resolves.toEqual({
        result: undefined,
        responseLost: true,
        resolution: "full_restart_recovered",
        recoveryNotice: expect.objectContaining({
          message: expect.stringContaining(
            "earlier plugin command outcome was not verified",
          ),
          acknowledge: expect.any(Function),
        }),
      });
      expect(mutate).toHaveBeenCalledOnce();
      expect(verify).not.toHaveBeenCalled();
      expect(
        recovery.retireManagedRuntimeHoldAfterSupervisorRestart,
      ).not.toHaveBeenCalled();
      expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
      const publishedNotice = controller.snapshot().recoveryNotice;
      expect(controller.snapshot()).toEqual({
        generation: 2,
        state: "active",
        recoveryNotice: publishedNotice,
      });
      expect(publishedNotice).toBeDefined();
      await expect(
        controller.commands.queryMemoryItems({ limit: 1 }),
      ).resolves.toBe("restarted");
      await publishedNotice?.acknowledge();
      expect(recovery.acknowledgeRecoveryNotice).toHaveBeenCalledOnce();
      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
    } finally {
      vi.useRealTimers();
    }
  });

  test("rejects same-runtime renewal and verifies the exact later generation", async () => {
    vi.useFakeTimers();
    try {
      const first = fakeSession("first", { runtimeGenerationId: "runtime-a" });
      const stale = fakeSession("stale", { runtimeGenerationId: "runtime-a" });
      const fresh = fakeSession("fresh", { runtimeGenerationId: "runtime-b" });
      const recovery = fakeRecovery(
        vi
          .fn<() => Promise<TrustedShellSession>>()
          .mockResolvedValueOnce(stale.session)
          .mockResolvedValueOnce(fresh.session),
      );
      const verify = vi.fn(
        async (
          _inventory: unknown,
          _runtimeGenerationId: string,
          _result: unknown,
        ) => true,
      );
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );
      const reconciliation = controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify,
      });

      await vi.advanceTimersByTimeAsync(250);
      expect(verify).not.toHaveBeenCalled();
      expect(stale.isActive()).toBe(false);
      await vi.advanceTimersByTimeAsync(250);
      await reconciliation;

      expect(recovery.renew).toHaveBeenCalledTimes(2);
      expect(verify).toHaveBeenCalledOnce();
      expect(verify.mock.calls[0]?.[0]).toBe(fresh.session.commands);
      expect(verify.mock.calls[0]?.[1]).toBe("runtime-b");
      expect(controller.snapshot()).toEqual({ generation: 3, state: "active" });
    } finally {
      vi.useRealTimers();
    }
  });

  test.each(["installed", "development"] as const)("%s stops offering verification when an ambiguous command never produces a new runtime generation", async (runtimeKind) => {
    vi.useFakeTimers();
    try {
      const mutate = vi.fn(async () => {
        throw new ApiClientError("response interrupted", "http", 503);
      });
      const first = fakeSession("first", {
        runtimeGenerationId: "runtime-a",
        lifecycleMutation: mutate,
      });
      const sameGenerationSessions = Array.from({ length: 18 }, (_, index) =>
        fakeSession(`same-${index}`, { runtimeGenerationId: "runtime-a" }),
      );
      const recovery = fakeRecovery(
        vi
          .fn<() => Promise<TrustedShellSession>>()
          .mockImplementation(async () => {
            const next = sameGenerationSessions.shift();
            if (next === undefined) throw new Error("unexpected renewal");
            return next.session;
          }),
      );
      const verify = vi.fn(async () => true);
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
        { runtimeKind },
      );

      const reconciliation = controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify,
      });
      const rejected = expect(reconciliation).rejects.toBeInstanceOf(
        ManagedRuntimeGenerationUnchangedError,
      );

      await vi.advanceTimersByTimeAsync(75_000);
      await rejected;
      expect(mutate).toHaveBeenCalledOnce();
      expect(recovery.renew).toHaveBeenCalledTimes(18);
      expect(verify).not.toHaveBeenCalled();
      expect(controller.snapshot()).toEqual({
        generation: 19,
        state: "reconnecting",
      });
    } finally {
      vi.useRealTimers();
    }
  });

  test("releases the managed hold when authority expires before command dispatch", async () => {
    vi.useFakeTimers();
    try {
      const first = fakeSession("first", { runtimeGenerationId: "runtime-a" });
      const renewed = fakeSession("renewed", {
        runtimeGenerationId: "runtime-a",
      });
      const recovery = fakeRecovery(async () => renewed.session);
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );
      const verify = vi.fn(async () => true);

      const unsubscribe = controller.subscribe((snapshot) => {
        if (snapshot.state === "reconnecting") first.invalidate();
      });
      const reconciliation = controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify,
      });

      await expect(reconciliation).rejects.toBeInstanceOf(
        ShellAuthorityUnavailableError,
      );
      expect(verify).not.toHaveBeenCalled();
      expect(first.activatePlugin).not.toHaveBeenCalled();
      unsubscribe();
      expect(controller.snapshot()).toEqual({
        generation: 1,
        state: "reconnecting",
      });

      await vi.advanceTimersByTimeAsync(250);
      expect(recovery.renew).toHaveBeenCalledOnce();
      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
      await expect(
        controller.commands.queryMemoryItems({ limit: 1 }),
      ).resolves.toBe("renewed");
    } finally {
      vi.useRealTimers();
    }
  });

  test("bounds managed renewal failures and exposes a verification-only retry", async () => {
    vi.useFakeTimers();
    try {
      const first = fakeSession("first");
      const fresh = fakeSession("fresh");
      const renew = vi
        .fn<() => Promise<TrustedShellSession>>()
        .mockRejectedValue(new ShellAuthorityRecoveryError("transient"));
      const recovery = fakeRecovery(renew);
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );
      const reconciliation = controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify: async () => true,
      });
      const rejected = expect(reconciliation).rejects.toBeInstanceOf(
        ManagedRuntimeReconciliationPendingError,
      );

      await vi.advanceTimersByTimeAsync(75_000);
      await rejected;
      expect(recovery.renew).toHaveBeenCalledTimes(18);
      expect(controller.snapshot().state).toBe("reconnecting");
      expect(first.activatePlugin).toHaveBeenCalledOnce();

      renew.mockResolvedValue(fresh.session);
      const retry = controller.reconcileManagedRuntime({
        kind: "verification",
        verify: async () => true,
      });
      await vi.advanceTimersByTimeAsync(250);
      await retry;
      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
      expect(first.activatePlugin).toHaveBeenCalledOnce();
    } finally {
      vi.useRealTimers();
    }
  });

  test("releases a pre-command hold when reconciliation is not required", async () => {
    const result = mutationResult({ runtimeReconciliation: "not_required" });
    const first = fakeSession("first", {
      lifecycleMutation: async () => result,
    });
    const recovery = fakeRecovery(async () => fakeSession("unused").session);
    const controller = createStableShellAuthorityController(
      first.session,
      recovery.value,
    );
    await expect(
      controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify: async () => false,
      }),
    ).resolves.toEqual({
      result,
      responseLost: false,
      resolution: "verified",
    });
    expect(controller.snapshot()).toEqual({ generation: 1, state: "active" });
    expect(first.isActive()).toBe(true);
    expect(recovery.renew).not.toHaveBeenCalled();
    expect(recovery.armManagedRuntimeHold).toHaveBeenCalledWith(
      "supervisor-stable",
      "runtime-first",
      expect.objectContaining({ operation: "activate" }),
    );
    expect(recovery.clearManagedRuntimeHold).toHaveBeenCalledWith(
      "50000000-0000-4000-8000-000000000005",
      "supervisor-stable",
      "runtime-first",
    );
  });

  test.each([
    {
      label: "same-release reinstall",
      operation: "install" as const,
      plugin: MUTATION_OPTIONS.plugin,
      command: "installPlugin" as const,
    },
    {
      label: "already-active activation",
      operation: "activate" as const,
      plugin: {
        ...MUTATION_OPTIONS.plugin,
        activated: true,
        runtimeLoaded: true,
        runtimeState: "loaded",
      },
      command: "activatePlugin" as const,
    },
    {
      label: "disable from a non-enabled installed state",
      operation: "disable" as const,
      plugin: {
        ...MUTATION_OPTIONS.plugin,
        lifecycleState: "installed",
        enabled: false,
      },
      command: "disablePlugin" as const,
    },
  ])(
    "arms before and exactly clears a coherent $label no-change command",
    async ({ operation, plugin, command }) => {
      const result = mutationResult({
        operation,
        runtimeReconciliation: "not_required",
      });
      const first = fakeSession("first", {
        lifecycleMutation: async () => result,
      });
      const recovery = fakeRecovery(async () => fakeSession("unused").session);
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );

      await expect(
        controller.reconcileManagedRuntime({
          kind: "mutation",
          operation,
          options: { plugin },
          verify: async () => false,
        }),
      ).resolves.toEqual({
        result,
        responseLost: false,
        resolution: "verified",
      });

      expect(first[command]).toHaveBeenCalledOnce();
      expect(recovery.armManagedRuntimeHold).toHaveBeenCalledWith(
        "supervisor-stable",
        "runtime-first",
        expect.objectContaining({
          operation,
          pluginId: plugin.pluginId,
          activated: plugin.activated,
          lifecycleState: plugin.lifecycleState,
        }),
      );
      expect(recovery.clearManagedRuntimeHold).toHaveBeenCalledWith(
        "50000000-0000-4000-8000-000000000005",
        "supervisor-stable",
        "runtime-first",
      );
      expect(controller.snapshot()).toEqual({ generation: 1, state: "active" });
    },
  );

  test("does not dispatch when durable managed-hold storage fails", async () => {
    const first = fakeSession("first");
    const recovery = fakeRecovery(async () => {
      throw new ShellAuthorityRecoveryError("managed_runtime_held");
    });
    recovery.armManagedRuntimeHold.mockRejectedValueOnce(
      new Error("managed runtime hold already armed"),
    );
    const controller = createStableShellAuthorityController(
      first.session,
      recovery.value,
    );

    await expect(
      controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify: async () => false,
      }),
    ).rejects.toMatchObject({
      name: "ManagedRuntimeHoldUnavailableError",
      message: expect.stringContaining("No lifecycle mutation was dispatched"),
    });

    expect(first.activatePlugin).not.toHaveBeenCalled();
    expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
    expect(controller.snapshot()).toEqual({
      generation: 1,
      state: "reconnecting",
    });
    controller.dispose();
  });

  test("polls custody after a sibling hold blocks dispatch and resumes when it clears", async () => {
    vi.useFakeTimers();
    try {
      const first = fakeSession("first");
      const renewed = fakeSession("renewed");
      const recovery = fakeRecovery(
        vi
          .fn<() => Promise<TrustedShellSession>>()
          .mockRejectedValueOnce(
            new ShellAuthorityRecoveryError("managed_runtime_held"),
          )
          .mockResolvedValueOnce(renewed.session),
      );
      recovery.armManagedRuntimeHold.mockRejectedValueOnce(
        new Error("sibling hold is pending"),
      );
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );

      await expect(
        controller.reconcileManagedRuntime({
          kind: "mutation",
          operation: "activate",
          options: MUTATION_OPTIONS,
          verify: async () => false,
        }),
      ).rejects.toBeInstanceOf(ManagedRuntimeHoldUnavailableError);

      expect(first.activatePlugin).not.toHaveBeenCalled();
      expect(controller.snapshot().state).toBe("reconnecting");
      await Promise.resolve();
      expect(recovery.renew).toHaveBeenCalledOnce();

      await vi.advanceTimersByTimeAsync(250);
      expect(recovery.renew).toHaveBeenCalledTimes(2);
      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
      await expect(
        controller.commands.queryMemoryItems({ limit: 1 }),
      ).resolves.toBe("renewed");
    } finally {
      vi.useRealTimers();
    }
  });

  test.each([
    { runtimeKind: "installed", runtimeReconciliation: "not_required" },
    { runtimeKind: "development", runtimeReconciliation: "manual_development_restart" },
  ] as const)("does not unlock $runtimeKind/$runtimeReconciliation when an exact durable hold cannot be cleared", async ({ runtimeKind, runtimeReconciliation }) => {
    const result = mutationResult({ runtimeReconciliation });
    const first = fakeSession("first", {
      lifecycleMutation: async () => result,
    });
    const recovery = fakeRecovery(async () => fakeSession("unused").session);
    recovery.clearManagedRuntimeHold.mockRejectedValueOnce(
      new Error("storage unavailable"),
    );
    const controller = createStableShellAuthorityController(
      first.session,
      recovery.value,
      { runtimeKind },
    );

    await expect(
      controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify: async () => false,
      }),
    ).rejects.toBeInstanceOf(ManagedRuntimeReconciliationPendingError);

    expect(first.activatePlugin).toHaveBeenCalledOnce();
    expect(recovery.clearManagedRuntimeHold).toHaveBeenCalledOnce();
    expect(controller.snapshot()).toEqual({
      generation: 1,
      state: "reconnecting",
    });
    await expect(
      controller.commands.queryMemoryItems({ limit: 1 }),
    ).rejects.toBeInstanceOf(ShellAuthorityUnavailableError);
    controller.dispose();
  });

  test("does not clear a durable managed hold when the page controller is disposed", async () => {
    const first = fakeSession("first", {
      lifecycleMutation: async () => {
        throw new ApiClientError("response interrupted", "http", 503);
      },
    });
    const recoveryGate = deferred<TrustedShellSession>();
    const recovery = fakeRecovery(() => recoveryGate.promise);
    const controller = createStableShellAuthorityController(
      first.session,
      recovery.value,
    );
    const reconciliation = controller.reconcileManagedRuntime({
      kind: "mutation",
      operation: "activate",
      options: MUTATION_OPTIONS,
      verify: async () => false,
    });

    await vi.waitFor(() => {
      expect(first.activatePlugin).toHaveBeenCalledOnce();
    });
    controller.dispose();

    await expect(reconciliation).rejects.toBeInstanceOf(
      ShellAuthorityUnavailableError,
    );
    expect(recovery.armManagedRuntimeHold).toHaveBeenCalledWith(
      "supervisor-stable",
      "runtime-first",
      expect.objectContaining({ operation: "activate" }),
    );
    expect(recovery.clearManagedRuntimeHold).not.toHaveBeenCalled();
    expect(recovery.dispose).toHaveBeenCalledOnce();
  });

  test("allows manual development reconciliation without browser recovery", async () => {
    const result = mutationResult({
      runtimeReconciliation: "manual_development_restart",
    });
    const first = fakeSession("first", {
      runtimeGenerationId: undefined,
      lifecycleMutation: async () => result,
    });
    const controller = createStableShellAuthorityController(first.session);

    await expect(
      controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify: async () => false,
      }),
    ).resolves.toEqual({
      result,
      responseLost: false,
      resolution: "verified",
    });
    expect(controller.snapshot()).toEqual({ generation: 1, state: "active" });
  });

  test("does not accept a manual-restart response from an installed runtime", async () => {
    vi.useFakeTimers();
    try {
      const result = mutationResult({
        runtimeReconciliation: "manual_development_restart",
      });
      const first = fakeSession("first", {
        lifecycleMutation: async () => result,
      });
      const second = fakeSession("second");
      const recovery = fakeRecovery(async () => second.session);
      const verify = vi.fn(async () => true);
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );

      const reconciliation = controller.reconcileManagedRuntime({
        kind: "mutation",
        operation: "activate",
        options: MUTATION_OPTIONS,
        verify,
      });
      expect(controller.snapshot()).toEqual({
        generation: 1,
        state: "reconnecting",
      });
      await vi.advanceTimersByTimeAsync(250);

      await expect(reconciliation).resolves.toEqual({
        result: undefined,
        responseLost: true,
        resolution: "verified",
      });
      expect(first.activatePlugin).toHaveBeenCalledOnce();
      expect(verify).toHaveBeenCalledOnce();
      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
    } finally {
      vi.useRealTimers();
    }
  });
});
