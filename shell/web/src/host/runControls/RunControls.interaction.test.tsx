// @vitest-environment jsdom
import { render } from "solid-js/web";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { createPolicySchema, createPolicySnapshot } from "../../../test-support/computerDelegationPolicy";
import { RunControlsMutationError, type ComputerDelegationPolicySnapshot, type RunControlsOperations } from "../../contracts/agents/runRequestControls";
import { createRunControlsOperations } from "../../bridge/agents/runControlsClient";
import type { TrustedRouteClient } from "../../bridge/transport/trustedRouteClient";
import { CapabilityPolicyPanel } from "./CapabilityPolicyPanel";
import { RunControlsDialog } from "./RunControlsDialog";

let dispose: (() => void) | undefined;
beforeEach(() => { vi.spyOn(window, "scrollTo").mockImplementation(() => undefined); });
afterEach(() => { dispose?.(); dispose = undefined; document.body.replaceChildren(); vi.restoreAllMocks(); });
function operations(snapshot: ComputerDelegationPolicySnapshot = createPolicySnapshot()) {
  return {
    inspectPolicy: vi.fn<RunControlsOperations["inspectPolicy"]>().mockResolvedValue(snapshot),
    replacePolicy: vi.fn<RunControlsOperations["replacePolicy"]>().mockImplementation(async request => ({ ...snapshot, revision: 8, policy: request.policy })),
    inspectAgentPolicy: vi.fn<RunControlsOperations["inspectAgentPolicy"]>(),
    replaceAgentPolicy: vi.fn<RunControlsOperations["replaceAgentPolicy"]>(),
    inspectSelection: vi.fn<RunControlsOperations["inspectSelection"]>().mockResolvedValue({ revision: 4, operatorProviderIds: null }),
    replaceSelection: vi.fn<RunControlsOperations["replaceSelection"]>().mockImplementation(async request => ({ revision: 9, operatorProviderIds: request.operatorProviderIds })),
  };
}
async function settle() { for (let index = 0; index < 12; index++) await Promise.resolve(); }
function button(label: string) {
  const value = Array.from(document.querySelectorAll<HTMLButtonElement>("button")).find(item => item.textContent?.trim() === label || item.getAttribute("aria-label") === label);
  if (!value) throw new Error(`Missing button ${label}`);
  return value;
}
function edit(element: HTMLInputElement | HTMLTextAreaElement, value: string) {
  element.value = value; element.dispatchEvent(new Event("input", { bubbles: true }));
}
function mountPolicy(ops: RunControlsOperations | undefined) {
  const host = document.createElement("div"); document.body.append(host);
  dispose = render(() => <CapabilityPolicyPanel operations={ops} />, host);
  return host;
}
function mountFilters(ops: RunControlsOperations | undefined, navigate = vi.fn()) {
  const host = document.createElement("div"); document.body.append(host);
  dispose = render(() => <RunControlsDialog operations={ops} onClose={vi.fn()} onOpenCapabilityContracts={navigate} />, host);
  return host;
}

test("policy editor reads actual ceilings and writes only the independent policy revision", async () => {
  const ops = operations(); const host = mountPolicy(ops);
  expect(button("Save policy").disabled).toBe(true);
  await settle();
  const fields = host.querySelectorAll<HTMLInputElement>("input");
  expect(fields[0]!.value).toBe("8"); expect(fields[1]!.value).toBe("900");
  edit(fields[0]!, "5"); edit(fields[1]!, "120"); button("Save policy").click(); await settle();
  expect(ops.replacePolicy).toHaveBeenCalledExactlyOnceWith({ expectedRevision: 7,
    policy: { maximum_computer_allowance: 5, maximum_delegation_lifetime_seconds: 120 }, signal: expect.any(AbortSignal) });
  expect(ops.inspectSelection).not.toHaveBeenCalled(); expect(ops.replaceSelection).not.toHaveBeenCalled();
  expect(host.querySelector('section[aria-label="Policy defaults"]')).not.toBeNull();
  expect(host.textContent).toContain(createPolicySchema().description);
});

