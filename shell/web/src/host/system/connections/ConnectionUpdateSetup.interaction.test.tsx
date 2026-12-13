import { createSignal } from "solid-js";
import { chooseConnectionOption } from "../../../../test-support/connectionControls";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { ConnectionMutationError, type ConnectionList, type ConnectionOperations, type ConnectionRecord } from "../../../contracts/connections/connections";
import type { ActivatedSettingsCatalog } from "../../../contracts/plugins/pluginSystem";
import { SystemConnectionsPanel, type ConnectionReviewRequest } from "./SystemConnectionsPanel";

const account: ConnectionRecord = {
  connectionId: `conn_${"1".repeat(32)}`, connectionTypeId: "example.model.account", declaringPluginId: "example.model",
  displayName: "Saved model account", connectionTypeDigest: `sha256:${"a".repeat(64)}`, status: "active",
  settings: {}, secretRefs: { api_key: "connection:fixture-key" }, createdAt: "2026-10-01T12:00:00Z", updatedAt: "2026-10-01T12:00:00Z",
  disabledAt: null, deletedAt: null,
};
const declaration: ActivatedSettingsCatalog = { activatedPluginCount: 1, settingsSchemaCount: 0, connectionTypeCount: 1,
  lifecycleError: null, activationError: null, schemas: [], connectionTypes: [{
  connectionTypeId: account.connectionTypeId, pluginId: account.declaringPluginId, displayName: "Model service", aliases: [],
  settingsSchema: { type: "object", additionalProperties: false, required: [],
    properties: { budget: { type: "integer", minimum: 1, maximum: 32, default: 8, title: "Search action budget" },
      reasoning_effort: { type: "string", enum: ["default", "high"], default: "default", title: "Reasoning effort" } } },
  secretRequirements: [{ name: "api_key", kind: "api_key", required: true, displayName: "API key" }],
  advertisedRoles: [], defaultRecommended: true, digest: `sha256:${"b".repeat(64)}`,
}] };
const request: ConnectionReviewRequest = { id: 1, connectionId: account.connectionId, connectionTypeId: account.connectionTypeId };
const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); });
function records(values = [account]): ConnectionList {
  return { schemaVersion: 1, returnedCount: values.length, defaultCount: 0, connections: values, defaults: [] };
}
function fixture(options: { records?: ConnectionRecord[]; request?: () => ConnectionReviewRequest | undefined;
  list?: () => Promise<ConnectionList>; authority?: () => boolean; catalog?: () => ActivatedSettingsCatalog | undefined } = {}) {
  const operations = {
    listConnections: vi.fn(options.list ?? (async () => records(options.records))),
    updateConnection: vi.fn<ConnectionOperations["updateConnection"]>().mockResolvedValue({ ...account, connectionTypeDigest: declaration.connectionTypes[0]!.digest }),
    createConnection: vi.fn(), setDefaultConnection: vi.fn(), disableConnection: vi.fn(), deleteConnection: vi.fn(),
  };
  const onReviewClose = vi.fn();
  const [revision, setRevision] = createSignal(0);
  const catalog = options.catalog ?? (() => declaration);
  const review = options.request ?? (() => request);
  disposers.push(render(() => <SystemConnectionsPanel authorityAvailable={options.authority?.() ?? true} operations={operations}
    catalog={catalog()} catalogError={undefined} catalogLoading={false} refreshRevision={revision()}
    reviewRequest={review()} onReviewClose={onReviewClose} />, document.body));
  return { operations, onReviewClose, setRevision };
}
function button(label: string): HTMLButtonElement {
  const value = [...document.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent?.trim() === label);
  expect(value, label).toBeTruthy(); return value!;
}
async function editor() { await vi.waitFor(() => expect(document.querySelector(".connection-editor")).not.toBeNull()); }
function save() { button("Save and continue").click(); }

test("reviews and saves a new plugin choice in one step", async () => {
  const { operations, onReviewClose } = fixture(); await editor();
  expect(document.querySelector('[aria-label="Reasoning effort"]')?.textContent).toContain("Use default");
  expect(document.body.textContent).not.toContain("Next: Review");
  await chooseConnectionOption(document.body, "Reasoning effort", "high");
  expect(operations.updateConnection).not.toHaveBeenCalled();
  save(); await vi.waitFor(() => expect(onReviewClose).toHaveBeenCalledOnce());
  expect(operations.updateConnection).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    connectionId: account.connectionId, settings: { reasoning_effort: "high" }, secretRefs: account.secretRefs,
  }));
});

