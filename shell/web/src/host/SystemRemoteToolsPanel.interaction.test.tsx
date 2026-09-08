import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { ConnectionMutationError, type ConnectionOperations, type ConnectionRecord } from "../contracts/connections";
import type { ActivatedPluginConnectionType } from "../contracts/pluginSystem";
import {
  RemoteToolMutationError, type RemoteCatalogAccess, type RemoteCatalogOperation,
  type RemoteClientSelection, type RemoteSource, type RemoteTarget, type RemoteToolOperations,
} from "../contracts/remoteTools";
import { RemoteSourceEditor } from "./RemoteSourceEditor";
import { RemoteToolSetup } from "./RemoteToolSetup";
import { SystemRemoteToolsPanel } from "./SystemRemoteToolsPanel";

const CONNECTION = `conn_${"a".repeat(32)}`;
const OTHER_CONNECTION = `conn_${"b".repeat(32)}`;
const SOURCE = "22222222-2222-4222-8222-222222222222";
const OPTION = "33333333-3333-4333-8333-333333333333";
const SNAPSHOT = "44444444-4444-4444-8444-444444444444";
const REQUIREMENT = "55555555-5555-4555-8555-555555555555";
const OPERATION = "66666666-6666-4666-8666-666666666666";
const DISPOSERS: (() => void)[] = [];

afterEach(() => { DISPOSERS.splice(0).forEach((dispose) => dispose()); document.body.replaceChildren(); vi.useRealTimers(); vi.restoreAllMocks(); });

