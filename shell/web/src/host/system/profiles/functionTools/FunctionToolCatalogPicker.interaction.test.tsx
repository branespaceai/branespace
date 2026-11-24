import { profileStep } from "../configuration/profileTestControls";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { createRemoteCatalogLoading } from "../../../../bridge/connections/remoteCatalogLoading";
import { RemoteToolMutationError, type RemoteCatalogOperation, type RemoteToolOperations } from "../../../../contracts/connections/remoteTools";
import type { ConnectionOperations } from "../../../../contracts/connections/connections";
import { FunctionToolCatalogPicker, type SelectedFunctionCatalog } from "./FunctionToolCatalogPicker";
import { button, change, chooseComposition, disposers, fixture, input } from "./functionToolProfileEditor.test.fixture";

afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.restoreAllMocks(); });

function picker(count = 5, fresh = false, savedConnections: { sourceId: string; connectionId: string | null }[] = [],
  initialConnection?: { sourceId: string; connectionId: string }) {
  const sources = Array.from({ length: count }, (_, index) => ({ sourceId: `source-${index}`, connectionId: `account-${index}`,
    publicName: `Connection ${index + 1}`, connectionTypeId: "mcp", authenticationClass: "oauth_bearer", state: "active", revision: 1 }));
  const accounts = sources.map(source => ({ connectionId: source.connectionId, displayName: source.publicName, connectionTypeId: "mcp", status: "active" }));
  const catalogs = new Map<string, RemoteCatalogOperation | null>(sources.map(source => [source.sourceId, fresh ? catalog(source) : null]));
  const remote = {
    listRemoteSources: vi.fn().mockResolvedValue({ sources, nextAfterSourceId: null }),
    inspectLatestRemoteCatalog: vi.fn(async (target: { sourceId: string; connectionId: string }) => ({ ...target, operation: catalogs.get(target.sourceId) ?? null })),
    reviewRemoteCatalogAccess: vi.fn(async (target: object) => ({ ...target, requirementId: "review", grantStatus: "active", grantRevision: 1,
      selectionRevision: 1, authorityScopeDigest: "scope", expiresInSeconds: 60 })),
    discoverRemoteCatalog: vi.fn(async (target: { sourceId: string; connectionId: string }) => {
      const result = catalog(target); catalogs.set(target.sourceId, result); return result;
    }),
    authorizeRemoteCatalog: vi.fn(), saveRemoteClientSelection: vi.fn(),
  };
  const connections = { listConnections: vi.fn().mockResolvedValue({ connections: accounts }),
    inspectOAuthAuthorization: vi.fn(async ({ connectionId }: { connectionId: string }) => ({ connectionId,
      lifecycleState: "ready", disconnectPending: false, refreshAvailable: true, expiresAtEpochMs: Date.now() + 300_000 })),
    prepareOAuthSetup: vi.fn(), decideOAuthSetup: vi.fn(),
  };
  const [selected, setSelected] = createSignal<readonly SelectedFunctionCatalog[]>([]);
  const host = document.createElement("div"); document.body.append(host);
  const busy = vi.fn(), ready = vi.fn();
  const services = { profiles: undefined, connections: connections as unknown as ConnectionOperations,
    remoteTools: { ...remote, ...createRemoteCatalogLoading(remote as unknown as RemoteToolOperations) } as unknown as RemoteToolOperations };
  disposers.push(render(() => <FunctionToolCatalogPicker
    services={services}
    savedConnections={savedConnections} initialConnection={initialConnection} selected={selected()} onChange={setSelected} disabled={false} onBusyChange={busy} onReady={ready} />, host));
  const rows = () => [...host.querySelectorAll<HTMLTableRowElement>("tbody tr")];
  const chooseAll = () => rows().forEach(row => row.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click());
  return { host, remote, connections, selected, catalogs, rows, chooseAll, busy, ready };
}
function catalog(target: { sourceId: string; connectionId: string }): RemoteCatalogOperation {
  return { ...target, operationId: `${target.sourceId}-catalog`, status: "observed", dispatchStatus: "started",
    diagnosticCode: null, expiresAtEpochMs: Date.now() + 300_000, catalogAvailable: true, acceptedCount: 4, duplicate: false };
}
async function waitReady(host: HTMLElement) {
  await vi.waitFor(() => expect(button(host, "Refresh connections").disabled).toBe(false));
}

