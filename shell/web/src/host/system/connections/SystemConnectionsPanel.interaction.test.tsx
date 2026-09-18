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
  RemoteToolMutationError,
  type RemoteSource,
  type RemoteToolOperations,
} from "../../../contracts/connections/remoteTools";
import { SystemConnectionsPanel } from "./SystemConnectionsPanel";

const TYPE_ID = "ai.branespace.example.connection.account";
const CONNECTION_ID = `conn_${"1".repeat(32)}`;
const DIGEST = `sha256:${"a".repeat(64)}`;
const disposers: Array<() => void> = [];
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

function mount(
  operations: ConnectionOperations,
  remote?: RemoteToolOperations,
  mcp = false,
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
          refreshRevision={0}
        />
      ),
      host,
    ),
  );
  return host;
}
function fill(host: HTMLElement, label: string, value: string) {
  const element = requiredElement<HTMLInputElement>(
    host,
    `input[aria-label="${label}"]`,
  );
  element.value = value;
  element.dispatchEvent(new Event("input", { bubbles: true }));
}
function choose(host: HTMLElement, label: string, value: string) {
  const element = requiredElement<HTMLSelectElement>(
    host,
    `select[aria-label="${label}"]`,
  );
  element.value = value;
  element.dispatchEvent(new Event("change", { bubbles: true }));
}
function ariaButton(host: HTMLElement, label: string) {
  return requiredElement<HTMLButtonElement>(
    host,
    `button[aria-label="${label}"]`,
  );
}
async function start(host: HTMLElement) {
  await waitFor(() => !button(host, "Add connection").disabled);
  button(host, "Add connection").click();
  choose(host, "Connection service", TYPE_ID);
  button(host, "Next").click();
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
    discoverRemoteCatalog: vi.fn(),
    inspectRemoteCatalogOperation: vi.fn(),
  };
}

describe("Unified Connections", () => {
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
    await waitFor(() => host.querySelectorAll("tbody tr").length === 1);
    expect(host.querySelectorAll("table").length).toBe(1);
    expect(host.textContent).not.toContain("plugin.template");
    expect(host.textContent).not.toContain(CONNECTION_ID);
    ariaButton(host, "Set up Configured account").click();
    expect(
      host.querySelector('dialog[open] [aria-label="OAuth sign-in"]'),
    ).not.toBeNull();
    expect(remote.createRemoteSource).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a create wizard preserves drafts between steps and submits only on Finish, clearing secrets", async () => {
    const mutation = deferred<ConnectionRecord>();
    const createConnection = vi
      .fn<ConnectionOperations["createConnection"]>()
      .mockReturnValue(mutation.promise);
    const host = mount(connectionOperations({ createConnection }));
    await start(host);
    fill(host, "Connection name", "My account");
    fill(host, "Server URL", "https://example.invalid");
    fill(host, "API key", "transient-test-value");
    button(host, "Next").click();
    expect(createConnection).not.toHaveBeenCalled();
    button(host, "Previous").click();
    expect(
      requiredElement<HTMLInputElement>(host, '[aria-label="Connection name"]')
        .value,
    ).toBe("My account");
    button(host, "Next").click();
    button(host, "Finish").click();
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
    expect(host.textContent).not.toContain("transient-test-value");
    mutation.resolve(connectionRecord());
    await waitFor(() => host.querySelector(".connection-editor") === null);
  });

  test("invalid details cannot pass review by jumping to the final step", async () => {
    const createConnection = vi.fn<ConnectionOperations["createConnection"]>();
    const host = mount(connectionOperations({ createConnection }));
    await start(host);
    button(host, "Next").click();
    expect(requiredElement(host, '[role="alert"]').textContent).toContain(
      "API key is required",
    );
    ariaButton(host, "Review").click();
    expect(button(host, "Finish").disabled).toBe(true);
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
    choose(host, "MCP authentication", "oauth_bearer");
    button(host, "Next").click();
    button(host, "Finish").click();
    await waitFor(() => host.textContent?.includes("save result is unknown"));
    expect(button(host, "Finish").disabled).toBe(true);
    expect(remote.createRemoteSource).not.toHaveBeenCalled();
    expect(createConnection).toHaveBeenCalledTimes(1);
  });

  test("OAuth creation sends the selected authentication, saves once, and exposes sign-in without running it", async () => {
    const remote = remoteOperations();
    const operations = connectionOperations({});
    const prepareOAuthSetup = vi.fn();
    const host = mount(
      {
        ...operations,
        prepareOAuthSetup,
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
    choose(host, "MCP authentication", "oauth_bearer");
    expect(host.textContent).toContain("register a public OAuth client");
    button(host, "Next").click();
    button(host, "Finish").click();
    await waitFor(() => remote.createRemoteSource.mock.calls.length === 1);
    expect(remote.createRemoteSource).toHaveBeenCalledWith(
      expect.objectContaining({
        connectionId: CONNECTION_ID,
        authenticationClass: "oauth_bearer",
        endpointSettingField: "endpoint",
      }),
    );
    await waitFor(() => host.textContent?.includes("Not signed in"));
    expect(prepareOAuthSetup).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("an uncertain MCP save reuses its exact request without creating a second connection", async () => {
    const remote = remoteOperations();
    remote.createRemoteSource.mockRejectedValueOnce(
      new RemoteToolMutationError("outcome_unknown"),
    );
    const operations = connectionOperations({});
    const host = mount(operations, remote, true);
    await start(host);
    fill(host, "Server URL", "https://tools.example.test/mcp");
    choose(host, "MCP authentication", "oauth_bearer");
    button(host, "Next").click();
    button(host, "Finish").click();
    await waitFor(() => host.textContent?.includes("Retry MCP setup"));
    button(host, "Retry MCP setup").click();
    await waitFor(() => remote.createRemoteSource.mock.calls.length === 2);
    const first = remote.createRemoteSource.mock.calls[0][0];
    const second = remote.createRemoteSource.mock.calls[1][0];
    expect({ ...first, signal: undefined }).toEqual({
      ...second,
      signal: undefined,
    });
    expect(operations.createConnection).toHaveBeenCalledTimes(1);
  });

  test("edit preserves the service and stored credentials", async () => {
    const operations = connectionOperations({
      listConnections: vi
        .fn()
        .mockResolvedValue(connectionList([connectionRecord()])),
    });
    const host = mount(operations);
    await waitFor(() => host.querySelectorAll("tbody tr").length === 1);
    ariaButton(host, "Edit Configured account").click();
    fill(host, "Connection name", "Renamed account");
    button(host, "Next").click();
    button(host, "Finish").click();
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
    await waitFor(() => host.querySelectorAll("tbody tr").length === 1);
    ariaButton(host, "Delete Configured account").click();
    expect(operations.deleteConnection).not.toHaveBeenCalled();
    button(host, "Delete connection").click();
    await waitFor(() => host.textContent?.includes("Connection deleted."));
    expect(host.querySelectorAll("tbody tr").length).toBe(0);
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
    await waitFor(() => !button(host, "Add connection").disabled);
    expect(remote.listRemoteSources).toHaveBeenCalledWith(
      expect.objectContaining({ afterSourceId: "next" }),
    );
    ariaButton(host, "Edit Configured account").click();
    fill(host, "Connection name", "Renamed tools");
    button(host, "Next").click();
    button(host, "Finish").click();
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
    expect(host.textContent).not.toContain("Configured account");
    expect(button(host, "Add connection").disabled).toBe(true);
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
          properties: { endpoint: { type: "string" } },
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
    (item) => item.textContent?.trim() === text,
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
