import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import type { FunctionModelReview, FunctionModelTarget } from "../../../../contracts/onboarding/onboarding";
import { OPTIONAL_CONTEXT_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS, type FunctionToolExecutionProfile } from "../../../../contracts/functionTools/functionTools";
import { changeProfileControl, profileButton, profileControl, profileOptions, profileStep } from "../configuration/profileTestControls";
import { CHOICES } from "../../../../../test-support/functionTools";
import { fixture as editorFixture, disposers } from "../functionTools/functionToolProfileEditor.test.fixture";
import { FunctionModelCheck, type ModelCheckOperations } from "./FunctionModelCheck";

let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); dispose = undefined; disposers.splice(0).forEach(close => close()); document.body.replaceChildren(); });
function fixture() {
  const provider = { providerId: "fixture.model", providerPluginId: "fixture.provider", capabilityName: "model.infer" as const, riskClass: "external" };
  const scopeDigest = `sha256:${"b".repeat(64)}`;
  const review = vi.fn<NonNullable<ModelCheckOperations["reviewFunctionModel"]>>().mockImplementation(async (target) =>
    ({ ...target, connectionId: "workspace-one", scopeDigest }));
  const check = vi.fn<NonNullable<ModelCheckOperations["checkFunctionModel"]>>().mockImplementation(async ({ operationId }) =>
    ({ operationId, state: "supported" }));
  const supported = vi.fn();
  const [profile, setProfile] = createSignal<FunctionToolExecutionProfile>(TEXT_FUNCTION_TOOLS);
  const operations = { reviewFunctionModel: review, checkFunctionModel: check };
  dispose = render(() => <FunctionModelCheck operations={operations} providers={[provider]} profile={profile()}
    disabled={false} onWorking={() => {}} onSupported={supported} />, document.body);
  profileButton(document, "Check an unlisted model").click();
  changeProfileControl(profileControl(document, "Provider to check"), JSON.stringify([provider.providerId, provider.providerPluginId]));
  const model = (value: string) => changeProfileControl(profileControl(document, "Exact model ID"), value);
  model("exact/model");
  return { review, check, supported, setProfile, model, scopeDigest };
}
const clickReview = () => profileButton(document, "Review model check").click();
const allow = () => profileButton(document, "Allow one model check");

test("an unlisted model can be reviewed in the normal editor and appears in the picker only after a successful check", async () => {
  const example = CHOICES.modelOptions[0]!;
  let confirmed = false;
  const review = vi.fn<NonNullable<ModelCheckOperations["reviewFunctionModel"]>>().mockImplementation(async target =>
    ({ ...target, connectionId: "my-local-route", scopeDigest: `sha256:${"d".repeat(64)}` }));
  const check = vi.fn<NonNullable<ModelCheckOperations["checkFunctionModel"]>>().mockImplementation(async ({ operationId }) => {
    confirmed = true;
    return { operationId, state: "supported" };
  });
  const { host, profiles } = editorFixture(undefined, false, false, { reviewFunctionModel: review, checkFunctionModel: check });
  profiles.listFunctionToolCompositionOptions.mockImplementation(async ({ executionProfile }) =>
    ({ ...CHOICES, executionProfile, modelOptions: confirmed ? [{ ...example, modelId: "my-model" }] : [] }));
  profileStep(host, "Agent & model").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  changeProfileControl(profileControl(host, "Function-tool input support"), TEXT_FUNCTION_TOOLS);
  await vi.waitFor(() => expect(profileButton(host, "Go to profile step").disabled).toBe(false));
  changeProfileControl(profileControl(host, "Agent provider"), CHOICES.agentOptions[0]!.providerId);
  expect(profileOptions(profileControl(host, "Function-tool model"))).toHaveLength(0);
  profileButton(host, "Check an unlisted model").click();
  changeProfileControl(profileControl(host, "Provider to check"), JSON.stringify([example.providerId, example.providerPluginId]));
  changeProfileControl(profileControl(host, "Exact model ID"), "my-model");
  clickReview();
  await vi.waitFor(() => expect(allow().disabled).toBe(false));
  expect(check).not.toHaveBeenCalled();
  allow().click();
  await vi.waitFor(() => expect(profileOptions(profileControl(host, "Function-tool model")).map(option => option.dataset.value))
    .toContain(JSON.stringify([example.providerId, "my-model"])));
  expect(check).toHaveBeenCalledOnce();
});

test("reviews the destination, then sends once on confirmation and refreshes compatible choices", async () => {
  const f = fixture();
  expect(f.review).not.toHaveBeenCalled();
  clickReview();
  await vi.waitFor(() => expect(allow().disabled).toBe(false));
  expect(document.body.textContent).toContain("workspace-one");
  expect(document.body.textContent).toContain("may charge");
  expect(f.check).not.toHaveBeenCalled();
  const button = allow(); button.click(); button.click();
  await vi.waitFor(() => expect(f.supported).toHaveBeenCalledOnce());
  expect(f.check).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ providerId: "fixture.model", modelId: "exact/model",
    contractId: "model.infer.tools.v1", expectedScopeDigest: f.scopeDigest, allowBillableCheck: true }));
  expect(document.body.textContent).toContain("Support confirmed");
});

test("discards a delayed review on mode or model change and never repeats an uncertain check", async () => {
  const f = fixture();
  let complete!: (result: FunctionModelReview) => void;
  f.review.mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }));
  clickReview();
  const requested: FunctionModelTarget = f.review.mock.calls[0]![0];
  f.setProfile(OPTIONAL_CONTEXT_FUNCTION_TOOLS);
  complete({ ...requested, connectionId: "old", scopeDigest: f.scopeDigest });
  await Promise.resolve();
  expect(document.body.textContent).not.toContain("Allow one model check");
  clickReview();
  await vi.waitFor(() => expect(allow().disabled).toBe(false));
  f.model("second");
  expect(document.body.textContent).not.toContain("Allow one model check");
  clickReview();
  await vi.waitFor(() => expect(allow().disabled).toBe(false));
  f.check.mockRejectedValueOnce(new Error("lost reply"));
  allow().click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("outcome is unknown"));
  expect(f.check).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ modelId: "second", contractId: "model.infer.contextual_tools.v2" }));
  expect(f.supported).not.toHaveBeenCalled();
});
