import { describe, expect, test, vi } from "vitest";
import { createPendingBrowserBinding } from "../browserBindings/browserBindingStore";
import { bootstrapShellSession } from "./trustedShellBootstrap";
import {
  MANAGED_HOLD_ID,
  RUNTIME_GENERATION_A,
  RUNTIME_GENERATION_B,
  SHELL_ORIGIN,
  SUPERVISOR_LIFETIME_A,
  SUPERVISOR_LIFETIME_B,
  activeBrowserBinding,
  jsonResponse,
  managedRuntimeSubject,
  memoryBrowserBindingStore,
  renewalOnlyFetch,
  setupTrustedShellBootstrapFixtures,
} from "./trustedShellBootstrapFixtures";

describe("trusted Web Shell bootstrap", () => {
  setupTrustedShellBootstrapFixtures();

  test.each([true, false])("restores native progress on reload while Core is offline (202 retained: %s)", async (retained) => {
    const fixtures = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    fixtures.set(active);
    const monitorToken = "Q".repeat(43);
    const requestId = "10000000-0000-4000-8000-000000000007";
    const holdId = await fixtures.store.armManagedRuntimeHold(active, SUPERVISOR_LIFETIME_A, RUNTIME_GENERATION_A, managedRuntimeSubject(), monitorToken);
    if (retained) await fixtures.store.retainPreparationReceipt(active, holdId, SUPERVISOR_LIFETIME_A, RUNTIME_GENERATION_A, { monitorToken, requestId });
    const fetchImpl = vi.fn<typeof fetch>(async (input) => {
      if (String(input).endsWith("/status")) return jsonResponse({ request_id: requestId, phase: "stopped", completed: 2, total: 9,
        stop_requested: true, attempt_id: null, resume_id: requestId }, 200);
      return new Response("Core is unavailable.", { status: 502, headers: { "Cache-Control": "no-store", "Content-Type": "text/plain; charset=utf-8" } });
    });
    const result = await bootstrapShellSession({ state: "absent" }, { fetchImpl, shellOrigin: SHELL_ORIGIN, browserBindingStore: fixtures.store });
    expect(result.state).toBe("temporarily_unavailable");
    if (result.state !== "temporarily_unavailable") throw new Error("Expected an offline migration");
    expect(result.preparation?.pluginId).toBe(managedRuntimeSubject().pluginId);
    expect(await result.preparation!.monitor.read()).toMatchObject({ phase: "stopped", completed: 2, total: 9, resumeId: requestId });
    expect(fetchImpl.mock.calls.every(([url]) => !String(url).endsWith("/resume") && !String(url).endsWith("/activate"))).toBe(true);
    expect(fixtures.managedRuntimeHold()?.holdId).toBe(holdId);
  });

  test.each(["stopped", "different source", "unknown receipt", "offline resume", "approval changed", "approved source removed",
    "mounted after change", "later mounted original", "completed without activation"])
  ("verifies an interrupted activation on a fresh Core (%s)", async (scenario) => {
    const bound = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    bound.set(active);
    const subject = managedRuntimeSubject();
    const monitorToken = "Q".repeat(43);
    const requestId = "10000000-0000-4000-8000-000000000007";
    const holdId = await bound.store.armManagedRuntimeHold(active, SUPERVISOR_LIFETIME_A, RUNTIME_GENERATION_A, subject, monitorToken);
    await bound.store.retainPreparationReceipt(active, holdId, SUPERVISOR_LIFETIME_A, RUNTIME_GENERATION_A, { monitorToken, requestId });
    const changed = ["approval changed", "approved source removed", "mounted after change", "later mounted original"].includes(scenario);
    const core = renewalOnlyFetch(active.bindingId, RUNTIME_GENERATION_B, SUPERVISOR_LIFETIME_A,
      ["different source", "approved source removed"].includes(scenario) ? "ai.branespace.other" : subject.pluginId, active.installationId,
      { runtimeState: ["mounted after change", "later mounted original"].includes(scenario) ? "loaded" : "skipped_not_activated" });
    const fetchImpl = vi.fn<typeof fetch>(async (path, init) => {
      if (String(path).endsWith("/status")) {
        if (scenario === "unknown receipt") return Response.json({}, { status: 404 });
        return jsonResponse({ request_id: requestId, ...(changed ? { phase: "failed", reason: "approval_changed" } : { phase: scenario === "completed without activation" ? "completed" : "stopped" }), completed: 2, total: 5, stop_requested: true,
          attempt_id: null, resume_id: scenario === "offline resume" ? requestId : null }, 200);
      }
      const result = await core(path, init);
      if (changed && scenario !== "later mounted original" && String(path).endsWith("/api/v1/plugins")) {
        const body = await result.json();
        body.entries[0].source_manifest_digest = "sha256:" + "b".repeat(64);
        return jsonResponse(body, 200);
      }
      return result;
    });
    const result = await bootstrapShellSession({ state: "absent" }, { fetchImpl, shellOrigin: SHELL_ORIGIN, browserBindingStore: bound.store });
    if (["stopped", "approval changed", "approved source removed"].includes(scenario)) {
      expect(result).toMatchObject({ state: "redeemed", interruptedPluginId: subject.pluginId });
      expect(bound.managedRuntimeHold()).toBeUndefined();
      if (result.state === "redeemed") result.session.invalidate();
    } else {
      expect(result.state).toBe("runtime_restart_required");
      expect(bound.managedRuntimeHold()?.holdId).toBe(holdId);
    }
    expect(fetchImpl.mock.calls.map(([url]) => String(url))).not.toContain("/api/v1/plugins/record-preparation/resume");
  });

  test("keeps a reload fail closed when its durable hold names the renewed runtime generation", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );
    const fetchImpl = renewalOnlyFetch(
      active.bindingId,
      RUNTIME_GENERATION_A,
      SUPERVISOR_LIFETIME_A,
    );

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );

    expect(result).toEqual({
      state: "runtime_restart_required",
      message:
        "Branespace is still finishing a plugin update. Wait a moment, then reload this page. If this message returns, quit and reopen Branespace completely.",
    });
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(browserBinding.managedRuntimeHold()?.runtimeGenerationId).toBe(
      RUNTIME_GENERATION_A,
    );
  });

  test("conditionally clears a durable hold only after a new generation verifies the exact plugin", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );
    const fetchImpl = renewalOnlyFetch(
      active.bindingId,
      RUNTIME_GENERATION_B,
      SUPERVISOR_LIFETIME_A,
    );

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );

    expect(result.state).toBe("redeemed");
    expect(browserBinding.managedRuntimeHold()).toBeUndefined();
    if (result.state === "redeemed") {
      expect(result.recoveryNotice).toBeUndefined();
      result.session.invalidate();
    }
  });

  test.each([
    { label: "null artifact identity", artifactRevision: null },
    {
      label: "non-null view artifact identity",
      artifactRevision: `sha256:${"b".repeat(64)}`,
    },
  ])(
    "clears a reloaded activation hold for exact no-entrypoint readback with $label",
    async ({ artifactRevision }) => {
      const browserBinding = memoryBrowserBindingStore();
      const active = await activeBrowserBinding();
      browserBinding.set(active);
      await browserBinding.store.armManagedRuntimeHold(
        active,
        SUPERVISOR_LIFETIME_A,
        RUNTIME_GENERATION_A,
        managedRuntimeSubject(),
      );
      const fetchImpl = renewalOnlyFetch(
        active.bindingId,
        RUNTIME_GENERATION_B,
        SUPERVISOR_LIFETIME_A,
        "ai.branespace.example",
        active.installationId,
        {
          runtimeState: "skipped_no_runtime_entrypoint",
          artifactRevision,
        },
      );

      const result = await bootstrapShellSession(
        { state: "absent" },
        {
          fetchImpl,
          shellOrigin: SHELL_ORIGIN,
          browserBindingStore: browserBinding.store,
        },
      );

      expect(result.state).toBe("redeemed");
      expect(fetchImpl).toHaveBeenCalledTimes(5);
      expect(browserBinding.managedRuntimeHold()).toBeUndefined();
      if (result.state === "redeemed") {
        expect(result.recoveryNotice).toBeUndefined();
        result.session.invalidate();
      }
    },
  );

  test.each([null, undefined])("keeps the durable hold when Core correspondence is %s", async (correspondence) => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active, SUPERVISOR_LIFETIME_A, RUNTIME_GENERATION_A, managedRuntimeSubject(),
    );
    const fetchInventory = renewalOnlyFetch(
      active.bindingId, RUNTIME_GENERATION_B, SUPERVISOR_LIFETIME_A,
    );
    const fetchImpl: typeof fetch = async (input, init) => {
      const response = await fetchInventory(input, init);
      if (new URL(String(input), SHELL_ORIGIN).pathname !== "/api/v1/plugins") return response;
      const document = await response.json() as { entries: Record<string, unknown>[] };
      if (correspondence === undefined) delete document.entries[0]!.runtime_reconciliation_required;
      else document.entries[0]!.runtime_reconciliation_required = correspondence;
      return jsonResponse(document, response.status);
    };

    const result = await bootstrapShellSession({ state: "absent" }, {
      fetchImpl, shellOrigin: SHELL_ORIGIN, browserBindingStore: browserBinding.store,
    });

    expect(result.state).toBe("runtime_restart_required");
    expect(browserBinding.managedRuntimeHold()?.holdId).toBe(MANAGED_HOLD_ID);
    expect(fetchInventory).toHaveBeenCalledTimes(5);
  });

  test("keeps a new generation locked when readback names the wrong plugin", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );
    const fetchImpl = renewalOnlyFetch(
      active.bindingId,
      RUNTIME_GENERATION_B,
      SUPERVISOR_LIFETIME_A,
      "ai.branespace.different",
    );

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );

    expect(result.state).toBe("runtime_restart_required");
    expect(browserBinding.managedRuntimeHold()?.holdId).toBe(MANAGED_HOLD_ID);
    expect(fetchImpl).toHaveBeenCalledTimes(5);
  });

  test("retires the exact hold after a full Branespace restart without claiming command verification", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );
    const fetchImpl = renewalOnlyFetch(
      active.bindingId,
      RUNTIME_GENERATION_B,
      SUPERVISOR_LIFETIME_B,
    );

    const result = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl,
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );

    expect(result.state).toBe("redeemed");
    expect(browserBinding.managedRuntimeHold()).toBeUndefined();
    expect(browserBinding.recoveryNotice()).toMatchObject({
      holdId: MANAGED_HOLD_ID,
      heldSupervisorLifetimeId: SUPERVISOR_LIFETIME_A,
      heldRuntimeGenerationId: RUNTIME_GENERATION_A,
      recoverySupervisorLifetimeId: SUPERVISOR_LIFETIME_B,
    });
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    if (result.state === "redeemed") {
      expect(result.recoveryNotice).toEqual({
        resolution: "full_restart_recovered",
        message:
          "Branespace restarted and restored the workspace. The earlier plugin command outcome was not verified. Review the current plugin state before making another change.",
        acknowledge: expect.any(Function),
      });
      result.session.invalidate();
    }

    const reloaded = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl: renewalOnlyFetch(
          active.bindingId,
          RUNTIME_GENERATION_B,
          SUPERVISOR_LIFETIME_B,
        ),
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );
    expect(reloaded.state).toBe("redeemed");
    expect(browserBinding.recoveryNotice()).toBeDefined();
    if (reloaded.state === "redeemed") {
      expect(reloaded.recoveryNotice?.message).toContain(
        "earlier plugin command outcome was not verified",
      );
      await reloaded.recoveryNotice?.acknowledge();
      reloaded.session.invalidate();
    }
    expect(browserBinding.recoveryNotice()).toBeUndefined();
  });

  test("keeps revoked installation custody held until a different supervisor lifetime retires it", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const original = await activeBrowserBinding();
    browserBinding.set(original);
    await browserBinding.store.armManagedRuntimeHold(
      original,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );
    await browserBinding.store.clearIfMatches(original.bindingId);
    const replacementPending = await createPendingBrowserBinding(SHELL_ORIGIN);
    const replacement = Object.freeze({
      ...replacementPending,
      state: "active" as const,
      installationId: "f0000000-0000-4000-8000-00000000000f",
      activatedAt: "2026-08-02T10:00:01.000Z",
    });
    browserBinding.set(replacement);

    const sameSupervisor = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl: renewalOnlyFetch(
          replacement.bindingId,
          RUNTIME_GENERATION_B,
          SUPERVISOR_LIFETIME_A,
          "ai.branespace.example",
          replacement.installationId,
        ),
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );
    expect(sameSupervisor.state).toBe("runtime_restart_required");
    expect(browserBinding.managedRuntimeHold()?.holdId).toBe(MANAGED_HOLD_ID);

    const restarted = await bootstrapShellSession(
      { state: "absent" },
      {
        fetchImpl: renewalOnlyFetch(
          replacement.bindingId,
          RUNTIME_GENERATION_B,
          SUPERVISOR_LIFETIME_B,
          "ai.branespace.example",
          replacement.installationId,
        ),
        shellOrigin: SHELL_ORIGIN,
        browserBindingStore: browserBinding.store,
      },
    );
    expect(restarted.state).toBe("redeemed");
    expect(browserBinding.managedRuntimeHold()).toBeUndefined();
    expect(browserBinding.recoveryNotice()).toMatchObject({
      bindingId: original.bindingId,
      installationId: original.installationId,
      recoverySupervisorLifetimeId: SUPERVISOR_LIFETIME_B,
    });
    if (restarted.state === "redeemed") {
      expect(restarted.recoveryNotice?.resolution).toBe(
        "full_restart_recovered",
      );
      await restarted.recoveryNotice?.acknowledge();
      restarted.session.invalidate();
    }
    expect(browserBinding.recoveryNotice()).toBeUndefined();
  });

  test("does not overwrite an existing durable hold for a sibling page", async () => {
    const browserBinding = memoryBrowserBindingStore();
    const active = await activeBrowserBinding();
    browserBinding.set(active);
    await browserBinding.store.armManagedRuntimeHold(
      active,
      SUPERVISOR_LIFETIME_A,
      RUNTIME_GENERATION_A,
      managedRuntimeSubject(),
    );

    await expect(
      browserBinding.store.armManagedRuntimeHold(
        active,
        SUPERVISOR_LIFETIME_A,
        RUNTIME_GENERATION_B,
        managedRuntimeSubject(),
      ),
    ).rejects.toThrow("already armed");
    expect(browserBinding.managedRuntimeHold()?.runtimeGenerationId).toBe(
      RUNTIME_GENERATION_A,
    );
  });
});
