import { chooseConnectionOption, openConnectionDisclosure } from "../../../../test-support/connectionControls";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import {
  ConnectionMutationError,
  type ConnectionList,
  type ConnectionOperations,
  type ConnectionRecord,
} from "../../../contracts/connections/connections";
import type { ActivatedSettingsCatalog } from "../../../contracts/plugins/pluginSystem";
import {
  RemoteCatalogAccessReviewError,
  RemoteToolMutationError,
  type RemoteSource,
  type RemoteToolOperations,
} from "../../../contracts/connections/remoteTools";
import { SystemConnectionsPanel, type ConnectionToolsSetupRequest } from "./SystemConnectionsPanel";

const TYPE_ID = "ai.branespace.example.connection.account";
const CONNECTION_ID = `conn_${"1".repeat(32)}`;
const DIGEST = `sha256:${"a".repeat(64)}`;
const disposers: Array<() => void> = [];
afterEach(async () => {
  disposers.splice(0).forEach((dispose) => dispose());
  // Dialog teardown restores focus on a timer and accessibility on the next frame.
  await new Promise<void>(resolve => window.setTimeout(() => requestAnimationFrame(() => resolve()), 0));
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

function mount(
  operations: ConnectionOperations,
  remote?: RemoteToolOperations,
  mcp = false,
  revision = () => 0,
  onOpenProfiles?: () => void,
  onOpenPlugins?: () => void,
  setupRequest?: () => ConnectionToolsSetupRequest | undefined,
) {
  const host = document.createElement("div");
  document.body.append(host);
  const data = catalog();
  const declarations = mcp
    ? {
        ...data,
        connectionTypes: data.connectionTypes.map((item) => ({
          ...item,
          secretRequirements: [],
          advertisedRoles: ["agent.tool.remote_source"],
        })),
      }
    : data;
  disposers.push(
    render(
      () => (
        <SystemConnectionsPanel
          authorityAvailable
          operations={operations}
          remoteTools={remote}
          catalog={declarations}
          catalogError={undefined}
          catalogLoading={false}
          refreshRevision={revision()}
          onOpenProfiles={onOpenProfiles}
          onOpenPlugins={onOpenPlugins}
          setupRequest={setupRequest?.()}
        />
      ),
      host,
    ),
  );
  return document.body;
}
function fill(host: HTMLElement, label: string, value: string) {
  const element = requiredElement<HTMLInputElement>(
    host,
    `input[aria-label="${label}"]`,
  );
  element.value = value;
  element.dispatchEvent(new Event("input", { bubbles: true }));
}
function ariaButton(host: HTMLElement, label: string) {
  return requiredElement<HTMLButtonElement>(
    host,
    `button[aria-label="${label}"]`,
  );
}
async function start(_host: HTMLElement) {
  await waitFor(() => !button(document.body, "Add connection").disabled);
  button(document.body, "Add connection").click();
  await chooseConnectionOption(document.body, "Connection service", TYPE_ID);
  button(document.body, "Next").click();
}
function source(): RemoteSource {
  return {
    sourceId: "22222222-2222-4222-8222-222222222222",
    originClass: "custom_brane",
    publicName: "Example account",
    state: "active",
    revision: 1,
    connectionTypeId: TYPE_ID,
    endpointSettingField: "endpoint",
    authenticationClass: "oauth_bearer",
    connectionId: CONNECTION_ID,
    ownerPluginId: null,
  };
}
function remoteOperations() {
  return {
    listRemoteSources: vi
      .fn()
      .mockResolvedValue({
        sources: [],
        limit: 100,
        returnedCount: 0,
        nextAfterSourceId: null,
      }),
    createRemoteSource: vi
      .fn()
      .mockResolvedValue({ source: source(), duplicate: false }),
    updateRemoteSource: vi.fn(),
    inspectRemoteSource: vi.fn(),
    disableRemoteSource: vi.fn(),
    deleteRemoteSource: vi.fn(),
    listRemoteClientOptions: vi
      .fn()
      .mockResolvedValue({ options: [], expiresInSeconds: 60 }),
    inspectRemoteClientSelection: vi
      .fn()
      .mockResolvedValue({ state: "unselected" }),
    inspectLatestRemoteCatalog: vi.fn().mockResolvedValue({ operation: null }),
    saveRemoteClientSelection: vi.fn(),
    clearRemoteClientSelection: vi.fn(),
    reviewRemoteCatalogAccess: vi.fn(),
    authorizeRemoteCatalog: vi.fn(),
    revokeRemoteCatalog: vi.fn(),
    discoverRemoteCatalog: vi.fn(), loadRemoteCatalog: vi.fn(),
    inspectRemoteCatalogOperation: vi.fn(),
  };
}

describe("Unified Connections", () => {
  test("catalog caller recovery opens Plugins and closes saved connection details without changing it", async () => {
    const remote = remoteOperations();
    remote.listRemoteSources.mockResolvedValue({ sources: [{ ...source(), authenticationClass: "none" }], nextAfterSourceId: null });
    remote.inspectRemoteClientSelection.mockResolvedValue({ state: "selected", clientId: "fixture.gateway", revision: 1 });
    remote.listRemoteClientOptions.mockResolvedValue({ options: [{ optionId: "option", clientId: "fixture.gateway", publicName: "Fixture gateway" }], expiresInSeconds: 60 });
    remote.reviewRemoteCatalogAccess.mockRejectedValue(new RemoteCatalogAccessReviewError("catalog_caller_unavailable"));
    const operations = connectionOperations({ listConnections: vi.fn().mockResolvedValue(connectionList([connectionRecord()])) });
    const onOpenPlugins = vi.fn();
    const host = mount(operations, remote, true, () => 0, undefined, onOpenPlugins);
    await waitFor(() => host.querySelectorAll("tbody tr").length === 1);
    ariaButton(host, "Set up Configured account").click();
    await waitFor(() => !button(host, "Next").disabled);
    button(host, "Next").click();
    await waitFor(() => findButton(host, "Open plugins")?.disabled === false);
    expect(host.querySelector('[role="dialog"]')).not.toBeNull();
    expect(onOpenPlugins).not.toHaveBeenCalled();
    button(host, "Open plugins").click();
    expect(onOpenPlugins).toHaveBeenCalledTimes(1);
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    expect(operations.updateConnection).not.toHaveBeenCalled();
    expect(remote.saveRemoteClientSelection).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("discovered tools open Profiles and close connection details without adding or authorizing a tool", async () => {
    const remote = remoteOperations();
    remote.listRemoteSources.mockResolvedValue({ sources: [{ ...source(), authenticationClass: "none" }], nextAfterSourceId: null });
    remote.inspectRemoteClientSelection.mockResolvedValue({ state: "selected", clientId: "fixture.gateway", revision: 1 });
    remote.listRemoteClientOptions.mockResolvedValue({ options: [{ optionId: "option", clientId: "fixture.gateway", publicName: "Fixture gateway" }], expiresInSeconds: 60 });
    remote.inspectLatestRemoteCatalog.mockResolvedValue({ operation: { status: "observed", catalogAvailable: true,
      expiresAtEpochMs: Date.now() + 300_000, acceptedCount: 3, rejectedCount: 0 } });
    remote.reviewRemoteCatalogAccess.mockResolvedValue({ selectionRevision: 1, expiresInSeconds: 60 });
    const onOpenProfiles = vi.fn();
    const host = mount(connectionOperations({ listConnections: vi.fn().mockResolvedValue(connectionList([connectionRecord()])) }), remote, true, () => 0, onOpenProfiles);
    await waitFor(() => host.querySelectorAll("tbody tr").length === 1);
    ariaButton(host, "Set up Configured account").click();
    await waitFor(() => !button(host, "Next").disabled);
    button(host, "Next").click();
    await waitFor(() => !button(host, "Open profiles").disabled);
    expect(onOpenProfiles).not.toHaveBeenCalled();
    button(host, "Open profiles").click();
    expect(onOpenProfiles).toHaveBeenCalledTimes(1);
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    expect(remote.saveRemoteClientSelection).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("background refresh preserves a draft and an in-flight save", async () => {
    const [revision, setRevision] = createSignal(0);
    const mutation = deferred<ConnectionRecord>();
    const createConnection = vi.fn<ConnectionOperations["createConnection"]>().mockReturnValue(mutation.promise);
    const operations = connectionOperations({ createConnection });
    const host = mount(operations, undefined, false, revision);
    await start(host);
    fill(host, "Connection name", "Unsaved MCP account");
    fill(host, "Server URL", "https://tools.example.test/mcp");
    fill(host, "API key", "transient-fixture");
    const editor = host.querySelector(".connection-editor");
    for (let update = 1; update <= 3; update++) {
      setRevision(update);
      await Promise.resolve();
      expect(host.querySelector(".connection-editor")).toBe(editor);
      expect(requiredElement<HTMLInputElement>(host, '[aria-label="Connection name"]').value).toBe("Unsaved MCP account");
    }
    button(host, "Next").click();
    button(host, "Save connection").click();
    await waitFor(() => createConnection.mock.calls.length === 1);
    const request = createConnection.mock.calls[0]![0];
    setRevision(4);
    await Promise.resolve();
    expect(request.signal?.aborted).toBe(false);
    expect(host.querySelector(".connection-editor")).toBe(editor);
    mutation.resolve(connectionRecord());
    await waitFor(() => host.querySelector(".connection-editor") === null);
    expect(createConnection).toHaveBeenCalledTimes(1);
  });

  test("background refresh preserves MCP setup and resumes inventory reads on close", async () => {
    const [revision, setRevision] = createSignal(0);
    const remote = remoteOperations();
    remote.listRemoteSources.mockImplementation(async () => ({ sources: [source()], nextAfterSourceId: null }));
    const operations = connectionOperations({ listConnections: vi.fn().mockImplementation(async () => connectionList([connectionRecord()])) });
    const host = mount(operations, remote, true, revision);
    await waitFor(() => host.querySelectorAll("tbody tr").length === 1);
    ariaButton(host, "Set up Configured account").click();
    const setup = host.querySelector('[aria-label="OAuth sign-in"]');
    expect(setup).not.toBeNull();
    const reads = vi.mocked(operations.listConnections).mock.calls.length;
    for (let update = 1; update <= 3; update++) {
      setRevision(update);
      await Promise.resolve();
      expect(host.querySelector('[aria-label="OAuth sign-in"]')).toBe(setup);
    }
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    ariaButton(host, "Close connection details").click();
    await waitFor(() => vi.mocked(operations.listConnections).mock.calls.length > reads);
  });

  test("a late inventory response cannot remove an opened details dialog", async () => {
    const late = deferred<ConnectionList>();
    const listConnections = vi.fn().mockResolvedValueOnce(connectionList([connectionRecord()])).mockReturnValueOnce(late.promise);
    const host = mount(connectionOperations({ listConnections }));
    await waitFor(() => host.querySelectorAll("tbody tr").length === 1);
    ariaButton(host, "Refresh connections").click();
    await waitFor(() => listConnections.mock.calls.length === 2);
    ariaButton(host, "Details for Configured account").click();
    const dialog = host.querySelector('[role="dialog"]');
    late.resolve(connectionList([]));
    await Promise.resolve();
    await Promise.resolve();
    expect(host.querySelector('[role="dialog"]')).toBe(dialog);
    expect(host.querySelector('[aria-label="Connection details"]')?.textContent).toContain("Example account");
  });

  test("authority loss still closes an unsaved editor and clears its secret input", async () => {
    const [available, setAvailable] = createSignal(true);
    const operations = connectionOperations({});
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(render(() => <SystemConnectionsPanel authorityAvailable={available()}
      operations={operations} catalog={catalog()} catalogLoading={false}
      catalogError={undefined} refreshRevision={0} />, host));
    await start(host);
    fill(document.body, "API key", "fixture-transient-secret");
    setAvailable(false);
    expect(document.body.querySelector(".connection-editor")).toBeNull();
    expect(document.body.querySelector('input[type="password"]')).toBeNull();
    expect(operations.createConnection).not.toHaveBeenCalled();
  });

  test("one grid shows each connection once and keeps declaration templates out", async () => {
    const remote = remoteOperations();
    remote.listRemoteSources.mockResolvedValue({
      sources: [
        source(),
        {
          ...source(),
          sourceId: "plugin.template",
          originClass: "plugin_facet",
          connectionId: null,
          state: "declared",
          revision: null,
        },
      ],
      nextAfterSourceId: null,
    });
    const host = mount(
      connectionOperations({
        listConnections: vi
          .fn()
          .mockResolvedValue(connectionList([connectionRecord()])),
      }),
      remote,
      true,
    );
    await waitFor(() => document.body.querySelectorAll("tbody tr").length === 1);
    expect(document.body.querySelectorAll("table").length).toBe(1);
    expect(document.body.textContent).not.toContain("plugin.template");
    expect(document.body.textContent).not.toContain(CONNECTION_ID);
    ariaButton(host, "Set up Configured account").click();
    expect(
      document.body.querySelector("[role=\"dialog\"][data-expanded] [aria-label=\"OAuth sign-in\"]"),
    ).not.toBeNull();
    expect(remote.createRemoteSource).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("filters saved connections and includes deleted rows only when requested", async () => {
    const host = mount(connectionOperations({ listConnections: vi.fn().mockResolvedValue(connectionList([
      connectionRecord(), connectionRecord({ connectionId: "conn_deleted", displayName: "Old account", status: "deleted" }),
    ])) }));
    await waitFor(() => host.querySelectorAll("tbody tr").length === 1);
    const count = () => host.querySelector(".connections-manager__count")?.textContent;
    expect(count()).toBe("Connections: 1");
    host.querySelector<HTMLInputElement>('.br-checkbox input')!.click();
    expect(host.querySelectorAll("tbody tr")).toHaveLength(2);
    fill(host, "Search connections", "old");
    expect(host.querySelectorAll("tbody tr")).toHaveLength(1);
    expect(host.querySelector("tbody tr")?.textContent).toContain("Old account");
    expect(count()).toBe("Connections: 1");
    expect(ariaButton(host, "Edit Old account").disabled).toBe(true);
    fill(host, "Search connections", "unmatched");
    expect(host.textContent).toContain("No matching connections");
    expect(count()).toBe("Connections: 0");
  });

  test("details use keyboard tabs and opening the overview does not start tool setup", async () => {
    const remote = remoteOperations();
    remote.listRemoteSources.mockResolvedValue({ sources: [source()], nextAfterSourceId: null });
    const host = mount(connectionOperations({ listConnections: vi.fn().mockResolvedValue(connectionList([connectionRecord()])) }), remote, true);
    await waitFor(() => host.querySelectorAll("tbody tr").length === 1);
    ariaButton(host, "Details for Configured account").click();
    expect(host.querySelector('table[aria-label="Connection details"]')).not.toBeNull();
    expect(host.querySelector('[aria-label="OAuth sign-in"]')).toBeNull();
    expect(remote.inspectRemoteClientSelection).not.toHaveBeenCalled();
    const overview = host.querySelector<HTMLButtonElement>('[role="tab"][data-key="overview"]')!;
    overview.focus();
    overview.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    await waitFor(() => host.querySelector('[aria-label="OAuth sign-in"]') !== null);
    const setup = host.querySelector<HTMLButtonElement>('[role="tab"][data-key="setup"]')!;
    expect(setup.getAttribute("aria-selected")).toBe("true");
    expect(host.querySelector('[role="tabpanel"]')?.getAttribute("aria-labelledby")).toBe(setup.id);
    expect(remote.createRemoteSource).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a create wizard preserves drafts between steps and submits only on Save connection, clearing secrets", async () => {
    const mutation = deferred<ConnectionRecord>();
    const createConnection = vi
      .fn<ConnectionOperations["createConnection"]>()
      .mockReturnValue(mutation.promise);
    const host = mount(connectionOperations({ createConnection }));
    await start(host);
    fill(host, "Connection name", "My account");
    fill(host, "Server URL", "https://example.invalid");
    fill(host, "API key", "transient-test-value");
    button(document.body, "Next").click();
    expect(createConnection).not.toHaveBeenCalled();
    button(document.body, "Back").click();
    expect(
      requiredElement<HTMLInputElement>(host, '[aria-label="Connection name"]')
        .value,
    ).toBe("My account");
    button(document.body, "Next").click();
    button(document.body, "Save connection").click();
    await waitFor(() => createConnection.mock.calls.length === 1);
    expect(createConnection).toHaveBeenCalledWith(
      expect.objectContaining({
        connectionTypeId: TYPE_ID,
        displayName: "My account",
        settings: { endpoint: "https://example.invalid" },
        secretValues: { api_key: "transient-test-value" },
        setDefault: true,
      }),
    );
    expect(
      requiredElement<HTMLInputElement>(host, 'input[type="password"]').value,
    ).toBe("");
    expect(document.body.textContent).not.toContain("transient-test-value");
    expect(button(host, "Save connection").getAttribute("aria-busy")).toBe("true");
    expect(button(host, "Save connection").querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(button(host, "Back").disabled).toBe(true);
    expect(ariaButton(host, "Close connection editor").disabled).toBe(true);
    expect(host.querySelector('.connection-wizard [role="alert"]')).toBeNull();
    host.querySelector('.connection-wizard')!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(host.querySelector('[role="alertdialog"]')).toBeNull();
    mutation.resolve(connectionRecord());
    await waitFor(() => document.body.querySelector(".connection-editor") === null);
  });

  test("invalid details stay on the current step and display a footer warning", async () => {
    const createConnection = vi.fn<ConnectionOperations["createConnection"]>();
    const host = mount(connectionOperations({ createConnection }));
    await start(host);
    button(document.body, "Next").click();
    expect(requiredElement(document.body, '[role="alert"]').textContent).toContain(
      "API key is required",
    );
    expect(document.querySelector('.connection-wizard .br-dialog-window__footer [role="alert"]')).not.toBeNull();
    expect(document.querySelector('.connection-wizard__intro h3')?.textContent).toBe("Configure your connection");
    expect(document.querySelector('[aria-label="Review"]')).toBeNull();
    expect(findButton(host, "Save connection")).toBeUndefined();
    document.querySelector('.connection-editor')!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    expect(createConnection).not.toHaveBeenCalled();
  });

  test("invalid settings JSON blocks review and a corrected document updates the form", async () => {
    const createConnection = vi.fn<ConnectionOperations["createConnection"]>();
    const host = mount(connectionOperations({ createConnection }));
    await start(host);
    fill(host, "API key", "transient-test-value");
    openConnectionDisclosure(host, "Advanced settings document");
    const input = requiredElement<HTMLTextAreaElement>(host, 'textarea[aria-label="Connection settings JSON"]');
    const changeDocument = (value: string) => {
      input.value = value;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new FocusEvent("blur"));
    };
    changeDocument("[]");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(document.getElementById(input.getAttribute("aria-describedby")!)?.textContent).toContain("Enter a JSON object");
    button(host, "Next").click();
    expect(button(host, "Next").disabled).toBe(false);
    expect(host.querySelector('section.connection-editor__fields:not([hidden])')?.contains(input)).toBe(true);
    expect(createConnection).not.toHaveBeenCalled();
    changeDocument('{"endpoint":"https://updated.example.test"}');
    expect(input.getAttribute("aria-invalid")).not.toBe("true");
    expect(requiredElement<HTMLInputElement>(host, 'input[aria-label="Server URL"]').value).toBe("https://updated.example.test");
    button(host, "Next").click();
    expect(button(host, "Save connection").disabled).toBe(false);
    expect(createConnection).not.toHaveBeenCalled();
  });

  test("an uncertain connection save blocks another save and never creates an MCP source", async () => {
    const createConnection = vi
      .fn<ConnectionOperations["createConnection"]>()
      .mockRejectedValue(
        new ConnectionMutationError("outcome_unknown", "unknown"),
      );
    const remote = remoteOperations();
    const host = mount(
      connectionOperations({ createConnection }),
      remote,
      true,
    );
    await start(host);
    fill(host, "Server URL", "https://tools.example.test/mcp");
    await chooseConnectionOption(document.body, "MCP authentication", "oauth_bearer");
    button(document.body, "Next").click();
    button(document.body, "Save and set up sign-in").click();
    await waitFor(() => document.body.textContent?.includes("save result is unknown"));
    expect(button(document.body, "Save and set up sign-in").disabled).toBe(true);
    expect(remote.createRemoteSource).not.toHaveBeenCalled();
    expect(createConnection).toHaveBeenCalledTimes(1);
  });

  test("saving a new OAuth source opens the local sign-in review without approving or discovering", async () => {
    const remote = remoteOperations();
    const operations = connectionOperations({});
    const idle = { connectionId: CONNECTION_ID, requestId: null, step: "idle" as const, options: null, review: null };
    const prepareOAuthSetup = vi.fn().mockResolvedValue({ ...idle, step: "registration_required" });
    const decideOAuthSetup = vi.fn();
    const host = mount(
      {
        ...operations,
        prepareOAuthSetup, decideOAuthSetup, inspectOAuthSetup: vi.fn().mockResolvedValue(idle),
        inspectOAuthAuthorization: vi
          .fn()
          .mockResolvedValue({
            connectionId: CONNECTION_ID,
            lifecycleState: "absent",
            authorizationId: null,
          }),
      },
      remote,
      true,
    );
    await start(host);
    fill(host, "Server URL", "https://tools.example.test/mcp");
    await chooseConnectionOption(document.body, "MCP authentication", "oauth_bearer");
    expect(document.body.textContent).toContain("register a public OAuth client");
    button(document.body, "Next").click();
    button(document.body, "Save and set up sign-in").click();
    await waitFor(() => remote.createRemoteSource.mock.calls.length === 1);
    expect(remote.createRemoteSource).toHaveBeenCalledWith(
      expect.objectContaining({
        connectionId: CONNECTION_ID,
        authenticationClass: "oauth_bearer",
        endpointSettingField: "endpoint",
      }),
    );
    await waitFor(() => document.body.textContent?.includes("Not signed in"));
    await waitFor(() => prepareOAuthSetup.mock.calls.length === 1);
    expect(prepareOAuthSetup).toHaveBeenCalledWith(expect.objectContaining({ connectionId: CONNECTION_ID, sourceId: source().sourceId, replaceExisting: false }));
    expect(decideOAuthSetup).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("an unloaded OAuth runtime explains recovery and retries the saved source request only", async () => {
    const remote = remoteOperations();
    remote.createRemoteSource.mockRejectedValueOnce(
      new RemoteToolMutationError("refused", "oauth_runtime_unavailable"),
    );
    const operations = connectionOperations({});
    const prepareOAuthSetup = vi.fn();
    const host = mount({ ...operations, prepareOAuthSetup,
      inspectOAuthAuthorization: vi.fn().mockResolvedValue({
        connectionId: CONNECTION_ID, lifecycleState: "absent", authorizationId: null,
      }),
    }, remote, true);
    await start(host);
    fill(host, "Server URL", "https://mcp.cloudflare.com/mcp");
    await chooseConnectionOption(document.body, "MCP authentication", "oauth_bearer");
    button(document.body, "Next").click();
    button(document.body, "Save and set up sign-in").click();
    await waitFor(() => document.body.textContent?.includes("Retry MCP setup"));
    expect(document.body.textContent).toContain("OAuth sign-in support is unavailable");
    expect(document.body.textContent).toContain("System → Settings → Plugins");
    expect(document.body.textContent).toContain("Complete any requested restart, then retry MCP setup");
    expect(document.body.textContent).toContain("Your saved connection will be reused");
    expect(document.body.textContent).not.toMatch(/development|R&D|SDK/);
    expect(document.body.textContent).not.toContain("MCP setup could not be confirmed");
    expect(remote.createRemoteSource).toHaveBeenCalledTimes(1);
    button(document.body, "Retry MCP setup").click();
    await waitFor(() => document.body.textContent?.includes("Not signed in"));
    const [first, second] = remote.createRemoteSource.mock.calls;
    expect({ ...first[0], signal: undefined }).toEqual({ ...second[0], signal: undefined });
    expect(operations.createConnection).toHaveBeenCalledTimes(1);
    expect(prepareOAuthSetup).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("an uncertain MCP save reuses its exact request without creating a second connection", async () => {
    const remote = remoteOperations();
    const retry = deferred<{ source: RemoteSource; duplicate: boolean }>();
    remote.createRemoteSource.mockRejectedValueOnce(
      new RemoteToolMutationError("outcome_unknown"),
    ).mockReturnValueOnce(retry.promise);
    const operations = connectionOperations({});
    const host = mount(operations, remote, true);
    await start(host);
    fill(host, "Server URL", "https://tools.example.test/mcp");
    await chooseConnectionOption(document.body, "MCP authentication", "oauth_bearer");
    button(document.body, "Next").click();
    button(document.body, "Save and set up sign-in").click();
    await waitFor(() => document.body.textContent?.includes("Retry MCP setup"));
    button(document.body, "Retry MCP setup").click();
    await waitFor(() => remote.createRemoteSource.mock.calls.length === 2);
    const first = remote.createRemoteSource.mock.calls[0][0];
    const second = remote.createRemoteSource.mock.calls[1][0];
    expect({ ...first, signal: undefined }).toEqual({
      ...second,
      signal: undefined,
    });
    expect(operations.createConnection).toHaveBeenCalledTimes(1);
    expect(button(host, "Retry MCP setup").getAttribute("aria-busy")).toBe("true");
    expect(button(host, "Retry MCP setup").disabled).toBe(true);
    expect(host.querySelector('.connection-wizard__footer-stack')?.textContent).toContain("Completing tool setup");
    retry.resolve({ source: source(), duplicate: false });
    await waitFor(() => host.querySelector('.connection-editor') === null);
  });

  test("a fresh view can complete MCP setup for a saved connection that has no source", async () => {
    const record = connectionRecord({ secretRefs: {}, settings: { endpoint: "https://mcp.cloudflare.com/mcp" } });
    const operations = connectionOperations({
      listConnections: vi.fn().mockResolvedValue(connectionList([record])),
      updateConnection: vi.fn().mockResolvedValue(record),
      inspectOAuthAuthorization: vi.fn().mockResolvedValue({
        connectionId: CONNECTION_ID, lifecycleState: "absent", authorizationId: null,
      }),
    });
    const remote = remoteOperations();
    const host = mount(operations, remote, true);
    await waitFor(() => !button(document.body, "Add connection").disabled);
    ariaButton(host, "Edit Configured account").click();
    await chooseConnectionOption(document.body, "MCP authentication", "oauth_bearer");
    button(document.body, "Next").click();
    button(document.body, "Save changes").click();
    await waitFor(() => document.body.textContent?.includes("Not signed in"));
    expect(operations.createConnection).not.toHaveBeenCalled();
    expect(operations.updateConnection).toHaveBeenCalledTimes(1);
    expect(remote.createRemoteSource).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      connectionId: CONNECTION_ID, authenticationClass: "oauth_bearer",
    }));
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("edit preserves the service and stored credentials", async () => {
    const operations = connectionOperations({
      listConnections: vi
        .fn()
        .mockResolvedValue(connectionList([connectionRecord()])),
    });
    const host = mount(operations);
    await waitFor(() => document.body.querySelectorAll("tbody tr").length === 1);
    ariaButton(host, "Edit Configured account").click();
    expect(host.querySelector('.connection-wizard__intro p')?.textContent).toBe("Step 1 of 2");
    expect(button(host, "Back").disabled).toBe(true);
    expect(host.querySelector('table[aria-label="Connection service"]')?.textContent).toContain("Example account");
    fill(host, "Connection name", "Renamed account");
    button(document.body, "Next").click();
    button(document.body, "Save changes").click();
    await waitFor(
      () => vi.mocked(operations.updateConnection).mock.calls.length === 1,
    );
    expect(operations.updateConnection).toHaveBeenCalledWith(
      expect.objectContaining({
        connectionId: CONNECTION_ID,
        displayName: "Renamed account",
        secretRefs: { api_key: "connection:example_api_key" },
      }),
    );
    expect(operations.createConnection).not.toHaveBeenCalled();
  });

  test("the creation wizard has three sequential steps and validates before advancing", async () => {
    const operations = connectionOperations({});
    const host = mount(operations);
    await waitFor(() => !button(host, "Add connection").disabled);
    button(host, "Add connection").click();
    expect(host.querySelector('.connection-wizard__intro p')?.textContent).toBe("Step 1 of 3");
    expect(host.querySelector('.profile-wizard__steps')).toBeNull();
    expect(button(host, "Back").disabled).toBe(true);
    const next = button(host, "Next: Connection details");
    expect(next.form).toBe(host.querySelector('.connection-editor'));
    next.click();
    expect(host.querySelector('.br-dialog-window__footer [role="alert"]')?.textContent).toContain("Choose the service");
    await chooseConnectionOption(host, "Connection service", TYPE_ID);
    next.click();
    expect(host.querySelector('.connection-wizard__intro p')?.textContent).toBe("Step 2 of 3");
    expect(button(host, "Next: Review").disabled).toBe(false);
    expect(host.querySelector('.connection-wizard__footer-stack [role="alert"]')).toBeNull();
    button(host, "Back").click();
    expect(ariaButton(host, "Connection service").textContent).toContain("Example account");
    expect(operations.createConnection).not.toHaveBeenCalled();
  });

  test.each([false, true])("closing the wizard requires confirmation and keeps the draft when cancelled (editing: %s)", async editing => {
    const operations = connectionOperations({ listConnections: vi.fn().mockResolvedValue(connectionList(editing ? [connectionRecord()] : [])) });
    const host = mount(operations);
    if (editing) {
      await waitFor(() => host.querySelectorAll("tbody tr").length === 1);
      ariaButton(host, "Edit Configured account").click();
    } else await start(host);
    fill(host, "Connection name", "Unsaved name");
    if (!editing) fill(host, "API key", "transient-test-value");
    await new Promise(resolve => setTimeout(resolve, 0));
    document.querySelector(".br-overlay")!.dispatchEvent(new MouseEvent("pointerdown", { button: 0, bubbles: true }));
    expect(host.querySelector('.connection-editor')).not.toBeNull();
    expect(host.querySelector('[role="alertdialog"]')).toBeNull();
    host.querySelector('.connection-wizard')!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await waitFor(() => host.querySelector('[role="alertdialog"]') !== null);
    button(host, "Continue editing").click();
    await waitFor(() => host.querySelector('[role="alertdialog"]') === null);
    expect(requiredElement<HTMLInputElement>(host, 'input[aria-label="Connection name"]').value).toBe("Unsaved name");
    if (!editing) expect(requiredElement<HTMLInputElement>(host, 'input[aria-label="API key"]').value).toBe("transient-test-value");
    ariaButton(host, "Close connection editor").click();
    button(host, "Close setup").click();
    await waitFor(() => host.querySelector('.connection-editor') === null);
    expect(operations.createConnection).not.toHaveBeenCalled();
    expect(operations.updateConnection).not.toHaveBeenCalled();
    if (!editing) {
      await start(host);
      expect(requiredElement<HTMLInputElement>(host, 'input[aria-label="API key"]').value).toBe("");
    }
  });

  test("deleting requires a dialog decision and preserves history visibility", async () => {
    const operations = connectionOperations({
      listConnections: vi
        .fn()
        .mockResolvedValueOnce(connectionList([connectionRecord()]))
        .mockResolvedValue(
          connectionList([connectionRecord({ status: "deleted" })]),
        ),
    });
    const host = mount(operations);
    await waitFor(() => document.body.querySelectorAll("tbody tr").length === 1);
    ariaButton(host, "Delete Configured account").click();
    expect(operations.deleteConnection).not.toHaveBeenCalled();
    button(document.body, "Delete connection").click();
    await waitFor(() => document.body.textContent?.includes("Connection deleted."));
    expect(document.body.querySelectorAll("tbody tr").length).toBe(0);
    expect(operations.deleteConnection).toHaveBeenCalledTimes(1);
  });

  test("all source pages are read so an existing later-page source is edited rather than duplicated", async () => {
    const remote = remoteOperations();
    remote.listRemoteSources
      .mockResolvedValueOnce({ sources: [], nextAfterSourceId: "next" })
      .mockResolvedValueOnce({ sources: [source()], nextAfterSourceId: null });
    const operations = connectionOperations({
      listConnections: vi
        .fn()
        .mockResolvedValue(connectionList([connectionRecord()])),
    });
    remote.updateRemoteSource.mockResolvedValue({
      source: source(),
      duplicate: false,
    });
    const host = mount(operations, remote, true);
    await waitFor(() => !button(document.body, "Add connection").disabled);
    expect(remote.listRemoteSources).toHaveBeenCalledWith(
      expect.objectContaining({ afterSourceId: "next" }),
    );
    ariaButton(host, "Edit Configured account").click();
    fill(host, "Connection name", "Renamed tools");
    button(document.body, "Next").click();
    button(document.body, "Save changes").click();
    await waitFor(() => remote.updateRemoteSource.mock.calls.length === 1);
    expect(remote.createRemoteSource).not.toHaveBeenCalled();
  });

  test("losing authority closes the draft and ignores an old inventory response", async () => {
    const late = deferred<ConnectionList>();
    const operations = connectionOperations({
      listConnections: vi.fn().mockReturnValue(late.promise),
    });
    const [available, setAvailable] = createSignal(true);
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(
      render(
        () => (
          <SystemConnectionsPanel
            authorityAvailable={available()}
            operations={available() ? operations : undefined}
            catalog={catalog()}
            catalogError={undefined}
            catalogLoading={false}
            refreshRevision={0}
          />
        ),
        host,
      ),
    );
    setAvailable(false);
    late.resolve(connectionList([connectionRecord()]));
    await Promise.resolve();
    await Promise.resolve();
    expect(document.body.textContent).not.toContain("Configured account");
    expect(button(document.body, "Add connection").disabled).toBe(true);
  });
});
function catalog(): ActivatedSettingsCatalog {
  return {
    activatedPluginCount: 1,
    settingsSchemaCount: 0,
    connectionTypeCount: 1,
    lifecycleError: null,
    activationError: null,
    schemas: [],
    connectionTypes: [
      {
        pluginId: "ai.branespace.example",
        connectionTypeId: TYPE_ID,
        displayName: "Example account",
        aliases: ["example"],
        settingsSchema: {
          type: "object",
          additionalProperties: false,
          properties: { endpoint: { type: "string", title: "Server URL" } },
        },
        secretRequirements: [
          {
            name: "api_key",
            kind: "api_key",
            required: true,
            displayName: "API key",
          },
        ],
        advertisedRoles: ["example.role"],
        defaultRecommended: true,
        digest: DIGEST,
      },
    ],
  };
}

function connectionList(
  connections: readonly ConnectionRecord[],
): ConnectionList {
  return {
    schemaVersion: 1,
    returnedCount: connections.length,
    defaultCount: connections.some((item) => item.connectionTypeId === TYPE_ID)
      ? 1
      : 0,
    connections,
    defaults: connections.some((item) => item.connectionTypeId === TYPE_ID)
      ? [
          {
            connectionTypeId: TYPE_ID,
            connectionId: null,
            available: false,
            reason: "no default connection",
          },
        ]
      : [],
  };
}

function connectionRecord(
  overrides: Partial<ConnectionRecord> = {},
): ConnectionRecord {
  return {
    connectionId: CONNECTION_ID,
    displayName: "Configured account",
    connectionTypeId: TYPE_ID,
    declaringPluginId: "ai.branespace.example",
    connectionTypeDigest: DIGEST,
    status: "active",
    settings: { endpoint: "https://example.invalid" },
    secretRefs: { api_key: "connection:example_api_key" },
    createdAt: "2026-08-31T09:00:00Z",
    updatedAt: "2026-08-31T09:00:00Z",
    disabledAt: null,
    deletedAt: null,
    ...overrides,
  };
}

function connectionOperations(
  overrides: Partial<ConnectionOperations>,
): ConnectionOperations {
  return {
    listConnections: vi.fn().mockResolvedValue(connectionList([])),
    createConnection: vi.fn().mockResolvedValue(connectionRecord()),
    updateConnection: vi.fn().mockResolvedValue(connectionRecord()),
    setDefaultConnection: vi.fn().mockResolvedValue({
      connectionTypeId: TYPE_ID,
      connectionId: CONNECTION_ID,
      setAt: "2026-08-31T10:00:00Z",
    }),
    disableConnection: vi
      .fn()
      .mockResolvedValue(connectionRecord({ status: "disabled" })),
    deleteConnection: vi
      .fn()
      .mockResolvedValue(connectionRecord({ status: "deleted" })),
    ...overrides,
  };
}

function button(root: ParentNode, text: string): HTMLButtonElement {
  const found = findButton(root, text);
  if (found === undefined) throw new Error(`Missing button: ${text}`);
  return found;
}

function findButton(
  root: ParentNode,
  text: string,
): HTMLButtonElement | undefined {
  return Array.from(root.querySelectorAll<HTMLButtonElement>("button")).find(
    (item) => item.textContent?.trim() === text || (text === "Next" && item.textContent?.trim().startsWith("Next:")),
  );
}

function requiredElement<T extends Element>(
  root: ParentNode,
  selector: string,
): T {
  const found = root.querySelector<T>(selector);
  if (found === null) throw new Error(`Missing element: ${selector}`);
  return found;
}

async function waitFor(
  predicate: () => unknown,
  timeoutMs = 1_000,
): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!predicate()) {
    if (Date.now() >= deadline)
      throw new Error("Timed out waiting for UI state.");
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}


test.each(["exact", "missing", "wrong-account", "wrong-type", "disabled", "inventory-failure"])("setup navigation %s never substitutes another connection or source", async (kind) => {
  const remote = remoteOperations();
  const exact = { ...source(), authenticationClass: "none" as const };
  const otherId = `conn_${"2".repeat(32)}`;
  remote.listRemoteSources.mockResolvedValue({ sources: [kind === "missing" ? { ...exact, sourceId: "other-source" }
    : kind === "wrong-account" ? { ...exact, connectionId: otherId }
    : kind === "wrong-type" ? { ...exact, connectionTypeId: "other-type" } : exact], nextAfterSourceId: null });
  const operations = connectionOperations({ listConnections: vi.fn().mockResolvedValue(connectionList([
    connectionRecord({ connectionId: otherId, displayName: "Other account" }),
    connectionRecord({ status: kind === "disabled" ? "disabled" : "active" }),
  ])) });
  if (kind === "inventory-failure") remote.listRemoteSources.mockRejectedValue(new Error("Unavailable fixture"));
  const request = { id: 1, sourceId: exact.sourceId, connectionId: CONNECTION_ID };
  const host = mount(operations, remote, true, () => 0, undefined, undefined, () => request);
  if (kind === "exact") {
    await waitFor(() => remote.inspectRemoteClientSelection.mock.calls.length === 1);
    expect(remote.inspectRemoteClientSelection).toHaveBeenCalledWith(expect.objectContaining({ sourceId: exact.sourceId, connectionId: CONNECTION_ID }));
    expect(host.querySelector('[role="dialog"]')?.textContent).toContain("Configured account");
    ariaButton(host, "Close connection details").click();
    await Promise.resolve();
    expect(host.querySelector('[role="dialog"]')).toBeNull();
  } else {
    await vi.waitFor(() => expect(host.textContent).toContain("The requested connection setup is unavailable"));
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    expect(remote.inspectRemoteClientSelection).not.toHaveBeenCalled();
  }
  expect(remote.reviewRemoteCatalogAccess).not.toHaveBeenCalled();
  expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
  expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  expect(remote.saveRemoteClientSelection).not.toHaveBeenCalled();
  expect(operations.updateConnection).not.toHaveBeenCalled();
});


test("superseded setup inventory cannot open its old target or reopen a closed setup", async () => {
  const remote = remoteOperations();
  const exact = { ...source(), authenticationClass: "none" as const };
  remote.listRemoteSources.mockResolvedValue({ sources: [exact], nextAfterSourceId: null });
  const delayed = deferred<ConnectionList>();
  const records = connectionList([connectionRecord()]);
  const list = vi.fn().mockResolvedValue(records).mockReturnValueOnce(delayed.promise).mockReturnValueOnce(delayed.promise);
  const [request, setRequest] = createSignal<ConnectionToolsSetupRequest>({ id: 1, sourceId: exact.sourceId, connectionId: CONNECTION_ID });
  const [revision, setRevision] = createSignal(0);
  const host = mount(connectionOperations({ listConnections: list }), remote, true, revision, undefined, undefined, request);
  setRequest({ id: 2, sourceId: "missing-source", connectionId: CONNECTION_ID });
  await vi.waitFor(() => expect(host.textContent).toContain("The requested connection setup is unavailable"));
  delayed.resolve(records);
  await Promise.resolve();
  expect(remote.inspectRemoteClientSelection).not.toHaveBeenCalled();
  setRequest({ id: 3, sourceId: exact.sourceId, connectionId: CONNECTION_ID });
  await waitFor(() => remote.inspectRemoteClientSelection.mock.calls.length === 1);
  ariaButton(host, "Close connection details").click();
  setRevision(1);
  await Promise.resolve();
  expect(host.querySelector('[role="dialog"]')).toBeNull();
  expect(remote.inspectRemoteClientSelection).toHaveBeenCalledOnce();
});
