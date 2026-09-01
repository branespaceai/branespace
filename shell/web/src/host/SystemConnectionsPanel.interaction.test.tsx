import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import type {
  ConnectionList,
  ConnectionOperations,
  ConnectionRecord,
} from "../contracts/connections";
import { ConnectionMutationError } from "../contracts/connections";
import type { ActivatedSettingsCatalog } from "../contracts/pluginSystem";
import { SystemConnectionsPanel } from "./SystemConnectionsPanel";

const TYPE_ID = "ai.branespace.example.connection.account";
const OTHER_TYPE_ID = "ai.branespace.hidden.connection.account";
const CONNECTION_ID = `conn_${"1".repeat(32)}`;
const OTHER_CONNECTION_ID = `conn_${"2".repeat(32)}`;
const DIGEST = `sha256:${"a".repeat(64)}`;
const disposers: Array<() => void> = [];

describe("System Connections panel", () => {
  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
    vi.restoreAllMocks();
  });

  test("creates only an activated plugin-declared connection and clears transient secret input before completion", async () => {
    const mutation = deferred<ConnectionRecord>();
    const listConnections = vi
      .fn<ConnectionOperations["listConnections"]>()
      .mockResolvedValueOnce(connectionList([]))
      .mockResolvedValueOnce(connectionList([connectionRecord()]));
    const createConnection = vi
      .fn<ConnectionOperations["createConnection"]>()
      .mockReturnValue(mutation.promise);
    const operations = connectionOperations({ listConnections, createConnection });
    const host = mount(operations);

    await waitFor(() => findButton(host, "Add connection")?.disabled === false);
    expect(host.textContent).toContain(
      "Connections let modules use accounts and online services you configure.",
    );
    button(host, "Add connection").click();
    expect(
      host.querySelector("dialog.system-agenda-dialog-layer[open]"),
    ).not.toBeNull();
    const form = requiredElement<HTMLFormElement>(host, ".connection-editor");
    const password = requiredElement<HTMLInputElement>(form, 'input[type="password"]');
    const textarea = requiredElement<HTMLTextAreaElement>(form, "textarea");
    password.value = "transient-test-value";
    password.dispatchEvent(new Event("input", { bubbles: true }));
    textarea.value = '{"endpoint":"https://example.invalid"}';
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));

    await waitFor(() => createConnection.mock.calls.length === 1);
    expect(createConnection).toHaveBeenCalledWith({
      connectionTypeId: TYPE_ID,
      displayName: "Example account",
      settings: { endpoint: "https://example.invalid" },
      secretValues: { api_key: "transient-test-value" },
      explicitSecretRefs: {},
      setDefault: true,
    });
    expect(password.value).toBe("");
    expect(host.textContent).not.toContain("transient-test-value");

    mutation.resolve(connectionRecord());
    await waitFor(() => host.textContent?.includes("Connection created"));
    expect(host.querySelector(".connection-editor")).toBeNull();
    expect(host.textContent).toContain("Configured account");
  });

  test("keeps validation and uncertain connection failures with their dialog", async () => {
    const apiMessage =
      "The connection outcome is unknown. Inspect current state before retrying.";
    const createConnection = vi
      .fn<ConnectionOperations["createConnection"]>()
      .mockRejectedValueOnce(
        new ConnectionMutationError("outcome_unknown", apiMessage),
      );
    const host = mount(connectionOperations({ createConnection }));

    await waitFor(() => findButton(host, "Add connection")?.disabled === false);
    button(host, "Add connection").click();
    const dialog = requiredElement<HTMLDialogElement>(
      host,
      "dialog.system-agenda-dialog-layer[open]",
    );
    const form = requiredElement<HTMLFormElement>(dialog, ".connection-editor");

    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));

    const validationMessage = "API key is required.";
    await waitFor(() => dialog.textContent?.includes(validationMessage));
    const validationAlert = requiredElement<HTMLElement>(dialog, '[role="alert"]');
    expect(validationAlert.textContent).toBe(validationMessage);
    expect(validationAlert.closest("dialog")).toBe(dialog);
    expect(
      Array.from(host.querySelectorAll('[role="alert"]')).filter(
        (candidate) => candidate.textContent === validationMessage,
      ),
    ).toEqual([validationAlert]);
    expect(createConnection).not.toHaveBeenCalled();

    const password = requiredElement<HTMLInputElement>(
      form,
      'input[type="password"]',
    );
    password.value = "transient-test-value";
    password.dispatchEvent(new Event("input", { bubbles: true }));
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));

    await waitFor(() => createConnection.mock.calls.length === 1);
    await waitFor(() => dialog.textContent?.includes(apiMessage));
    const apiAlert = requiredElement<HTMLElement>(dialog, '[role="alert"]');
    expect(apiAlert.textContent).toBe(apiMessage);
    expect(apiAlert.closest("dialog")).toBe(dialog);
    expect(
      Array.from(host.querySelectorAll('[role="alert"]')).filter(
        (candidate) => candidate.textContent === apiMessage,
      ),
    ).toEqual([apiAlert]);
    expect(host.querySelector(".connection-editor")).not.toBeNull();

    requiredElement<HTMLButtonElement>(
      dialog,
      '[aria-label="Close connection editor"]',
    ).click();
    await waitFor(
      () => host.querySelector("dialog.system-agenda-dialog-layer[open]") === null,
    );
    const pageAlert = Array.from(
      host.querySelectorAll<HTMLElement>('[role="alert"]'),
    ).find((candidate) => candidate.textContent === apiMessage);
    expect(pageAlert).not.toBeUndefined();
    expect(pageAlert?.closest("dialog")).toBeNull();
    expect(createConnection).toHaveBeenCalledTimes(1);
  });

  test("filters undeclared records and reuses update, default, disable, and confirmed-delete operations", async () => {
    const declared = connectionRecord();
    const undeclared = connectionRecord({
      connectionId: OTHER_CONNECTION_ID,
      connectionTypeId: OTHER_TYPE_ID,
      displayName: "Must stay hidden",
    });
    const updateConnection = vi
      .fn<ConnectionOperations["updateConnection"]>()
      .mockResolvedValue(declared);
    const setDefaultConnection = vi
      .fn<ConnectionOperations["setDefaultConnection"]>()
      .mockResolvedValue({
        connectionTypeId: TYPE_ID,
        connectionId: CONNECTION_ID,
        setAt: "2026-08-31T10:00:00Z",
      });
    const disableConnection = vi
      .fn<ConnectionOperations["disableConnection"]>()
      .mockResolvedValue({ ...declared, status: "disabled" });
    const deleteConnection = vi
      .fn<ConnectionOperations["deleteConnection"]>()
      .mockResolvedValue({ ...declared, status: "deleted" });
    const listConnections = vi
      .fn<ConnectionOperations["listConnections"]>()
      .mockResolvedValue(connectionList([declared, undeclared]));
    const operations = connectionOperations({
      listConnections,
      updateConnection,
      setDefaultConnection,
      disableConnection,
      deleteConnection,
    });
    const host = mount(operations);

    await waitFor(() => host.textContent?.includes("Configured account"));
    expect(host.querySelector(".system-inventory__table")).not.toBeNull();
    expect(host.textContent).toContain("Connection type");
    expect(host.textContent).not.toContain("Must stay hidden");

    button(host, "Details").click();
    expect(host.textContent).toContain("Secret values are never shown here.");
    expect(host.textContent).toContain("Last updated");
    expect(host.textContent).toContain("Declaring module");
    requiredElement<HTMLButtonElement>(
      host,
      '[aria-label="Close connection details"]',
    ).click();
    await waitFor(() => host.querySelector(".system-agenda-dialog-layer") === null);

    button(host, "Edit").click();
    const form = requiredElement<HTMLFormElement>(host, ".connection-editor");
    expect(form.querySelector('input[type="password"]')).toBeNull();
    const reference = requiredElement<HTMLInputElement>(
      form,
      '.connection-secret-requirement input[type="text"]',
    );
    reference.value = "connection:example_api_key_v2";
    reference.dispatchEvent(new Event("input", { bubbles: true }));
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await waitFor(() => updateConnection.mock.calls.length === 1);
    expect(updateConnection).toHaveBeenCalledWith({
      connectionId: CONNECTION_ID,
      displayName: "Configured account",
      settings: { endpoint: "https://example.invalid" },
      secretRefs: { api_key: "connection:example_api_key_v2" },
    });

    await waitFor(() => findButton(host, "Set default"));
    button(host, "Set default").click();
    await waitFor(() => setDefaultConnection.mock.calls.length === 1);
    expect(setDefaultConnection).toHaveBeenCalledWith({
      connectionTypeId: TYPE_ID,
      connectionId: CONNECTION_ID,
    });

    await waitFor(() => findButton(host, "Disable"));
    button(host, "Disable").click();
    await waitFor(() => disableConnection.mock.calls.length === 1);
    expect(disableConnection).toHaveBeenCalledWith({ connectionId: CONNECTION_ID });

    await waitFor(() => findButton(host, "Delete"));
    button(host, "Delete").click();
    expect(deleteConnection).not.toHaveBeenCalled();
    button(host, "Delete permanently").click();
    await waitFor(() => deleteConnection.mock.calls.length === 1);
    expect(deleteConnection).toHaveBeenCalledWith({ connectionId: CONNECTION_ID });
  });

  test.each([
    { catalogLoading: true, catalogError: undefined },
    { catalogLoading: false, catalogError: "Connection catalog unavailable." },
  ])(
    "does not open a stale connection declaration while catalog state is unavailable",
    async (state) => {
      const host = mount(connectionOperations({}), state);
      await waitFor(() => host.textContent?.includes("Connections"));

      const select = requiredElement<HTMLSelectElement>(
        host,
        '[aria-label="Connection type to add"]',
      );
      expect(select.disabled).toBe(true);
      expect(button(host, "Add connection").disabled).toBe(true);
      button(host, "Add connection").click();
      expect(host.querySelector(".connection-editor")).toBeNull();
    },
  );
});

