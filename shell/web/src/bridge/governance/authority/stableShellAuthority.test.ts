import { describe, expect, test, vi } from "vitest";

import {
  MUTATION_OPTIONS,
  deferred,
  fakeRecovery,
  fakeSession,
  mutationResult,
} from "./stableShellAuthority.test.fixture";
import type { FullRestartRecoveryNotice } from "../../../contracts/plugins/pluginLifecycle";
import { ShellAuthorityRecoveryError } from "./browserBindingRecovery";
import {
  ManagedRuntimeCoordinationRequiredError,
  ShellAuthorityUnavailableError,
  createStableShellAuthorityController,
} from "./stableShellAuthority";
import type { TrustedShellSession } from "./trustedShellSession";

describe("stable Shell authority controller", () => {
  test("publishes non-secret preference scope across same-active-state replacement outside commands", () => {
    const first = fakeSession("first"), second = fakeSession("second");
    const controller = createStableShellAuthorityController({ ...first.session, preferenceScope: "home-one" });
    const observed = vi.fn(); controller.subscribe(observed);
    expect(controller.snapshot()).toMatchObject({ state: "active", preferenceScope: "home-one" });
    expect(controller.commands).not.toHaveProperty("preferenceScope");
    controller.installSession({ ...second.session, preferenceScope: "home-two" });
    expect(observed).toHaveBeenLastCalledWith({ generation: 2, state: "active", preferenceScope: "home-two" });
    controller.dispose();
  });
  test("keeps command and view-operation identities stable across generations", async () => {
    const first = fakeSession("first");
    const controller = createStableShellAuthorityController(first.session);
    const commands = controller.commands;
    const workspace = commands.sessionWorkspace;
    const view = commands.bindAgenticView({
      moduleId: "ai.branespace.agentic",
      viewId: "view-1",
    });

    await expect(commands.queryMemoryItems({ limit: 1 })).resolves.toBe("first");
    await expect(workspace.listAgentSessions()).resolves.toBe("first");
    await expect(view.listModelOnlyCompositionPresets()).resolves.toBe("first");

    first.invalidate();
    expect(controller.snapshot()).toEqual({
      generation: 1,
      state: "reconnecting",
    });
    await expect(commands.queryMemoryItems({ limit: 1 })).rejects.toBeInstanceOf(
      ShellAuthorityUnavailableError,
    );

    const second = fakeSession("second");
    controller.installSession(second.session);

    expect(controller.commands).toBe(commands);
    expect(controller.commands.sessionWorkspace).toBe(workspace);
    expect(
      controller.commands.bindAgenticView({
        moduleId: "ai.branespace.agentic",
        viewId: "view-1",
      }),
    ).not.toBe(view);
    await expect(commands.queryMemoryItems({ limit: 1 })).resolves.toBe("second");
    await expect(workspace.listAgentSessions()).resolves.toBe("second");
    await expect(view.listModelOnlyCompositionPresets()).resolves.toBe("second");
  });

  test("blocks every direct lifecycle facade and preserves raw dispatch for reconciliation", async () => {
    const first = fakeSession("first", {
      lifecycleMutation: async () =>
        mutationResult({ runtimeReconciliation: "not_required" }),
    });
    const controller = createStableShellAuthorityController(first.session);

    for (const attempt of [
      () => controller.commands.installPlugin(MUTATION_OPTIONS),
      () => controller.commands.enablePlugin(MUTATION_OPTIONS),
      () => controller.commands.disablePlugin(MUTATION_OPTIONS),
      () => controller.commands.activatePlugin(MUTATION_OPTIONS),
    ]) {
      await expect(attempt()).rejects.toBeInstanceOf(
        ManagedRuntimeCoordinationRequiredError,
      );
    }
    expect(first.installPlugin).not.toHaveBeenCalled();
    expect(first.enablePlugin).not.toHaveBeenCalled();
    expect(first.disablePlugin).not.toHaveBeenCalled();
    expect(first.activatePlugin).not.toHaveBeenCalled();

    await controller.reconcileManagedRuntime({
      kind: "mutation",
      operation: "install",
      options: MUTATION_OPTIONS,
      verify: async () => false,
    });
    expect(first.installPlugin).toHaveBeenCalledOnce();
  });

  test("ignores a stale generation invalidation after an atomic replacement", () => {
    const first = fakeSession("first");
    const second = fakeSession("second");
    const controller = createStableShellAuthorityController(first.session);
    const observed = vi.fn();
    controller.subscribe(observed);

    controller.installSession(second.session);
    first.emitStaleInvalidation();

    expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
    expect(second.isActive()).toBe(true);
    expect(observed).toHaveBeenLastCalledWith({ generation: 2, state: "active" });
  });

  test("fails closed on definitive suspension and cannot revive after disposal", async () => {
    const active = fakeSession("active");
    const controller = createStableShellAuthorityController(active.session);

    controller.suspend("security_failure");

    expect(controller.snapshot()).toEqual({
      generation: 1,
      state: "security_failure",
    });
    expect(active.isActive()).toBe(false);
    await expect(
      controller.commands.sessionWorkspace.listAgentSessions(),
    ).rejects.toBeInstanceOf(ShellAuthorityUnavailableError);

    controller.dispose();
    expect(controller.snapshot()).toEqual({ generation: 1, state: "disposed" });
    expect(() => controller.installSession(fakeSession("late").session)).toThrow(
      "disposed",
    );
  });

  test("silently installs one recovered generation without replacing facades", async () => {
    const first = fakeSession("first");
    const second = fakeSession("second");
    const recovery = fakeRecovery(async () => second.session);
    const controller = createStableShellAuthorityController(
      first.session,
      recovery.value,
    );
    const commands = controller.commands;

    first.invalidate();
    expect(controller.snapshot()).toEqual({
      generation: 1,
      state: "reconnecting",
    });
    await vi.waitFor(() => {
      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
    });

    expect(controller.commands).toBe(commands);
    await expect(commands.queryMemoryItems({ limit: 1 })).resolves.toBe("second");
    expect(recovery.renew).toHaveBeenCalledOnce();
  });

  test("publishes a renewed full-restart notice until exact acknowledgement succeeds", async () => {
    const first = fakeSession("first");
    const second = fakeSession("second");
    let renewalNotice!: FullRestartRecoveryNotice;
    const recovery = fakeRecovery(async () => ({
      session: second.session,
      recoveryNotice: renewalNotice,
    }));
    renewalNotice = recovery.recoveryNotice;
    recovery.acknowledgeRecoveryNotice.mockRejectedValueOnce(
      new Error("storage unavailable"),
    );
    const controller = createStableShellAuthorityController(
      first.session,
      recovery.value,
    );

    first.invalidate();
    await vi.waitFor(() => {
      expect(controller.snapshot().state).toBe("active");
      expect(controller.snapshot().recoveryNotice).toBeDefined();
    });

    const notice = controller.snapshot().recoveryNotice;
    await expect(notice?.acknowledge()).rejects.toThrow("storage unavailable");
    expect(controller.snapshot().recoveryNotice).toBe(notice);

    await notice?.acknowledge();
    expect(recovery.acknowledgeRecoveryNotice).toHaveBeenCalledTimes(2);
    expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
  });

  test("retries a transient failure with one in-flight renewal", async () => {
    vi.useFakeTimers();
    try {
      const first = fakeSession("first");
      const second = fakeSession("second");
      const recovery = fakeRecovery(
        vi
          .fn<() => Promise<TrustedShellSession>>()
          .mockRejectedValueOnce(new ShellAuthorityRecoveryError("transient"))
          .mockResolvedValueOnce(second.session),
      );
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );

      first.invalidate();
      await Promise.resolve();
      expect(recovery.renew).toHaveBeenCalledOnce();
      expect(controller.snapshot().state).toBe("reconnecting");

      await vi.advanceTimersByTimeAsync(250);
      expect(recovery.renew).toHaveBeenCalledTimes(2);
      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
    } finally {
      vi.useRealTimers();
    }
  });

  test("bounds sibling-hold polling and publishes reload guidance until recovery", async () => {
    vi.useFakeTimers();
    try {
      const first = fakeSession("first");
      const recovery = fakeRecovery(async () => {
        throw new ShellAuthorityRecoveryError("managed_runtime_held");
      });
      const controller = createStableShellAuthorityController(
        first.session,
        recovery.value,
      );

      first.invalidate();
      await vi.advanceTimersByTimeAsync(74_999);
      expect(controller.snapshot()).toEqual({ generation: 1, state: "reconnecting" });
      await vi.advanceTimersByTimeAsync(1);

      expect(recovery.renew).toHaveBeenCalledTimes(18);
      expect(controller.snapshot()).toEqual({
        generation: 1,
        state: "reconnecting",
        recoveryGuidance: {
          kind: "managed_runtime_held",
          message: expect.stringContaining("reload this page"),
        },
      });
      await expect(
        controller.commands.queryMemoryItems({ limit: 1 }),
      ).rejects.toBeInstanceOf(ShellAuthorityUnavailableError);

      controller.installSession(fakeSession("recovered").session);
      expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
    } finally {
      vi.useRealTimers();
    }
  });

  test("discards a stale recovery result after a newer session is installed", async () => {
    const first = fakeSession("first");
    const replacement = fakeSession("replacement");
    const stale = fakeSession("stale");
    const pending = deferred<TrustedShellSession>();
    const recovery = fakeRecovery(() => pending.promise);
    const controller = createStableShellAuthorityController(
      first.session,
      recovery.value,
    );

    first.invalidate();
    controller.installSession(replacement.session);
    pending.resolve(stale.session);
    await pending.promise;
    await Promise.resolve();

    expect(controller.snapshot()).toEqual({ generation: 2, state: "active" });
    expect(replacement.isActive()).toBe(true);
    expect(stale.isActive()).toBe(false);
  });

  test("turns definitive binding loss into an unpaired suspension", async () => {
    const first = fakeSession("first");
    const recovery = fakeRecovery(async () => {
      throw new ShellAuthorityRecoveryError("unpaired");
    });
    const controller = createStableShellAuthorityController(
      first.session,
      recovery.value,
    );

    first.invalidate();
    await vi.waitFor(() => {
      expect(controller.snapshot().state).toBe("unpaired");
    });
  });

  test("invalidates a recovered session rejected by the stable facade", async () => {
    const first = fakeSession("first");
    const incompatible = fakeSession("incompatible", {
      includeWorkspaceOperations: false,
    });
    const recovery = fakeRecovery(async () => incompatible.session);
    const controller = createStableShellAuthorityController(
      first.session,
      recovery.value,
    );

    first.invalidate();
    await vi.waitFor(() => {
      expect(controller.snapshot().state).toBe("security_failure");
    });

    expect(incompatible.isActive()).toBe(false);
    expect(recovery.renew).toHaveBeenCalledOnce();
  });
});
