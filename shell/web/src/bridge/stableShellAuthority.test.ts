import { describe, expect, test, vi } from "vitest";

import type { AgenticViewOperations } from "../contracts/agentic";
import type {
  TrustedCommandOperations,
  TrustedShellSession,
} from "./trustedShellSession";
import {
  ShellAuthorityUnavailableError,
  createStableShellAuthorityController,
} from "./stableShellAuthority";
import {
  ShellAuthorityRecoveryError,
  type ShellAuthorityRecovery,
} from "./browserBindingRecovery";

describe("stable Shell authority controller", () => {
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

function fakeRecovery(renewOperation: () => Promise<TrustedShellSession>) {
  const renew = vi.fn(renewOperation);
  const dispose = vi.fn();
  const value: ShellAuthorityRecovery = { renew, dispose };
  return { value, renew, dispose };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function fakeSession(
  label: string,
  options: { includeWorkspaceOperations?: boolean } = {},
) {
  let active = true;
  const listeners = new Set<() => void>();
  const subscribed = new Set<() => void>();
  const commands = {
    queryMemoryItems: async () => label,
    ...(options.includeWorkspaceOperations === false
      ? {}
      : {
          sessionWorkspace: Object.freeze({
            listAgentSessions: async () => label,
          }),
        }),
    bindAgenticView: () =>
      Object.freeze({
        listModelOnlyCompositionPresets: async () => label,
      }) as unknown as AgenticViewOperations,
  } as unknown as TrustedCommandOperations;
  const session: TrustedShellSession = {
    commands,
    isActive: () => active,
    invalidate() {
      if (!active) return;
      active = false;
      for (const listener of [...listeners]) listener();
      listeners.clear();
    },
    subscribeInvalidation(listener) {
      listeners.add(listener);
      subscribed.add(listener);
      return () => listeners.delete(listener);
    },
  };
  return {
    session,
    invalidate: () => session.invalidate(),
    emitStaleInvalidation: () => {
      for (const listener of subscribed) listener();
    },
    isActive: () => active,
  };
}