test("updated connection opens its existing editor and returns only after an explicit save", async () => {
  const { operations, onReviewClose, setRevision } = fixture(); await editor();
  expect(document.querySelector<HTMLInputElement>('[aria-label="Connection name"]')?.value).toBe(account.displayName);
  expect(document.body.textContent).toContain("Search action budget");
  expect(document.body.textContent).toContain("API key: Saved credential reference retained. You do not need to enter it again.");
  expect(document.querySelector('input[type="password"]')).toBeNull();
  expect(document.body.textContent).not.toContain("Saved in the local vault");
  expect(operations.updateConnection).not.toHaveBeenCalled();
  expect(onReviewClose).not.toHaveBeenCalled();
  setRevision(1); await Promise.resolve();
  expect(operations.listConnections).toHaveBeenCalledOnce();
  save(); await vi.waitFor(() => expect(onReviewClose).toHaveBeenCalledOnce());
  expect(operations.updateConnection).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    connectionId: account.connectionId, displayName: account.displayName, settings: {}, secretRefs: account.secretRefs,
  }));
  expect(operations.createConnection).not.toHaveBeenCalled();
  expect(operations.setDefaultConnection).not.toHaveBeenCalled();
});

test.each(["replacement", "temporarily unavailable"])("catalog %s does not reset an existing account draft", async change => {
  const saved = { ...account, displayName: "Model service (onboarding)", settings: { budget: 17 } };
  const [catalog, setCatalog] = createSignal<ActivatedSettingsCatalog | undefined>(declaration);
  const { operations } = fixture({ records: [saved], catalog }); await editor();
  expect(document.querySelector<HTMLInputElement>('[aria-label="Connection name"]')?.value).toBe(saved.displayName);
  const expectedName = change === "replacement" ? "My edited account name" : saved.displayName;
  const name = document.querySelector<HTMLInputElement>('[aria-label="Connection name"]')!;
  name.value = expectedName; name.dispatchEvent(new Event("input", { bubbles: true }));
  const budget = document.querySelector<HTMLInputElement>('[aria-label="Search action budget"]')!;
  budget.value = "23"; budget.dispatchEvent(new Event("input", { bubbles: true }));
  expect(document.querySelector('button[aria-label="Connection service"]')).toBeNull();
  if (change === "temporarily unavailable") { setCatalog(undefined); await Promise.resolve(); await Promise.resolve(); }
  setCatalog(structuredClone(declaration)); await Promise.resolve(); await Promise.resolve();
  expect(document.querySelector<HTMLInputElement>('[aria-label="Connection name"]')?.value).toBe(expectedName);
  expect(document.querySelector<HTMLInputElement>('[aria-label="Search action budget"]')?.value).toBe("23");
  expect(document.body.textContent).toContain("API key: Saved credential reference retained.");
  expect(document.body.textContent).not.toContain("API key: Not configured");
  save(); await vi.waitFor(() => expect(operations.updateConnection).toHaveBeenCalledOnce());
  expect(operations.updateConnection).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    connectionId: saved.connectionId, displayName: expectedName, settings: { budget: 23 }, secretRefs: saved.secretRefs,
  }));
});

test("a real service change during creation resets only the deliberately replaced draft", async () => {
  const second = { ...declaration.connectionTypes[0]!, connectionTypeId: "example.second.account", displayName: "Second service",
    settingsSchema: { type: "object", properties: { budget: { type: "integer", default: 3, title: "Search action budget" } } } };
  const initial = { ...declaration, connectionTypeCount: 2, connectionTypes: [...declaration.connectionTypes, second] };
  const [catalog, setCatalog] = createSignal<ActivatedSettingsCatalog | undefined>(initial);
  const { operations } = fixture({ records: [], request: () => undefined, catalog });
  await vi.waitFor(() => expect(button("Add connection").disabled).toBe(false)); button("Add connection").click();
  await chooseConnectionOption(document.body, "Connection service", account.connectionTypeId);
  button("Next: Connection details").click();
  const fill = (label: string, value: string) => {
    const input = document.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
    input.value = value; input.dispatchEvent(new Event("input", { bubbles: true }));
  };
  fill("Connection name", "My draft"); fill("Search action budget", "17"); fill("API key", "synthetic-test-value");
  setCatalog(structuredClone(initial)); await Promise.resolve(); await Promise.resolve();
  expect(document.querySelector<HTMLInputElement>('input[aria-label="Connection name"]')?.value).toBe("My draft");
  expect(document.querySelector<HTMLInputElement>('input[aria-label="API key"]')?.value).toBe("synthetic-test-value");
  button("Back").click(); await chooseConnectionOption(document.body, "Connection service", second.connectionTypeId);
  button("Next: Connection details").click();
  expect(document.querySelector<HTMLInputElement>('input[aria-label="Connection name"]')?.value).toBe(second.displayName);
  expect(document.querySelector<HTMLInputElement>('input[aria-label="Search action budget"]')?.value).toBe("3");
  expect(document.querySelector<HTMLInputElement>('input[aria-label="API key"]')?.value).toBe("");
  expect(operations.createConnection).not.toHaveBeenCalled(); expect(operations.updateConnection).not.toHaveBeenCalled();
});