describe("profile connection table", () => {
  test.each([true, false])("opens the requested account alongside existing selections with a current catalog: %s", async fresh => {
    const original = { sourceId: "source-0", connectionId: "account-0" };
    const target = { sourceId: "source-2", connectionId: "account-2" };
    const context = picker(4, fresh, [original], target);
    await waitReady(context.host);
    expect(context.rows().map(row => row.querySelector<HTMLInputElement>("input")!.checked)).toEqual([true, false, true, false]);
    expect(context.selected().map(item => item.connectionId)).toEqual(fresh ? ["account-0", "account-2"] : []);
    expect(context.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(context.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(context.connections.prepareOAuthSetup).not.toHaveBeenCalled();
  });

  test("a catalog from another account cannot enter the requested profile draft", async () => {
    const target = { sourceId: "source-0", connectionId: "account-0" };
    const context = picker(1, true, [], target);
    context.catalogs.set(target.sourceId, catalog({ ...target, connectionId: "other-account" }));
    await waitReady(context.host);
    expect(context.rows()[0]!.textContent).toContain("Unavailable");
    expect(context.selected()).toEqual([]);
    expect(context.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(context.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("five already prepared connections load in one action without sign-in, discovery or permissions", async () => {
    const context = picker(5, true);
    await waitReady(context.host);
    expect(context.rows()).toHaveLength(5);
    expect(context.rows().every(row => row.textContent?.includes("Signed in"))).toBe(true);
    expect(context.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    context.chooseAll();
    button(context.host, "Load tools").click();
    await vi.waitFor(() => expect(context.selected()).toHaveLength(5));
    expect(context.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(context.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(context.connections.prepareOAuthSetup).not.toHaveBeenCalled();
    expect(context.host.textContent).toContain("0 tools in this profile");
    expect(document.querySelector(".remote-tool-setup")).toBeNull();
  });

  test("loads five stale or restart-lost lists once, using existing exact grants", async () => {
    const context = picker();
    await waitReady(context.host);
    context.chooseAll();
    button(context.host, "Load tools").click();
    await vi.waitFor(() => expect(context.selected()).toHaveLength(5));
    expect(context.remote.discoverRemoteCatalog).toHaveBeenCalledTimes(5);
    expect(context.rows().every(row => row.textContent?.includes("4 available"))).toBe(true);
    expect(context.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(context.connections.prepareOAuthSetup).not.toHaveBeenCalled();
    await waitReady(context.host);
    button(context.host, "Load tools").click();
    await waitReady(context.host);
    expect(context.remote.discoverRemoteCatalog).toHaveBeenCalledTimes(5);
  });

  test.each(["permission", "unknown", "offline"])("a connection with %s trouble does not block the other four", async failure => {
    const context = picker();
    const review = context.remote.reviewRemoteCatalogAccess.getMockImplementation()!;
    if (failure === "permission") context.remote.reviewRemoteCatalogAccess.mockImplementation(async target =>
      (target as { sourceId: string }).sourceId === "source-2" ? { ...await review(target), grantStatus: "missing" } : review(target));
    else {
      const discover = context.remote.discoverRemoteCatalog.getMockImplementation()!;
      context.remote.discoverRemoteCatalog.mockImplementation(async target => {
        if (target.sourceId === "source-2") throw new RemoteToolMutationError(failure === "unknown" ? "outcome_unknown" : "refused");
        return discover(target);
      });
    }
    await waitReady(context.host);
    context.chooseAll(); button(context.host, "Load tools").click();
    await vi.waitFor(() => expect(context.selected()).toHaveLength(4));
    await waitReady(context.host);
    expect(context.rows()[2]!.textContent).toContain(failure === "permission" ? "Permission needed" : failure === "unknown" ? "Result unknown" : "Unavailable");
    expect(context.selected().some(row => row.sourceId === "source-2")).toBe(false);
    expect(context.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(context.connections.decideOAuthSetup).not.toHaveBeenCalled();
    if (failure === "unknown") {
      button(context.host, "Load tools").click(); await waitReady(context.host);
      expect(context.remote.discoverRemoteCatalog).toHaveBeenCalledTimes(5);
      expect(context.rows()[2]!.textContent).toContain("Result unknown");
    }
  });

  test("restores only the exact saved account and search does not change selected connections", async () => {
    const context = picker(5, true, [{ sourceId: "source-3", connectionId: "account-3" }]);
    await waitReady(context.host);
    expect(context.selected().map(row => row.connectionId)).toEqual(["account-3"]);
    change(input(context.host, "Search connections"), "Connection 2");
    expect(context.rows()).toHaveLength(1);
    expect(context.selected().map(row => row.connectionId)).toEqual(["account-3"]);
    change(input(context.host, "Search connections"), "");
    expect(context.rows()).toHaveLength(5);
    expect(context.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a failed credential renewal replaces the previously ready sign-in status", async () => {
    const context = picker(1);
    await waitReady(context.host);
    expect(context.rows()[0]!.textContent).toContain("Signed in");
    context.remote.discoverRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("outcome_unknown", "oauth_recovery_required"));
    context.chooseAll(); button(context.host, "Load tools").click();
    await vi.waitFor(() => expect(context.rows()[0]!.textContent).toContain("Sign-in needs attention"));
    expect(context.rows()[0]!.textContent).toContain("Check sign-in");
    expect(context.rows()[0]!.textContent).not.toContain("Signed in");
    expect(context.connections.prepareOAuthSetup).not.toHaveBeenCalled();
  });

  test("setup opens separately, preserves the draft, and returns keyboard focus to its row", async () => {
    const { host, remote, profiles } = fixture();
    await chooseComposition(host);
    change(input(host, "Profile name"), "My unsaved profile draft");
    profileStep(host, "Tools & connections").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    await vi.waitFor(() => expect(document.activeElement).toBe(button(host, "Go to profile step")));
    const trigger = button(host, "Set up Fixture MCP · Fixture connection");
    trigger.focus();
    await vi.waitFor(() => {
      const tooltip = document.getElementById(trigger.getAttribute("aria-describedby")!);
      expect(tooltip?.textContent).toBe("Set up sign-in and tools");
      expect(tooltip?.getAttribute("aria-hidden")).toBe("false");
    });
    trigger.click();
    await vi.waitFor(() => expect(document.querySelector('[role="dialog"] .remote-tool-setup')).not.toBeNull());
    expect(host.querySelector(".remote-tool-setup")).toBeNull();
    await vi.waitFor(() => expect(button(document.body, "Back to profile").disabled).toBe(false));
    button(document.body, "Back to profile").click();
    await vi.waitFor(() => expect(document.querySelector(".remote-tool-setup")).toBeNull());
    await vi.waitFor(() => expect(document.activeElement).toBe(trigger));
    expect(input(host, "Profile name").value).toBe("My unsaved profile draft");
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("refreshing status does not reselect a saved connection the user unchecked", async () => {
    const context = picker(2, true, [{ sourceId: "source-0", connectionId: "account-0" }]);
    await waitReady(context.host);
    context.rows()[0]!.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
    expect(context.selected()).toHaveLength(0);
    button(context.host, "Refresh connections").click();
    await waitReady(context.host);
    expect(context.rows()[0]!.querySelector<HTMLInputElement>('input[type="checkbox"]')!.checked).toBe(false);
    expect(context.selected()).toHaveLength(0);
    expect(context.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a slow server does not hold up the other connections", async () => {
    const context = picker();
    let finish!: (value: RemoteCatalogOperation) => void;
    context.remote.discoverRemoteCatalog.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    await waitReady(context.host);
    context.chooseAll(); button(context.host, "Load tools").click();
    await vi.waitFor(() => expect(context.selected()).toHaveLength(4));
    expect(context.rows()[0]!.textContent).toContain("Loading tools…");
    expect(context.busy).toHaveBeenLastCalledWith(true);
    finish(catalog({ sourceId: "source-0", connectionId: "account-0" }));
    await vi.waitFor(() => expect(context.selected()).toHaveLength(5));
    await waitReady(context.host);
    expect(context.remote.discoverRemoteCatalog).toHaveBeenCalledTimes(5);
  });

  test("an uncertain explicit refresh removes only that connection’s old catalog handle", async () => {
    const context = picker(2, true, [{ sourceId: "source-0", connectionId: "account-0" },
      { sourceId: "source-1", connectionId: "account-1" }]);
    await waitReady(context.host);
    expect(context.selected()).toHaveLength(2);
    context.remote.discoverRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("outcome_unknown"));
    button(context.host, "Refresh tools for Connection 1").click();
    await vi.waitFor(() => expect(context.selected().map(row => row.connectionId)).toEqual(["account-1"]));
    expect(context.rows()[0]!.textContent).toContain("Result unknown");
    expect(context.rows()[0]!.querySelector<HTMLInputElement>('input[type="checkbox"]')!.checked).toBe(true);
    expect(context.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });
});
