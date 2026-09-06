import { render } from "solid-js/web";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ShellAuthorityRecoveryError,
  type ShellAuthorityRecovery,
} from "../bridge/browserBindingRecovery";

vi.mock("../bridge/statusClient", () => ({
  fetchKernelStatus: vi.fn(async () => ({ healthy: true, checks: [] })),
}));

vi.mock("./SurfaceHost", async () => {
  const { createEffect } = await import("solid-js");
  return {
    ProductSurfaceHost: (props: {
      agenticHost?: unknown;
      recoveryRegion?: unknown;
      workspaceCommands?: unknown;
      workspaceAuthorityState?: string;
    }) => {
    const marker = document.createElement("div");
    marker.className = "product-shell";
    marker.dataset.shellSurfaceHost = "";
    createEffect(() => {
      const recoveryRegion = props.recoveryRegion;
      const renderedRecoveryRegion =
        typeof recoveryRegion === "function" ? recoveryRegion() : recoveryRegion;
      if (
        renderedRecoveryRegion instanceof Node &&
        renderedRecoveryRegion.parentElement !== marker
      ) {
        marker.prepend(renderedRecoveryRegion);
      }
      marker.dataset.activeAuthority =
        props.agenticHost === undefined ? "unavailable" : "available";
      marker.dataset.workspaceAuthority =
        props.workspaceCommands === undefined ? "unavailable" : "available";
      marker.dataset.workspaceAuthorityState =
        props.workspaceAuthorityState ?? "suspended";
      (marker as HTMLElement & { workspaceCommands?: unknown }).workspaceCommands =
        props.workspaceCommands;
    });
    return marker;
    },
  };
});

vi.mock("./CapabilityInvocationDogfood", () => ({
  CapabilityInvocationDogfood: () => document.createElement("div"),
}));
vi.mock("./PermissionDecisionPanel", () => ({
  PermissionDecisionPanel: () => document.createElement("div"),
}));
vi.mock("./PermissionGrantAuditPanel", () => ({
  PermissionGrantAuditPanel: () => document.createElement("div"),
}));
vi.mock("./PermissionPromptabilityPanel", () => ({
  PermissionPromptabilityPanel: () => document.createElement("div"),
}));
vi.mock("./OverlayHost", () => ({
  OverlayHost: () => document.createElement("div"),
}));

import { ShellRoot, shellApplicationForPath } from "./ShellRoot";

const activeDisposers: Array<() => void> = [];

