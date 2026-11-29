import { Button } from "@brane-uikit";
import { createEffect, createMemo, createSignal, on, onCleanup, Show } from "solid-js";
import { startRequestDeadline } from "../../../../bridge/transport/apiClient";
import type { AgenticProvider } from "../../../../contracts/agents/agentic";
import type { FunctionModelReview, FunctionModelTarget, NativeToolCompatibilityState, OnboardingOperations } from "../../../../contracts/onboarding/onboarding";
import {
  CONTEXTUAL_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS, type FunctionToolExecutionProfile,
} from "../../../../contracts/functionTools/functionTools";
import { providerDisplayName } from "../catalog/SystemProfilePresentation";
import { ProfileDisclosure, ProfileSelect, ProfileTextField } from "../configuration/ProfileControls";
import { functionToolInputLabel } from "../configuration/functionToolInputSupport";

const modelContracts: Record<FunctionToolExecutionProfile, FunctionModelTarget["contractId"]> = {
  [TEXT_FUNCTION_TOOLS]: "model.infer.tools.v1",
  [CONTEXTUAL_FUNCTION_TOOLS]: "model.infer.contextual_tools.v1",
  [OPTIONAL_CONTEXT_FUNCTION_TOOLS]: "model.infer.contextual_tools.v2",
  [INSTRUCTION_CONTEXT_FUNCTION_TOOLS]: "model.infer.contextual_tools.v3",
  [UNIFIED_FUNCTION_TOOLS]: "model.infer.contextual_tools.v4",
};
const outcomeText: Record<NativeToolCompatibilityState, string> = {
  supported: "Support confirmed. Choose the model in Inference model.",
  not_confirmed: "The provider did not confirm function-tool support for this model and input mode.",
  access_denied: "The check was denied. Review the provider connection and permissions.",
  unavailable: "The check could not be completed. Review the connection and model ID.",
  outcome_unknown: "The check outcome is unknown. It may have incurred a charge. Refresh compatible choices to inspect the result.",
};
export type ModelCheckOperations = Pick<OnboardingOperations, "reviewFunctionModel" | "checkFunctionModel">;

export function FunctionModelCheck(props: {
  operations: ModelCheckOperations;
  providers: readonly AgenticProvider[];
  profile: FunctionToolExecutionProfile | "";
  disabled: boolean;
  onSupported: () => void;
  onWorking: (working: boolean) => void;
}) {
  const [providerKey, setProviderKey] = createSignal("");
  const [modelId, setModelId] = createSignal("");
  const [review, setReview] = createSignal<FunctionModelReview>();
  const [message, setMessage] = createSignal("");
  const [working, setWorking] = createSignal(false);
  let request: AbortController | undefined;
  const key = (p: AgenticProvider) => JSON.stringify([p.providerId, p.providerPluginId]);
  const provider = createMemo(() => props.providers.find(item => key(item) === providerKey()));
  const target = createMemo((): FunctionModelTarget | undefined => {
    const p = provider(), mode = props.profile, id = modelId().trim();
    if (p && mode && id && !/[\u0000-\u001f*]/u.test(id) && new TextEncoder().encode(id).length <= 255) {
      return { providerId: p.providerId, providerPluginId: p.providerPluginId, modelId: id, contractId: modelContracts[mode] };
    }
  });
  function clearRequest() {
    request?.abort();
    request = undefined;
    setWorking(false);
    props.onWorking(false);
  }
  createEffect(on([target, () => props.operations], () => {
    clearRequest();
    setReview(undefined);
    setMessage("");
  }));
  onCleanup(clearRequest);

  async function inspectOrCheck(consent?: FunctionModelReview) {
    const selected = target(), operations = props.operations;
    if (!selected || props.disabled || request || !operations.reviewFunctionModel || !operations.checkFunctionModel) return;
    if (consent && consent !== review()) return;
    const active = new AbortController();
    request = active;
    const deadline = startRequestDeadline(active, consent ? 120_000 : 20_000);
    setWorking(true);
    props.onWorking(true);
    setReview(undefined);
    setMessage("");
    try {
      if (consent) {
        const result = await operations.checkFunctionModel({ ...selected, operationId: crypto.randomUUID(),
          expectedScopeDigest: consent.scopeDigest, allowBillableCheck: true, signal: active.signal });
        if (request !== active || target() !== selected || props.operations !== operations) return;
        if (active.signal.aborted) throw new Error();
        setMessage(outcomeText[result.state]);
        if (result.state === "supported") props.onSupported();
      } else {
        const latest = await operations.reviewFunctionModel({ ...selected, signal: active.signal });
        if (request !== active || target() !== selected || props.operations !== operations) return;
        if (active.signal.aborted) throw new Error();
        setReview(latest);
      }
    } catch {
      if (request === active) setMessage(consent ? outcomeText.outcome_unknown :
        "This combination could not be reviewed. Check the provider connection, input support and exact model ID.");
    } finally {
      deadline();
      if (request === active) clearRequest();
    }
  }
  return <ProfileDisclosure title="Check an unlisted model">
    <ProfileSelect label="Provider to check" value={providerKey()} disabled={working() || props.disabled}
      options={props.providers.map(p => ({ value: key(p), label: providerDisplayName(p.providerId, p.providerPluginId) }))}
      onChange={setProviderKey} />
    <ProfileTextField label="Exact model ID" value={modelId()} maxLength={255} disabled={working() || props.disabled}
      onChange={setModelId} />
    <Show when={!props.profile}><p>Choose Input support above to review a check.</p></Show>
    <Show when={review()} fallback={<Button type="button" variant="secondary" disabled={!target() || working() || props.disabled}
      onClick={() => void inspectOrCheck()}>Review model check</Button>}>{current => <>
      <p>Send one synthetic tool proposal request to <strong>{providerDisplayName(current().providerId, current().providerPluginId)}</strong>
        {" "}for <strong>{current().modelId}</strong> with {functionToolInputLabel(props.profile)} using connection <code>{current().connectionId}</code>.
        {" "}Only built-in test data is sent. The provider may charge for this request.</p>
      <Button type="button" variant="secondary" disabled={working() || props.disabled}
        onClick={() => void inspectOrCheck(current())}>Allow one model check</Button>
    </>}</Show>
    <Show when={working() || message()}><p role="status">{working() ? "Checking…" : message()}</p></Show>
  </ProfileDisclosure>;
}