test("closing without saving returns to setup without changing the account", async () => {
  const { operations, onReviewClose } = fixture(); await editor();
  document.querySelector<HTMLButtonElement>('button[aria-label="Close connection editor"]')!.click();
  button("Close setup").click();
  expect(onReviewClose).toHaveBeenCalledOnce();
  expect(operations.updateConnection).not.toHaveBeenCalled();
});

test.each(["missing", "different-type", "disabled", "read-failure"])("%s cannot substitute another account", async reason => {
  const values = reason === "missing" ? [{ ...account, connectionId: "another" }]
    : [{ ...account, ...(reason === "different-type" ? { connectionTypeId: "another.type" }
      : reason === "disabled" ? { status: "disabled" as const } : {}) }];
  const { operations, onReviewClose } = fixture({ records: values,
    ...(reason === "read-failure" ? { list: async () => { throw new Error("fixture unavailable"); } } : {}) });
  await vi.waitFor(() => expect(document.body.textContent).toContain("This connection could not be opened for review"));
  expect(document.querySelector(".connection-editor")).toBeNull();
  expect(operations.updateConnection).not.toHaveBeenCalled();
  expect(onReviewClose).not.toHaveBeenCalled();
  button("Back to setup").click(); expect(onReviewClose).toHaveBeenCalledOnce();
});

test("an uncertain save stays in the existing recovery flow without returning or retrying", async () => {
  const { operations, onReviewClose } = fixture(); await editor();
  operations.updateConnection.mockRejectedValueOnce(new ConnectionMutationError("outcome_unknown", "fixture"));
  save(); await vi.waitFor(() => expect(document.body.textContent).toContain("The save result is unknown"));
  expect(onReviewClose).not.toHaveBeenCalled();
  expect(button("Save and continue").disabled).toBe(true);
  expect(operations.updateConnection).toHaveBeenCalledOnce();
});

test("a superseded read cannot reopen the old account", async () => {
  let complete!: (value: ConnectionList) => void;
  const pending = new Promise<ConnectionList>(resolve => { complete = resolve; });
  const [selected, setSelected] = createSignal<ConnectionReviewRequest | undefined>(request);
  const { operations, onReviewClose } = fixture({ request: selected, list: () => pending });
  setSelected(undefined); complete(records()); await Promise.resolve(); await Promise.resolve();
  expect(document.querySelector(".connection-editor")).toBeNull();
  expect(operations.updateConnection).not.toHaveBeenCalled();
  expect(onReviewClose).not.toHaveBeenCalled();
});

test.each(["authority", "catalog"])("a lost %s during the account read cannot open an actionable editor", async kind => {
  let complete!: (value: ConnectionList) => void;
  const pending = new Promise<ConnectionList>(resolve => { complete = resolve; });
  const [authority, setAuthority] = createSignal(true);
  const [catalog, setCatalog] = createSignal<ActivatedSettingsCatalog | undefined>(declaration);
  const { operations, onReviewClose } = fixture({ authority, catalog, list: () => pending });
  if (kind === "authority") setAuthority(false); else setCatalog(undefined);
  complete(records());
  if (kind === "catalog") await vi.waitFor(() => expect(document.body.textContent).toContain("This connection could not be opened for review"));
  else { await Promise.resolve(); await Promise.resolve(); }
  expect(document.querySelector(".connection-editor")).toBeNull();
  expect(operations.updateConnection).not.toHaveBeenCalled();
  expect(onReviewClose).not.toHaveBeenCalled();
});