describe("ShellRoot application routing", () => {
  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) {
      dispose();
    }
    window.history.replaceState({}, "", "/");
    document.body.replaceChildren();
  });

  it.each(["/", "/workspaces", "/anything-else"])(
    "keeps %s in the product Shell",
    (pathname) => {
      expect(shellApplicationForPath(pathname)).toBe("product");
    },
  );

  it.each(["/developer", "/developer/", "/developer/plugins"])(
    "routes %s to the developer console",
    (pathname) => {
      expect(shellApplicationForPath(pathname)).toBe("developer");
    },
  );

  it("does not treat lookalike paths as the developer console", () => {
    expect(shellApplicationForPath("/developer-tools")).toBe("product");
  });

  it("renders the product without the informational branding panel", () => {
    const host = renderShell("/");

    expect(host.querySelector(".shell-header")).toBeNull();
    expect(host.textContent).not.toContain("branespace.ai");
    expect(host.textContent).not.toContain("Your personal AI operating space");
    expect(host.querySelector("[data-shell-surface-host]")).not.toBeNull();
  });

  it("renders a command-free recovery panel for a persisted runtime hold", () => {
    const message =
      "Branespace is still finishing a plugin update. Wait a moment, then reload this page. If this message returns, quit and reopen Branespace completely.";
    const host = renderShell("/", {
      state: "runtime_restart_required",
      message,
    });

    const panel = host.querySelector("[data-runtime-restart-required]");
    expect(panel?.getAttribute("role")).toBe("alert");
    expect(panel?.textContent).toContain("Finish the plugin update");
    expect(panel?.textContent).toContain(message);
    expect(panel?.textContent).not.toContain("Core");
    expect(host.querySelector("[data-shell-surface-host]")).toBeNull();
    expect(host.querySelector("button")).toBeNull();
  });

  it("locks active operations without replacing workspace operation identity", () => {
    const session = fakeTrustedSession();
    const host = renderShell("/", { state: "redeemed", session });
    const surface = host.querySelector<HTMLElement>("[data-shell-surface-host]");
    const firstWorkspaceCommands = (
      surface as HTMLElement & { workspaceCommands?: unknown }
    ).workspaceCommands;

    expect(surface?.dataset.activeAuthority).toBe("available");
    expect(surface?.dataset.workspaceAuthorityState).toBe("active");
    session.invalidate();

    expect(surface?.dataset.activeAuthority).toBe("unavailable");
    expect(surface?.dataset.workspaceAuthority).toBe("available");
    expect(surface?.dataset.workspaceAuthorityState).toBe("locked");
    expect(
      (surface as HTMLElement & { workspaceCommands?: unknown }).workspaceCommands,
    ).toBe(firstWorkspaceCommands);
  });

  it("reports and explicitly dismisses full-restart recovery without claiming success", async () => {
    const session = fakeTrustedSession();
    const acknowledge = vi.fn(async () => {});
    const message =
      "Branespace restarted and restored the workspace. The earlier plugin command outcome was not verified. Review the current plugin state before making another change.";
    const host = renderShell("/", {
      state: "redeemed",
      session,
      recoveryNotice: {
        resolution: "full_restart_recovered",
        message,
        acknowledge,
      },
    });

    const notice = host.querySelector("[data-full-restart-recovery-notice]");
    expect(notice?.getAttribute("role")).toBe("status");
    expect(notice?.querySelector("span")?.textContent).toBe(message);
    expect(notice?.closest(".product-shell")).toBe(
      host.querySelector(".product-shell"),
    );
    expect(notice?.textContent).not.toMatch(/succeeded|verified runtime/i);
    expect(host.querySelector("[data-shell-surface-host]")).not.toBeNull();
    Array.from(host.querySelectorAll("button"))
      .find((button) => button.textContent === "Dismiss recovery notice")
      ?.click();
    await vi.waitFor(() => expect(acknowledge).toHaveBeenCalledOnce());
    await vi.waitFor(() =>
      expect(host.querySelector("[data-full-restart-recovery-notice]")).toBeNull(),
    );
  });

  it("surfaces an in-page recovery notice before explicitly acknowledging it", async () => {
    const first = fakeTrustedSession();
    const second = fakeTrustedSession();
    const acknowledge = vi.fn(async () => {});
    const message =
      "Branespace restarted and restored the workspace. The earlier plugin command outcome was not verified. Review the current plugin state before making another change.";
    const recovery = {
      renew: vi.fn(async () => ({
        session: second,
        recoveryNotice: {
          resolution: "full_restart_recovered" as const,
          message,
          acknowledge,
        },
      })),
      armManagedRuntimeHold: vi.fn(),
      clearManagedRuntimeHold: vi.fn(),
      retireManagedRuntimeHoldAfterSupervisorRestart: vi.fn(),
      dispose: vi.fn(),
    } satisfies ShellAuthorityRecovery;
    const host = renderShell("/", {
      state: "redeemed",
      session: first,
      recovery,
    });

    first.invalidate();

    await vi.waitFor(() => {
      expect(
        host.querySelector("[data-full-restart-recovery-notice]")?.textContent,
      ).toContain("earlier plugin command outcome was not verified");
      expect(
        host.querySelector<HTMLElement>("[data-shell-surface-host]")?.dataset
          .activeAuthority,
      ).toBe("available");
    });
    expect(acknowledge).not.toHaveBeenCalled();
    Array.from(host.querySelectorAll("button"))
      .find((button) => button.textContent === "Dismiss recovery notice")
      ?.click();
    await vi.waitFor(() => expect(acknowledge).toHaveBeenCalledOnce());
    await vi.waitFor(() =>
      expect(host.querySelector("[data-full-restart-recovery-notice]")).toBeNull(),
    );
  });

  it("renders persistent reload guidance after bounded sibling-hold polling", async () => {
    vi.useFakeTimers();
    try {
      const first = fakeTrustedSession();
      const recovery = {
        renew: vi.fn(async () => {
          throw new ShellAuthorityRecoveryError("managed_runtime_held");
        }),
        armManagedRuntimeHold: vi.fn(),
        clearManagedRuntimeHold: vi.fn(),
        retireManagedRuntimeHoldAfterSupervisorRestart: vi.fn(),
        dispose: vi.fn(),
      } satisfies ShellAuthorityRecovery;
      const host = renderShell("/", {
        state: "redeemed",
        session: first,
        recovery,
      });

      first.invalidate();
      await vi.advanceTimersByTimeAsync(10_000);

      const guidance = host.querySelector(
        "[data-managed-runtime-held-guidance]",
      );
      expect(guidance?.getAttribute("role")).toBe("alert");
      expect(guidance?.closest(".product-shell")).toBe(
        host.querySelector(".product-shell"),
      );
      expect(guidance?.textContent).toContain("reload this page");
      expect(guidance?.textContent).not.toContain("Core");
      const reload = guidance?.querySelector<HTMLAnchorElement>("a");
      expect(reload?.textContent).toBe("Reload page");
      expect(reload?.href).toBe(window.location.href);
      expect(
        host.querySelector<HTMLElement>("[data-shell-surface-host]")?.dataset
          .workspaceAuthorityState,
      ).toBe("locked");
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps the developer recovery notice visible when dismissal fails", async () => {
    const acknowledge = vi.fn(async () => {
      throw new Error("storage unavailable");
    });
    const message =
      "Branespace restarted and restored the workspace. The earlier plugin command outcome was not verified. Review the current plugin state before making another change.";
    const host = renderShell("/developer", {
      state: "redeemed",
      session: fakeTrustedSession(),
      recoveryNotice: {
        resolution: "full_restart_recovered",
        message,
        acknowledge,
      },
    });

    const notice = host.querySelector("[data-full-restart-recovery-notice]");
    expect(notice?.getAttribute("role")).toBe("status");
    expect(notice?.querySelector("span")?.textContent).toBe(message);
    expect(host.querySelector(".status-panel")).not.toBeNull();
    expect(host.querySelector("[data-shell-surface-host]")).toBeNull();
    Array.from(host.querySelectorAll("button"))
      .find((button) => button.textContent === "Dismiss recovery notice")
      ?.click();
    await vi.waitFor(() => expect(acknowledge).toHaveBeenCalledOnce());
    expect(host.querySelector("[data-full-restart-recovery-notice]")).not.toBeNull();
    expect(host.textContent).toContain(
      "The recovery notice could not be dismissed yet",
    );
  });

  it("renders the relocated branespace identity above developer diagnostics", () => {
    const host = renderShell("/developer/");

    expect(
      host.querySelector<HTMLImageElement>(".shell-brand__logo")?.getAttribute("src"),
    ).toBe("/brane-manifold-logo.png");
    expect(host.querySelector(".shell-header")?.textContent).toContain(
      "branespace.ai",
    );
    expect(host.querySelector(".shell-header")?.textContent).toContain(
      "Your personal AI operating space for agentic, multimodal human-machine collaboration.",
    );
    expect(host.querySelector(".status-panel")).not.toBeNull();
    expect(host.querySelector("[data-shell-surface-host]")).toBeNull();
  });
});

function renderShell(
  pathname: string,
  bootstrap: Parameters<typeof ShellRoot>[0]["bootstrap"] = { state: "absent" },
): HTMLElement {
  window.history.replaceState({}, "", pathname);
  const host = document.createElement("div");
  document.body.append(host);
  activeDisposers.push(
    render(() => ShellRoot({ bootstrap }), host),
  );
  return host;
}

function fakeTrustedSession() {
  let active = true;
  const listeners = new Set<() => void>();
  return {
    commands: Object.freeze({}) as never,
    runtimeGenerationId: undefined,
    supervisorLifetimeId: undefined,
    isActive: () => active,
    invalidate() {
      if (!active) return;
      active = false;
      for (const listener of [...listeners]) listener();
      listeners.clear();
    },
    subscribeInvalidation(listener: () => void) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