test("policy fields use the received names, labels, descriptions, order and numerical ranges", async () => {
  const snapshot: ComputerDelegationPolicySnapshot = {
    revision: 21,
    policySchema: {
      type: "object", title: "Scoped delegation policy", description: "Limits published by the active policy contract.",
      additionalProperties: false,
      required: ["handoff_window", "reviewed_action_budget", "parallel_targets"],
      properties: {
        handoff_window: { type: "integer", title: "Handoff window", description: "How long the reviewed handoff remains valid.", minimum: 5, maximum: 120 },
        reviewed_action_budget: { type: "integer", title: "Reviewed action budget", description: "The action count admitted for this delegation.", minimum: 20, maximum: 60 },
        parallel_targets: { type: "integer", title: "Parallel targets", description: "Additional targets allowed by this policy.", minimum: 0, maximum: 6 },
      },
    },
    policy: { parallel_targets: 0, reviewed_action_budget: 40, handoff_window: 90 },
  };
  const ops = operations(snapshot); const host = mountPolicy(ops); await settle();
  expect(host.textContent).toContain(snapshot.policySchema.title);
  expect(host.textContent).toContain(snapshot.policySchema.description);
  for (const field of Object.values(snapshot.policySchema.properties)) {
    expect(host.textContent).toContain(field.title);
    expect(host.textContent).toContain(field.description);
  }
  expect(host.textContent).not.toContain("Computer actions permitted");
  const fields = [...host.querySelectorAll<HTMLInputElement>("input")];
  expect(fields.map(field => field.value)).toEqual(["90", "40", "0"]);
  expect(fields.map(field => field.getAttribute("aria-valuemin"))).toEqual(["5", "20", "0"]);
  expect(fields.map(field => field.getAttribute("aria-valuemax"))).toEqual(["120", "60", "6"]);
  edit(fields[2]!, "");
  expect(button("Save policy").disabled).toBe(true);
  expect(host.textContent).toContain("Parallel targets is required.");
  edit(fields[0]!, "75"); edit(fields[1]!, "41"); edit(fields[2]!, "2");
  expect(button("Save policy").disabled).toBe(false);
  button("Save policy").click(); await settle();
  expect(ops.replacePolicy).toHaveBeenCalledExactlyOnceWith({ expectedRevision: 21,
    policy: { handoff_window: 75, reviewed_action_budget: 41, parallel_targets: 2 }, signal: expect.any(AbortSignal) });
});

test("policy editor saves larger ceilings from a schema without maxima and refuses inexact values", async () => {
  const ops = operations(); const host = mountPolicy(ops); await settle();
  const fields = host.querySelectorAll<HTMLInputElement>("input");
  expect([...fields].every(field => field.getAttribute("aria-valuemax") === String(Number.MAX_SAFE_INTEGER))).toBe(true);
  edit(fields[0]!, String(Number.MAX_SAFE_INTEGER + 1));
  expect(button("Save policy").disabled).toBe(true);
  host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await settle(); expect(ops.replacePolicy).not.toHaveBeenCalled();
  edit(fields[0]!, "42"); edit(fields[1]!, "7200");
  expect(button("Save policy").disabled).toBe(false);
  button("Save policy").click(); await settle();
  expect(ops.replacePolicy).toHaveBeenCalledExactlyOnceWith({ expectedRevision: 7,
    policy: { maximum_computer_allowance: 42, maximum_delegation_lifetime_seconds: 7200 }, signal: expect.any(AbortSignal) });
});