function mount(
  operations: ConnectionOperations,
  options: {
    readonly catalogLoading?: boolean;
    readonly catalogError?: string | undefined;
  } = {},
): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <SystemConnectionsPanel
          authorityAvailable
          operations={operations}
          catalog={catalog()}
          catalogError={options.catalogError}
          catalogLoading={options.catalogLoading ?? false}
          refreshRevision={0}
        />
      ),
      host,
    ),
  );
  return host;
}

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

function connectionList(connections: readonly ConnectionRecord[]): ConnectionList {
  return {
    schemaVersion: 1,
    returnedCount: connections.length,
    defaultCount: connections.some((item) => item.connectionTypeId === TYPE_ID) ? 1 : 0,
    connections,
    defaults: connections.some((item) => item.connectionTypeId === TYPE_ID)
      ? [{ connectionTypeId: TYPE_ID, connectionId: null, available: false, reason: "no default connection" }]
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
    disableConnection: vi.fn().mockResolvedValue(connectionRecord({ status: "disabled" })),
    deleteConnection: vi.fn().mockResolvedValue(connectionRecord({ status: "deleted" })),
    ...overrides,
  };
}

function button(root: ParentNode, text: string): HTMLButtonElement {
  const found = findButton(root, text);
  if (found === undefined) throw new Error(`Missing button: ${text}`);
  return found;
}

function findButton(root: ParentNode, text: string): HTMLButtonElement | undefined {
  return Array.from(root.querySelectorAll<HTMLButtonElement>("button")).find(
    (item) => item.textContent?.trim() === text,
  );
}

function requiredElement<T extends Element>(root: ParentNode, selector: string): T {
  const found = root.querySelector<T>(selector);
  if (found === null) throw new Error(`Missing element: ${selector}`);
  return found;
}

async function waitFor(predicate: () => unknown, timeoutMs = 1_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error("Timed out waiting for UI state.");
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