describe("MCP Settings interactions", () => {
  test("displays the credential-recipient disclosure and passes only the displayed review on explicit acceptance", async () => {
    const operations = remoteOperations(true);
    const recipient = {
      schema_id: "agent.tool.static_mcp_recipient_review.v1" as const, schema_version: 1 as const,
      authority_requirement_id: REQUIREMENT, acceptance_digest: `sha256:${"a".repeat(64)}`,
      canonical_request_digest: `sha256:${"b".repeat(64)}`, trusted_rendering_digest: `sha256:${"c".repeat(64)}`,
      fingerprint: "c".repeat(16), issued_at: new Date(Date.now() - 1000).toISOString(),
      expires_at: new Date(Date.now() + 59000).toISOString(), rendering: '{"endpoint": "https://tools.example.test/mcp", "disclosure": "Synthetic exact review"}',
    };
    operations.reviewRemoteCatalogAccess.mockImplementation(async (scope) => ({
      ...scope, requirementId: REQUIREMENT, clientId: "fixture.gateway", endpoint: "https://tools.example.test/mcp",
      authenticationClass: "static_bearer", recipientReview: recipient, selectionRevision: 1, grantRevision: null,
      grantStatus: "missing", callerPluginId: "ai.branespace.core.remote_tool_catalog_caller", capabilityName: "mcp.catalog.read",
      riskClass: "high", authorityScopeDigest: `sha256:${"d".repeat(64)}`, providerId: "fixture.catalog",
      providerPluginId: "fixture.provider", networkPolicyClass: "strict", dataEgressClass: "remote", expiresInSeconds: 60,
    }));
    const host = mountSetup(operations, customSource({ authenticationClass: "static_bearer" }));
    await reviewActive(host);
    expect(host.textContent).toContain("Response scans cannot guarantee confidentiality");
    expect(host.querySelector("pre")?.textContent).toBe(recipient.rendering);
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    button(host, "Trust recipient and allow catalog access").click();
    await vi.waitFor(() => expect(operations.authorizeRemoteCatalog).toHaveBeenCalledTimes(1));
    expect(operations.authorizeRemoteCatalog.mock.calls[0]?.[0].recipientReview).toBe(recipient);
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("requires explicit connection, gateway, access and discovery choices", async () => {
    const operations = remoteOperations();
    const host = mountSetup(operations, pluginSource());
    expect(select(host, "MCP connection").value).toBe("");
    expect(operations.listRemoteClientOptions).not.toHaveBeenCalled();
    change(select(host, "MCP connection"), CONNECTION);
    await vi.waitFor(() => expect(select(host, "MCP gateway").options.length).toBe(2));
    expect(select(host, "MCP gateway").value).toBe("");
    expect(button(host, "Save gateway").disabled).toBe(true);
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
    change(select(host, "MCP gateway"), OPTION);
    button(host, "Save gateway").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Gateway choice saved"));
    expect(operations.saveRemoteClientSelection).toHaveBeenCalledWith(expect.objectContaining({
      sourceId: "fixture.tools", connectionId: CONNECTION, snapshotId: SNAPSHOT, optionId: OPTION, expectedRevision: 0,
    }));
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
    button(host, "Review catalog access").click();
    await vi.waitFor(() => expect(host.textContent).toContain("https://tools.example.test/mcp"));
    expect(host.textContent).toContain("high");
    button(host, "Allow catalog access").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Access request recorded"));
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
    button(host, "Review catalog access").click();
    await vi.waitFor(() => expect(button(host, "Discover tools").disabled).toBe(false));
    button(host, "Discover tools").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Catalog discovered"));
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledWith(expect.objectContaining({ requirementId: REQUIREMENT, expectedGrantRevision: 1, expectedSelectionRevision: 1 }));
    button(host, "Refresh saved state").click();
    await vi.waitFor(() => expect(operations.inspectLatestRemoteCatalog).toHaveBeenCalledTimes(2));
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
  });

  test("an unknown discovery stops new actions and an explicit retry keeps its key", async () => {
    const operations = remoteOperations(true);
    operations.discoverRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("outcome_unknown"))
      .mockResolvedValueOnce(catalog({ sourceId: SOURCE, connectionId: CONNECTION }, { status: "dispatch_started", duplicate: true, catalogAvailable: false, expiresAtEpochMs: null }));
    const host = mountSetup(operations);
    await reviewActive(host);
    button(host, "Discover tools").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Request result unknown"));
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
    button(host, "Refresh saved state").click();
    await vi.waitFor(() => expect(operations.inspectLatestRemoteCatalog).toHaveBeenCalledTimes(2));
    expect(button(host, "Review catalog access").disabled).toBe(true);
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(button(host, "Retry same request").disabled).toBe(false));
    button(host, "Retry same request").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Discovery is unresolved"));
    const first = operations.discoverRemoteCatalog.mock.calls[0]?.[0];
    const second = operations.discoverRemoteCatalog.mock.calls[1]?.[0];
    expect(second).toMatchObject({ idempotencyKey: first?.idempotencyKey, requirementId: first?.requirementId, expectedGrantRevision: first?.expectedGrantRevision });
    await reviewActive(host);
    expect(button(host, "Discover tools").disabled).toBe(true);
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(2);
  });

  test("page recovery shows durable completion without claiming live catalog availability", async () => {
    const operations = remoteOperations(true);
    operations.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION,
      operation: catalog({ sourceId: SOURCE, connectionId: CONNECTION }, { catalogAvailable: false }) });
    const host = mountSetup(operations);
    await vi.waitFor(() => expect(host.textContent).toContain("live contents are unavailable"));
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("ignores a previous connection's late options and mutation response", async () => {
    const operations = remoteOperations();
    let finish: ((value: Awaited<ReturnType<RemoteToolOperations["saveRemoteClientSelection"]>>) => void) | undefined;
    operations.saveRemoteClientSelection.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const [records, setRecords] = createSignal([connection()]);
    const host = mount(() => <RemoteToolSetup source={customSource()} connections={records()} operations={operations} refreshRevision={0} />);
    await vi.waitFor(() => expect(select(host, "MCP gateway").disabled).toBe(false));
    change(select(host, "MCP gateway"), OPTION);
    button(host, "Save gateway").click();
    await vi.waitFor(() => expect(operations.saveRemoteClientSelection).toHaveBeenCalledTimes(1));
    setRecords([connection({ status: "disabled", updatedAt: "2026-09-07T10:01:00Z" })]);
    finish?.({ selection: chosen({ sourceId: SOURCE, connectionId: CONNECTION }, true), duplicate: false });
    await vi.waitFor(() => expect(host.textContent).toContain("Saved connection unavailable"));
    expect(host.textContent).not.toContain("Gateway choice saved");
    expect(button(host, "Review catalog access").disabled).toBe(true);

    let resolveOptions!: (value: Awaited<ReturnType<RemoteToolOperations["listRemoteClientOptions"]>>) => void;
    const deferred = new Promise<Awaited<ReturnType<RemoteToolOperations["listRemoteClientOptions"]>>>((resolve) => { resolveOptions = resolve; });
    operations.listRemoteClientOptions.mockReturnValueOnce(deferred);
    const otherHost = mountSetup(operations, pluginSource(), [connection(), connection({ connectionId: OTHER_CONNECTION, displayName: "Second account" })]);
    change(select(otherHost, "MCP connection"), CONNECTION);
    change(select(otherHost, "MCP connection"), OTHER_CONNECTION);
    await vi.waitFor(() => expect(select(otherHost, "MCP gateway").disabled).toBe(false));
    resolveOptions({ ...clientOptions({ sourceId: "fixture.tools", connectionId: CONNECTION }), options: [{ optionId: OPTION, clientId: "old.gateway", publicName: "Old gateway", providerPluginId: "fixture.provider" }] });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(otherHost.textContent).not.toContain("Old gateway");
  });

  test("expired reviews disable authority actions without refreshing or dispatching", async () => {
    vi.useFakeTimers();
    const operations = remoteOperations(true);
    const host = mountSetup(operations);
    await vi.advanceTimersByTimeAsync(0);
    button(host, "Review catalog access").click();
    await vi.advanceTimersByTimeAsync(0);
    expect(button(host, "Discover tools").disabled).toBe(false);
    await vi.advanceTimersByTimeAsync(61_000);
    expect(button(host, "Discover tools").disabled).toBe(true);
    expect(host.textContent).toContain("This review expired");
    expect(operations.reviewRemoteCatalogAccess).toHaveBeenCalledTimes(1);
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("creates a vault-backed connection before its closed source intent", async () => {
    const operations = remoteOperations();
    const connections = connectionOperations();
    const saved = vi.fn();
    const host = mount(() => <RemoteSourceEditor templates={[pluginSource({ authenticationClass: "static_bearer" })]}
      declarations={[declaration(true)]} connections={[]} operations={operations} connectionOperations={connections}
      onSaved={saved} onConnectionsChanged={vi.fn()} onClose={vi.fn()} />);
    input(host, "MCP source name", "My tools");
    change(select(host, "MCP connection type"), "fixture.tools");
    input(host, "MCP server URL", "https://tools.example.test/mcp");
    input(host, "Bearer token", "disposable-fixture-credential");
    button(host, "Save MCP source").click();
    await vi.waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
    expect(connections.createConnection).toHaveBeenCalledWith(expect.objectContaining({
      displayName: "My tools", connectionTypeId: "fixture.mcp", settings: { endpoint: "https://tools.example.test/mcp" },
      secretValues: { bearer_token: "disposable-fixture-credential" }, explicitSecretRefs: {}, setDefault: false,
    }));
    expect(operations.createRemoteSource).toHaveBeenCalledWith(expect.objectContaining({ connectionId: CONNECTION, publicName: "My tools",
      endpointSettingField: "endpoint", authenticationClass: "static_bearer" }));
    expect(connections.createConnection.mock.invocationCallOrder[0]).toBeLessThan(operations.createRemoteSource.mock.invocationCallOrder[0]);
    expect(JSON.stringify(operations.createRemoteSource.mock.calls)).not.toContain("disposable-fixture-credential");
    expect(host.textContent).not.toContain("disposable-fixture-credential");
    expect(host.querySelector<HTMLInputElement>('input[aria-label="Bearer token"]')?.value ?? "").toBe("");
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("uncertain connection onboarding prevents source creation and requires an explicit saved connection", async () => {
    const operations = remoteOperations();
    const connections = connectionOperations();
    connections.createConnection.mockRejectedValueOnce(new ConnectionMutationError("outcome_unknown", "sensitive-fixture"));
    const [records, setRecords] = createSignal<readonly ConnectionRecord[]>([]);
    const refresh = vi.fn(() => setRecords([connection()]));
    const host = mount(() => <RemoteSourceEditor templates={[pluginSource()]} declarations={[declaration()]} connections={records()}
      operations={operations} connectionOperations={connections} onSaved={vi.fn()} onConnectionsChanged={refresh} onClose={vi.fn()} />);
    input(host, "MCP source name", "My tools");
    change(select(host, "MCP connection type"), "fixture.tools");
    input(host, "MCP server URL", "https://tools.example.test/mcp");
    button(host, "Save MCP source").click();
    await vi.waitFor(() => expect(host.textContent).toContain("connection result is unknown"));
    expect(operations.createRemoteSource).not.toHaveBeenCalled();
    expect(host.textContent).not.toContain("sensitive-fixture");
    button(host, "Refresh saved connections").click();
    expect(select(host, "Saved MCP connection").value).toBe("");
    expect(operations.createRemoteSource).not.toHaveBeenCalled();
    change(select(host, "Saved MCP connection"), CONNECTION);
    button(host, "Save MCP source").click();
    await vi.waitFor(() => expect(operations.createRemoteSource).toHaveBeenCalledTimes(1));
    expect(connections.createConnection).toHaveBeenCalledTimes(1);
  });

  test("an uncertain source save retains the exact command and never onboards again", async () => {
    const operations = remoteOperations();
    operations.createRemoteSource.mockRejectedValueOnce(new RemoteToolMutationError("outcome_unknown"));
    const connections = connectionOperations();
    const saved = vi.fn();
    const [types, setTypes] = createSignal([declaration()]);
    const host = mount(() => <RemoteSourceEditor templates={[pluginSource()]} declarations={types()} connections={[connection()]}
      operations={operations} connectionOperations={connections} onSaved={saved} onConnectionsChanged={vi.fn()} onClose={vi.fn()} />);
    input(host, "MCP source name", "My tools");
    change(select(host, "MCP connection type"), "fixture.tools");
    input(host, "MCP server URL", "https://tools.example.test/mcp");
    button(host, "Save MCP source").click();
    await vi.waitFor(() => expect(host.textContent).toContain("source result is unknown"));
    expect(operations.createRemoteSource).toHaveBeenCalledTimes(1);
    setTypes([]);
    button(host, "Retry same source request").click();
    await vi.waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
    const first = operations.createRemoteSource.mock.calls[0]?.[0];
    const second = operations.createRemoteSource.mock.calls[1]?.[0];
    expect(second).toMatchObject({ connectionId: first?.connectionId, publicName: first?.publicName, idempotencyKey: first?.idempotencyKey });
    expect(connections.createConnection).toHaveBeenCalledTimes(1);
  });

  test("keeps a newly saved source inspectable even when it is outside the current page", async () => {
    const operations = remoteOperations();
    operations.listRemoteSources.mockResolvedValue({ sources: [pluginSource()], limit: 50, returnedCount: 1, nextAfterSourceId: null });
    const host = mount(() => <SystemRemoteToolsPanel operations={operations} connectionOperations={connectionOperations()}
      connections={[connection()]} declarations={[declaration()]} refreshRevision={0} onConnectionsChanged={vi.fn()} />);
    await vi.waitFor(() => expect(button(host, "Add MCP server").disabled).toBe(false));
    button(host, "Add MCP server").click();
    input(host, "MCP source name", "My tools");
    change(select(host, "MCP connection type"), "fixture.tools");
    input(host, "MCP server URL", "https://tools.example.test/mcp");
    button(host, "Save MCP source").click();
    await vi.waitFor(() => expect(operations.inspectRemoteSource).toHaveBeenCalledWith(expect.objectContaining({ sourceId: SOURCE })));
    await vi.waitFor(() => expect(select(host, "MCP gateway").disabled).toBe(false));
    expect(operations.createRemoteSource).toHaveBeenCalledTimes(1);
    expect(host.querySelector('[aria-label="MCP setup for Fixture tools"]')).not.toBeNull();
  });

  test("source inventory presents intent and confirms permanent transitions before dispatch", async () => {
    const operations = remoteOperations();
    const host = mount(() => <SystemRemoteToolsPanel operations={operations} connectionOperations={connectionOperations()}
      connections={[connection()]} declarations={[declaration()]} refreshRevision={0} onConnectionsChanged={vi.fn()} />);
    await vi.waitFor(() => expect(host.textContent).toContain("Fixture tools"));
    expect(host.textContent).toContain("Saved");
    expect(host.textContent).not.toContain("Ready");
    expect(operations.listRemoteClientOptions).not.toHaveBeenCalled();
    button(host, "Disable source").click();
    expect(host.textContent).toContain("Disabling a source is permanent");
    expect(operations.disableRemoteSource).not.toHaveBeenCalled();
    button(host, "Confirm disable").click();
    await vi.waitFor(() => expect(operations.disableRemoteSource).toHaveBeenCalledTimes(1));
    expect(operations.disableRemoteSource).toHaveBeenCalledWith(expect.objectContaining({ sourceId: SOURCE, expectedRevision: 1 }));
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });
});

function mount(children: () => ReturnType<typeof RemoteToolSetup>) {
  const host = document.createElement("div"); document.body.append(host);
  DISPOSERS.push(render(children, host)); return host;
}
function mountSetup(operations: RemoteToolOperations, source = customSource(), connections = [connection()]) {
  return mount(() => <RemoteToolSetup source={source} operations={operations} connections={connections} refreshRevision={0} />);
}
function button(host: HTMLElement, label: string): HTMLButtonElement {
  const found = Array.from(host.querySelectorAll("button")).find((item) => item.textContent?.trim() === label);
  if (found === undefined) throw new Error(`Button not found: ${label}`); return found;
}
function select(host: HTMLElement, label: string): HTMLSelectElement {
  const found = host.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`);
  if (found === null) throw new Error(`Select not found: ${label}`); return found;
}
function change(element: HTMLSelectElement, value: string) { element.value = value; element.dispatchEvent(new Event("change", { bubbles: true })); }
function input(host: HTMLElement, label: string, value: string) {
  const element = host.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
  element.value = value; element.dispatchEvent(new Event("input", { bubbles: true }));
}
async function reviewActive(host: HTMLElement) {
  await vi.waitFor(() => expect(button(host, "Review catalog access").disabled).toBe(false));
  button(host, "Review catalog access").click();
  await vi.waitFor(() => expect(host.textContent).toContain("https://tools.example.test/mcp"));
}
function customSource(overrides: Partial<RemoteSource> = {}): RemoteSource {
  return { sourceId: SOURCE, originClass: "custom_brane", publicName: "Fixture tools", state: "active", revision: 1,
    connectionTypeId: "fixture.mcp", endpointSettingField: "endpoint", authenticationClass: "none", connectionId: CONNECTION, ownerPluginId: null, ...overrides };
}
function pluginSource(overrides: Partial<RemoteSource> = {}): RemoteSource {
  return customSource({ sourceId: "fixture.tools", originClass: "plugin_facet", revision: null, connectionId: null, ownerPluginId: "fixture.connection", state: "declared", ...overrides });
}
function connection(overrides: Partial<ConnectionRecord> = {}): ConnectionRecord {
  return { connectionId: CONNECTION, displayName: "Fixture account", connectionTypeId: "fixture.mcp", declaringPluginId: "fixture.connection",
    connectionTypeDigest: `sha256:${"a".repeat(64)}`, status: "active", settings: { endpoint: "https://tools.example.test/mcp" }, secretRefs: {},
    createdAt: "2026-09-07T10:00:00Z", updatedAt: "2026-09-07T10:00:00Z", disabledAt: null, deletedAt: null, ...overrides };
}
function declaration(bearer = false): ActivatedPluginConnectionType {
  return { pluginId: "fixture.connection", connectionTypeId: "fixture.mcp", displayName: "MCP connection", aliases: [],
    settingsSchema: { type: "object", required: ["endpoint"], properties: { endpoint: { type: "string" } } },
    secretRequirements: bearer ? [{ name: "bearer_token", displayName: "Bearer token", kind: "bearer_token", required: true }] : [],
    advertisedRoles: ["agent.tool.remote_source"], defaultRecommended: false, digest: `sha256:${"a".repeat(64)}` };
}
function chosen(scope: RemoteTarget, selected: boolean): RemoteClientSelection {
  return { ...scope, selectionId: selected ? OPTION : null, revision: selected ? 1 : 0, state: selected ? "selected" : "unselected",
    clientId: selected ? "fixture.gateway" : null, providerPluginId: selected ? "fixture.provider" : null };
}
function clientOptions(scope: RemoteTarget, selected = false) {
  return { ...scope, snapshotId: SNAPSHOT, sourcePublicName: "Fixture tools", authenticationClass: "none" as const, selectionRevision: selected ? 1 : 0,
    expiresInSeconds: 60, options: [{ optionId: OPTION, clientId: "fixture.gateway", publicName: "Fixture gateway", providerPluginId: "fixture.provider" }] };
}
function catalog(scope: RemoteTarget, overrides: Partial<RemoteCatalogOperation> = {}): RemoteCatalogOperation {
  return { ...scope, operationId: OPERATION, status: "observed", dispatchStatus: "started", diagnosticCode: null,
    expiresAtEpochMs: Date.now() + 300_000, duplicate: false, catalogAvailable: true, ...overrides };
}
function remoteOperations(initiallySelected = false) {
  let selected = initiallySelected;
  let grant = initiallySelected;
  let latest: RemoteCatalogOperation | null = null;
  return {
    listRemoteSources: vi.fn<RemoteToolOperations["listRemoteSources"]>().mockResolvedValue({ sources: [customSource()], limit: 50, returnedCount: 1, nextAfterSourceId: null }),
    inspectRemoteSource: vi.fn<RemoteToolOperations["inspectRemoteSource"]>().mockResolvedValue(customSource()),
    createRemoteSource: vi.fn<RemoteToolOperations["createRemoteSource"]>().mockResolvedValue({ source: customSource(), duplicate: false }),
    updateRemoteSource: vi.fn<RemoteToolOperations["updateRemoteSource"]>().mockResolvedValue({ source: customSource(), duplicate: false }),
    disableRemoteSource: vi.fn<RemoteToolOperations["disableRemoteSource"]>().mockResolvedValue({ source: customSource({ state: "disabled", revision: 2 }), duplicate: false }),
    deleteRemoteSource: vi.fn<RemoteToolOperations["deleteRemoteSource"]>().mockResolvedValue({ source: customSource({ state: "deleted", revision: 2 }), duplicate: false }),
    listRemoteClientOptions: vi.fn<RemoteToolOperations["listRemoteClientOptions"]>().mockImplementation(async (scope) => clientOptions(scope, selected)),
    inspectRemoteClientSelection: vi.fn<RemoteToolOperations["inspectRemoteClientSelection"]>().mockImplementation(async (scope) => chosen(scope, selected)),
    saveRemoteClientSelection: vi.fn<RemoteToolOperations["saveRemoteClientSelection"]>().mockImplementation(async (scope) => { selected = true; return { selection: chosen(scope, true), duplicate: false }; }),
    clearRemoteClientSelection: vi.fn<RemoteToolOperations["clearRemoteClientSelection"]>(),
    reviewRemoteCatalogAccess: vi.fn<RemoteToolOperations["reviewRemoteCatalogAccess"]>().mockImplementation(async (scope): Promise<RemoteCatalogAccess> => ({
      ...scope, requirementId: REQUIREMENT, clientId: "fixture.gateway", endpoint: "https://tools.example.test/mcp", authenticationClass: "none", selectionRevision: 1,
      grantRevision: grant ? 1 : null, grantStatus: grant ? "active" : "missing", callerPluginId: "ai.branespace.core.remote_tool_catalog_caller",
      capabilityName: "mcp.catalog.read", riskClass: "high", authorityScopeDigest: `sha256:${"a".repeat(64)}`, providerId: "fixture.catalog", providerPluginId: "fixture.provider",
      networkPolicyClass: "public_only", dataEgressClass: "catalog_only", expiresInSeconds: 60,
    })),
    authorizeRemoteCatalog: vi.fn<RemoteToolOperations["authorizeRemoteCatalog"]>().mockImplementation(async (scope) => { grant = true; return { ...scope, action: "authorize", duplicate: false }; }),
    revokeRemoteCatalog: vi.fn<RemoteToolOperations["revokeRemoteCatalog"]>(),
    discoverRemoteCatalog: vi.fn<RemoteToolOperations["discoverRemoteCatalog"]>().mockImplementation(async (scope) => { latest = catalog(scope); return latest; }),
    inspectLatestRemoteCatalog: vi.fn<RemoteToolOperations["inspectLatestRemoteCatalog"]>().mockImplementation(async (scope) => ({ ...scope, operation: latest })),
    inspectRemoteCatalogOperation: vi.fn<RemoteToolOperations["inspectRemoteCatalogOperation"]>(),
  };
}
function connectionOperations() {
  return { listConnections: vi.fn<ConnectionOperations["listConnections"]>(), createConnection: vi.fn<ConnectionOperations["createConnection"]>().mockResolvedValue(connection()),
    updateConnection: vi.fn<ConnectionOperations["updateConnection"]>(), setDefaultConnection: vi.fn<ConnectionOperations["setDefaultConnection"]>(),
    disableConnection: vi.fn<ConnectionOperations["disableConnection"]>(), deleteConnection: vi.fn<ConnectionOperations["deleteConnection"]>() };
}