test.each([
  ["absent", undefined],
  ["unsupported field", { ...createPolicySchema(), properties: {
    ...createPolicySchema().properties, maximum_computer_allowance: { type: "string", title: "Actions" },
  } }],
  ["reversed range", { ...createPolicySchema(), properties: {
    ...createPolicySchema().properties, maximum_computer_allowance: {
      type: "integer", title: "Actions", description: "Invalid range.", minimum: 20, maximum: 10,
    },
  } }],
  ["malformed properties", { ...createPolicySchema(), properties: null }],
])("a %s policy schema cannot render editable fields or save", async (_, policySchema) => {
  const authority = {};
  const client = {
    get: vi.fn().mockResolvedValue({
      schema_id: "computer.delegation.policy.v1", revision: 7, capability_name: "computer.execute",
      authority_profile_id: "computer.execute.policy.run_delegated.v1", policy_schema: policySchema,
      policy: createPolicySnapshot().policy,
    }),
    put: vi.fn(),
  };
  const ops = createRunControlsOperations(client as unknown as TrustedRouteClient, () => authority);
  const host = mountPolicy(ops); await settle();
  expect(host.querySelectorAll("input")).toHaveLength(0);
  expect(button("Save policy").disabled).toBe(true);
  button("Save policy").click();
  host.querySelector("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await settle();
  expect(client.put).not.toHaveBeenCalled();
  expect(host.textContent).toContain("Current values unavailable");
});

test("disconnected policy has no editable fabricated values", async () => {
  const host = mountPolicy(undefined); await settle();
  expect(button("Save policy").disabled).toBe(true);
  expect(Array.from(host.querySelectorAll<HTMLInputElement>("input")).every(field => field.disabled)).toBe(true);
  expect(host.textContent).toContain("unavailable");
});

test.each([
  ["outcome_unknown", "Save result is unknown"],
  ["conflict", "Values changed elsewhere"],
] as const)("%s policy save requires inspection and does not retry", async (state, notice) => {
  const ops = operations(); ops.replacePolicy.mockRejectedValueOnce(new RunControlsMutationError(state));
  const host = mountPolicy(ops); await settle(); edit(host.querySelector("input")!, "6");
  button("Save policy").click(); await settle();
  expect(host.textContent).toContain(notice); expect(button("Save policy").disabled).toBe(true);
  button("Save policy").click(); expect(ops.replacePolicy).toHaveBeenCalledOnce();
  button("Reload policy defaults").click(); await settle(); expect(ops.inspectPolicy).toHaveBeenCalledTimes(2);
});

test("response selection preserves ordering, duplicate IDs and independent revision", async () => {
  const ops = operations(); mountFilters(ops); await settle();
  document.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
  edit(document.querySelector("textarea")!, "example.second\nexample.first\nexample.second");
  button("Save response filters").click(); await settle();
  expect(ops.replaceSelection).toHaveBeenCalledExactlyOnceWith({ expectedRevision: 4,
    operatorProviderIds: ["example.second", "example.first", "example.second"], signal: expect.any(AbortSignal) });
  expect(ops.inspectPolicy).not.toHaveBeenCalled(); expect(ops.replacePolicy).not.toHaveBeenCalled();
  expect(document.querySelector('input[type="number"]')).toBeNull();
});

test("response selection keeps an explicit empty list distinct from no selection", async () => {
  const ops = operations(); mountFilters(ops); await settle();
  const checkbox = document.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
  checkbox.click(); button("Save response filters").click(); await settle();
  expect(ops.replaceSelection.mock.calls[0]![0].operatorProviderIds).toEqual([]);
  checkbox.click(); button("Save response filters").click(); await settle();
  expect(ops.replaceSelection.mock.calls[1]![0]).toMatchObject({ expectedRevision: 9, operatorProviderIds: null });
});

test("run controls links to capability policy without an engine module dependency", async () => {
  const navigate = vi.fn(); mountFilters(undefined, navigate); await settle();
  button("Capability contracts").click(); expect(navigate).toHaveBeenCalledOnce();
  expect(document.body.textContent).not.toContain("Agentic Engine");
});
