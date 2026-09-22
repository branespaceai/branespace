// @vitest-environment jsdom
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createPolicySnapshot } from "../../../../../test-support/computerDelegationPolicy";
import { createAgentPolicySnapshot } from "../../../../../test-support/agentRunPolicy";
import type { RunControlsOperations } from "../../../../contracts/agents/runRequestControls";
import type { ContractProfile, ContractProfileCatalog } from "../../../../contracts/plugins/pluginSystem";
import { ContractProfilesPanel } from "./ContractProfilesPanel";

let dispose: (() => void) | undefined;
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
});
afterEach(() => { dispose?.(); dispose = undefined; document.body.replaceChildren(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

function profile(capabilityName: string, contractId: string, profileId: string, overrides: Partial<ContractProfile> = {}): ContractProfile {
  return {
    capabilityName, contractId, profileId, stewardPluginId: "example.contracts",
    mediaType: "application/json", contractDigest: `sha256:${"a".repeat(64)}`,
    requestSchemaId: `${contractId}.request`, responseSchemaId: `${contractId}.response`, ...overrides,
  };
}
const modelV1 = profile("agent.run", "agent.run.model-only.v1", "model-only.v1");
const modelV2 = profile("agent.run", "agent.run.model-only.v2", "model-only.v2");
const sequential = profile("agent.run", "agent.run.sequential.v1", "sequential.semantic-profile.v1", {
  stewardPluginId: "example.sequential", requestSchemaId: "request.sequence-shape.v1", responseSchemaId: "response.sequence-shape.v1",
});
const posix = profile("computer.execute", "computer.execute.posix.v1", "computer.posix.v1");
const windows = profile("computer.execute", "computer.execute.windows.v1", "computer.windows.v1");
function catalog(profiles: readonly ContractProfile[]): ContractProfileCatalog {
  return { structurallyValid: true, allReferencesResolved: true, profiles };
}
function operations() {
  return {
    inspectPolicy: vi.fn<RunControlsOperations["inspectPolicy"]>().mockResolvedValue(createPolicySnapshot()),
    replacePolicy: vi.fn<RunControlsOperations["replacePolicy"]>(),
    inspectAgentPolicy: vi.fn<RunControlsOperations["inspectAgentPolicy"]>().mockResolvedValue(createAgentPolicySnapshot()),
    replaceAgentPolicy: vi.fn<RunControlsOperations["replaceAgentPolicy"]>(),
    inspectSelection: vi.fn<RunControlsOperations["inspectSelection"]>(),
    replaceSelection: vi.fn<RunControlsOperations["replaceSelection"]>(),
  };
}
function mount(profiles: readonly ContractProfile[], props: { query?: string; runControlOperations?: RunControlsOperations } = {}) {
  const host = document.createElement("div"); document.body.append(host);
  dispose = render(() => <ContractProfilesPanel profiles={catalog(profiles)} {...props} />, host);
  return host;
}
function buttons(label: string, root: ParentNode = document) {
  return [...root.querySelectorAll<HTMLButtonElement>("button")].filter(item =>
    item.getAttribute("aria-label") === label || item.textContent?.trim() === label);
}
function button(label: string, root: ParentNode = document) {
  const found = buttons(label, root); expect(found).toHaveLength(1); return found[0]!;
}
async function settled() { for (let index = 0; index < 15; index++) await Promise.resolve(); }

test("groups variants by capability and exposes each contract and semantic profile identity on expansion", async () => {
  const host = mount([modelV1, modelV2, sequential, posix, windows]);
  const agents = button("Expand Agent Run contracts", host);
  const computers = button("Expand Computer Execute contracts", host);
  expect(agents.getAttribute("aria-expanded")).toBe("false");
  expect(computers.getAttribute("aria-expanded")).toBe("false");
  expect(agents.closest("tr")?.textContent).toContain("3");
  expect(computers.closest("tr")?.textContent).toContain("2");
  agents.click(); await settled();
  expect(button("Collapse Agent Run contracts", host).getAttribute("aria-expanded")).toBe("true");
  for (const item of [modelV1, modelV2, sequential]) {
    const row = button(`View details for ${item.contractId}`, host).closest("tr")!;
    expect(row.textContent).toContain(item.contractId);
    expect(row.textContent).toContain(item.profileId);
  }
  expect(button(`View details for ${modelV1.contractId}`, host).closest("tr")?.querySelector(".profile-inventory__name")?.textContent).toBe("Model Only · v1");
  expect(button(`View details for ${modelV2.contractId}`, host).closest("tr")?.querySelector(".profile-inventory__name")?.textContent).toBe("Model Only · v2");
  expect(button(`View details for ${sequential.contractId}`, host).closest("tr")?.querySelector(".profile-inventory__name")?.textContent).toBe("Sequential · v1");
  expect(button("Expand Computer Execute contracts", host).getAttribute("aria-expanded")).toBe("false");
  button("Collapse Agent Run contracts", host).click();
  expect(button("Expand Agent Run contracts", host).getAttribute("aria-expanded")).toBe("false");
});

test("identically humanized capability names remain separate groups", async () => {
  const dotted = profile("records.read", "records.read.document.v1", "dotted.records.v1");
  const underscored = profile("records_read", "records_read.document.v2", "underscored.records.v2");
  const host = mount([dotted, underscored]);
  const expand = buttons("Expand Records Read contracts", host);
  expect(expand).toHaveLength(2);
  expand[0]!.click(); await settled();
  expect(buttons("Collapse Records Read contracts", host)).toHaveLength(1);
  expect(buttons("Expand Records Read contracts", host)).toHaveLength(1);
  button("Expand Records Read contracts", host).click(); await settled();
  expect(buttons("Collapse Records Read contracts", host)).toHaveLength(2);
  expect(button(`View details for ${dotted.contractId}`, host).closest("tr")?.textContent).toContain(dotted.profileId);
  expect(button(`View details for ${underscored.contractId}`, host).closest("tr")?.textContent).toContain(underscored.profileId);
});

test.each([
  ["contract identity", "agent.run.sequential.v1"],
  ["semantic profile identity", "sequential.semantic-profile.v1"],
  ["request schema", "request.sequence-shape.v1"],
  ["response schema", "response.sequence-shape.v1"],
  ["steward", "example.sequential"],
])("search matches %s and reveals the matching variant without another click", async (_, query) => {
  const host = mount([modelV1, sequential, posix], { query }); await settled();
  expect(button("Collapse Agent Run contracts", host).getAttribute("aria-expanded")).toBe("true");
  expect(button(`View details for ${sequential.contractId}`, host).closest("tr")?.textContent).toContain(sequential.profileId);
  expect(buttons(`View details for ${modelV1.contractId}`, host)).toHaveLength(0);
  expect(buttons("Expand Computer Execute contracts", host)).toHaveLength(0);
});

test("changing search reveals exact version matches and restores grouped browsing when cleared", async () => {
  const [query, setQuery] = createSignal("");
  const host = document.createElement("div"); document.body.append(host);
  dispose = render(() => <ContractProfilesPanel profiles={catalog([modelV1, modelV2])} query={query()} />, host);
  expect(button("Expand Agent Run contracts", host).getAttribute("aria-expanded")).toBe("false");
  setQuery("model-only.v2"); await settled();
  expect(button(`View details for ${modelV2.contractId}`, host).closest("tr")?.textContent).toContain(modelV2.profileId);
  expect(buttons(`View details for ${modelV1.contractId}`, host)).toHaveLength(0);
  setQuery(""); await settled();
  const expand = buttons("Expand Agent Run contracts", host)[0]; expand?.click(); await settled();
  expect(button(`View details for ${modelV1.contractId}`, host)).toBeDefined();
  expect(button(`View details for ${modelV2.contractId}`, host)).toBeDefined();
});

test("a matching search group can be explicitly collapsed and reopened", async () => {
  const host = mount([modelV1, modelV2], { query: "model-only.v2" }); await settled();
  const collapse = button("Collapse Agent Run contracts", host);
  expect(collapse.getAttribute("aria-expanded")).toBe("true");
  collapse.click(); await settled();
  const expand = button("Expand Agent Run contracts", host);
  expect(expand.getAttribute("aria-expanded")).toBe("false");
  expand.click(); await settled();
  expect(button("Collapse Agent Run contracts", host).getAttribute("aria-expanded")).toBe("true");
  expect(button(`View details for ${modelV2.contractId}`, host).closest("tr")?.textContent).toContain(modelV2.profileId);
  expect(buttons(`View details for ${modelV1.contractId}`, host)).toHaveLength(0);
});

test("contract details show exact schemas, digest and identities using the key/value presentation", async () => {
  const host = mount([modelV2]); button("Expand Agent Run contracts", host).click(); await settled();
  button(`View details for ${modelV2.contractId}`, host).click(); await settled();
  const dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
  expect(dialog).not.toBeNull();
  for (const value of [modelV2.profileId, modelV2.contractId, modelV2.capabilityName, modelV2.stewardPluginId,
    modelV2.requestSchemaId, modelV2.responseSchemaId, modelV2.contractDigest, modelV2.mediaType]) expect(dialog.textContent).toContain(value);
  expect(dialog.querySelector("table")).not.toBeNull();
});

test("policy defaults are scoped to the exact computer capability and loaded only when opened", async () => {
  const ops = operations();
  const alias = profile("computer_execute", "computer_execute.example.v1", "computer.alias.v1");
  const host = mount([modelV1, posix, windows, alias], { runControlOperations: ops }); await settled();
  const policyButtons = buttons("Policy defaults for Computer Execute", host);
  expect(policyButtons).toHaveLength(1);
  expect(buttons("Policy defaults for Agent Run", host)).toHaveLength(1);
  expect(ops.inspectPolicy).not.toHaveBeenCalled();
  button("Expand Agent Run contracts", host).click(); await settled();
  expect(ops.inspectPolicy).not.toHaveBeenCalled();
  policyButtons[0]!.click(); await settled();
  const dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
  expect(dialog?.textContent).toContain("Computer Execute policy defaults");
  expect(dialog?.textContent).toContain("Computer actions permitted");
  expect(dialog?.textContent).toContain("Delegation validity (seconds)");
  expect(ops.inspectPolicy).toHaveBeenCalledOnce();
  expect(ops.replacePolicy).not.toHaveBeenCalled();
  expect(ops.inspectAgentPolicy).not.toHaveBeenCalled();
  expect(ops.inspectSelection).not.toHaveBeenCalled();
  expect(ops.replaceSelection).not.toHaveBeenCalled();
});

test("a catalog without computer execution does not mount or read computer policy", async () => {
  const ops = operations(); const host = mount([modelV1], { runControlOperations: ops }); await settled();
  expect(host.textContent).not.toContain("Computer delegation policy");
  expect(buttons("Policy defaults for Computer Execute", host)).toHaveLength(0);
  expect(ops.inspectPolicy).not.toHaveBeenCalled();
});

test("agent policy uses its exact scope and owner-declared fields with an independent revision", async () => {
  const ops = operations();
  const snapshot = { revision: 23, policy: { interaction_budget: 80, parallel_attempts: 2 }, policySchema: {
    type: "object" as const, title: "Declared execution limits", description: "Limits from the active execution contract.",
    additionalProperties: false as const, required: ["interaction_budget", "parallel_attempts"], properties: {
      interaction_budget: { type: "integer" as const, title: "Reviewed interaction budget", description: "Declared interaction allowance.", minimum: 1 },
      parallel_attempts: { type: "integer" as const, title: "Concurrent attempts", description: "Declared concurrency allowance.", minimum: 1, maximum: 4 },
    },
  } };
  ops.inspectAgentPolicy.mockResolvedValue(snapshot);
  ops.replaceAgentPolicy.mockImplementation(async request => ({ ...snapshot, revision: 24, policy: request.policy }));
  const alias = profile("agent_run", "agent_run.fixture.v1", "alias.semantic.v1");
  const host = mount([modelV1, modelV2, sequential, posix, alias], { runControlOperations: ops }); await settled();
  expect(buttons("Policy defaults for Agent Run", host)).toHaveLength(1);
  expect(ops.inspectAgentPolicy).not.toHaveBeenCalled();
  button("Policy defaults for Agent Run", host).click(); await settled();
  const dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
  expect(dialog.textContent).toContain("Agent Run policy defaults");
  expect(dialog.textContent).toContain(snapshot.policySchema.title);
  expect(dialog.textContent).not.toContain("Computer actions permitted");
  const fields = [...dialog.querySelectorAll<HTMLInputElement>("input")];
  expect(fields.map(field => field.getAttribute("aria-label"))).toEqual(["Reviewed interaction budget", "Concurrent attempts"]);
  expect(fields.map(field => field.value)).toEqual(["80", "2"]);
  fields[0]!.value = "120"; fields[0]!.dispatchEvent(new Event("input", { bubbles: true }));
  button("Save policy", dialog).click(); await settled();
  expect(ops.replaceAgentPolicy).toHaveBeenCalledExactlyOnceWith({ expectedRevision: 23,
    policy: { interaction_budget: 120, parallel_attempts: 2 }, signal: expect.any(AbortSignal) });
  expect(ops.inspectPolicy).not.toHaveBeenCalled(); expect(ops.replacePolicy).not.toHaveBeenCalled();
  expect(ops.inspectSelection).not.toHaveBeenCalled();
  button("Policy scope", dialog).click(); await settled();
  expect(dialog.textContent).toContain("agent.run.policy.execution.v1");
  expect(dialog.textContent).not.toContain("computer.execute.policy");
});

test("switching capability policies never reuses another editor's draft", async () => {
  const ops = operations(); const host = mount([modelV1, posix], { runControlOperations: ops });
  button("Policy defaults for Agent Run", host).click(); await settled();
  let dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
  const agentField = dialog.querySelector<HTMLInputElement>("input")!;
  agentField.value = "99"; agentField.dispatchEvent(new Event("input", { bubbles: true }));
  button("Close Agent Run policy defaults", dialog).click(); await settled();
  button("Policy defaults for Computer Execute", host).click(); await settled();
  dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
  expect([...dialog.querySelectorAll<HTMLInputElement>("input")].map(field => field.value)).toEqual(["8", "900"]);
  button("Close Computer Execute policy defaults", dialog).click(); await settled();
  button("Policy defaults for Agent Run", host).click(); await settled();
  dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
  expect(dialog.querySelector<HTMLInputElement>("input")!.value).toBe("80");
  expect(ops.inspectAgentPolicy).toHaveBeenCalledTimes(2); expect(ops.inspectPolicy).toHaveBeenCalledOnce();
  expect(ops.replaceAgentPolicy).not.toHaveBeenCalled(); expect(ops.replacePolicy).not.toHaveBeenCalled();
});

test("policy dialog stays locked while its independent policy write is pending", async () => {
  const ops = operations();
  let complete!: (snapshot: Awaited<ReturnType<RunControlsOperations["replacePolicy"]>>) => void;
  ops.replacePolicy.mockImplementation(() => new Promise(resolve => { complete = resolve; }));
  const host = mount([posix], { runControlOperations: ops });
  button("Policy defaults for Computer Execute", host).click(); await settled();
  const dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
  const actions = dialog.querySelector<HTMLInputElement>("input")!;
  actions.value = "5"; actions.dispatchEvent(new Event("input", { bubbles: true }));
  button("Save policy", dialog).click(); await settled();
  expect(ops.replacePolicy).toHaveBeenCalledExactlyOnceWith({ expectedRevision: 7,
    policy: { maximum_computer_allowance: 5, maximum_delegation_lifetime_seconds: 900 }, signal: expect.any(AbortSignal) });
  expect(button("Close Computer Execute policy defaults", dialog).disabled).toBe(true);
  expect(actions.disabled).toBe(true);
  expect(button("Reload policy defaults", dialog).disabled).toBe(true);
  complete(createPolicySnapshot(8, { maximum_computer_allowance: 5, maximum_delegation_lifetime_seconds: 900 }));
  await settled();
  expect(button("Close Computer Execute policy defaults", dialog).disabled).toBe(false);
  expect(ops.replaceSelection).not.toHaveBeenCalled();
});
