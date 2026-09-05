import { render } from "solid-js/web";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../bridge/statusClient", () => ({
  fetchKernelStatus: vi.fn(async () => ({ healthy: true, checks: [] })),
}));

vi.mock("./SurfaceHost", async () => {
  const { createEffect } = await import("solid-js");
  return {
    ProductSurfaceHost: (props: {
      agenticHost?: unknown;
      workspaceCommands?: unknown;
      workspaceAuthorityState?: string;
    }) => {
    const marker = document.createElement("div");
    marker.dataset.shellSurfaceHost = "";
    createEffect(() => {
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
