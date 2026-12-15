import { Button } from "@brane-uikit";
import { createEffect, createMemo, createSignal, on, onCleanup, Show } from "solid-js";
import { startRequestDeadline } from "../../../../bridge/transport/apiClient";
import type { AgenticProvider } from "../../../../contracts/agents/agentic";
import type { FunctionModelReview, FunctionModelTarget, NativeToolCompatibilityState, OnboardingOperations } from "../../../../contracts/onboarding/onboarding";
import {
  CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS, type FunctionToolExecutionProfile,
} from "../../../../contracts/functionTools/functionTools";
import { providerDisplayName } from "../catalog/SystemProfilePresentation";
import { ProfileDisclosure, ProfileSelect, ProfileTextField } from "../configuration/ProfileControls";
import { functionToolInputLabel, functionToolInputOptions, modelContracts } from "../configuration/functionToolInputSupport";

const outcomeText: Record<NativeToolCompatibilityState, string> = {
  supported: "Support confirmed. Choose the model in Inference model.",
  not_confirmed: "The provider did not confirm function-tool support for this model and input mode.",
  access_denied: "The check was denied. Review the provider connection and permissions.",
  unavailable: "The check could not be completed. Review the connection and model ID.",
  outcome_unknown: "The check outcome is unknown. The provider may have charged for it. Refresh the available choices before trying again.",
};
export type ModelCheckOperations = Pick<OnboardingOperations, "reviewFunctionModel" | "checkFunctionModel">;

export function FunctionModelCheck(props: {
  operations: ModelCheckOperations;
  providers: readonly AgenticProvider[];
  profile?: FunctionToolExecutionProfile | "";
  modesForProvider?: (id: string) => readonly FunctionToolExecutionProfile[] | undefined;
  preferredMode?: FunctionToolExecutionProfile;
  onModeChange?: (mode: FunctionToolExecutionProfile) => void;
  selectedModel?: { providerId: string; modelId: string };
  disabled: boolean;
  onSupported: (mode: FunctionToolExecutionProfile) => void;
  onWorking: (working: boolean) => void;
}) {
  const [providerKey, setProviderKey] = createSignal("");
  const [modelId, setModelId] = createSignal("");
  const [review, setReview] = createSignal<FunctionModelReview>();
  const inline = !!props.selectedModel && !!props.profile;
  const [outcome, setOutcome] = createSignal<NativeToolCompatibilityState | "review_failed">();
  const message = () => {
    const state = outcome();
    if (state === "review_failed") return "This combination could not be reviewed. Check the provider connection, input support and exact model ID.";
    if (state === "supported" && props.selectedModel)
      return inline ? "Support confirmed. Refreshing tools…" : "Support confirmed. You can now select tools for this model.";
    return state && outcomeText[state];
  };
  const [working, setWorking] = createSignal(false);
  let request: AbortController | undefined;
  const key = (p: AgenticProvider) => JSON.stringify([p.providerId, p.providerPluginId]);
  const provider = createMemo(() => props.providers.find(item => props.selectedModel
    ? item.providerId === props.selectedModel.providerId : key(item) === providerKey()));
  const available = createMemo(() => props.modesForProvider?.(provider()?.providerId ?? ""));
  const mode = () => {
    const modes = available();
    if (props.profile !== undefined) return !props.profile || !modes || modes.includes(props.profile) ? props.profile : "";
    if (props.preferredMode && (!modes || modes.includes(props.preferredMode))) return props.preferredMode;
    if (!modes || modes.includes(UNIFIED_FUNCTION_TOOLS)) return UNIFIED_FUNCTION_TOOLS;
    return modes.includes(OPTIONAL_CONTEXT_FUNCTION_TOOLS) ? OPTIONAL_CONTEXT_FUNCTION_TOOLS
      : modes.find(mode => mode !== CONTEXTUAL_FUNCTION_TOOLS) ?? "";
  };
  const target = createMemo((): FunctionModelTarget | undefined => {
    const p = provider(), inputMode = mode(), id = (props.selectedModel?.modelId ?? modelId()).trim();
    if (p && inputMode && id && !/[\u0000-\u001f*]/u.test(id) && new TextEncoder().encode(id).length <= 255) {
      return { providerId: p.providerId, providerPluginId: p.providerPluginId, modelId: id, contractId: modelContracts[inputMode] };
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
    setOutcome(undefined);
  }));
  onCleanup(clearRequest);

  async function inspectOrCheck(consent?: FunctionModelReview) {
    const selected = target(), inputMode = mode(), operations = props.operations;
    if (!selected || !inputMode || props.disabled || request || !operations.reviewFunctionModel || !operations.checkFunctionModel) return;
    if (consent && consent !== review()) return;
    const active = new AbortController();
    request = active;
    const deadline = startRequestDeadline(active, consent ? 120_000 : 20_000);
    setWorking(true);
    props.onWorking(true);
    setReview(undefined);
    setOutcome(undefined);
    try {
      if (consent) {
        const result = await operations.checkFunctionModel({ ...selected, operationId: crypto.randomUUID(),
          expectedScopeDigest: consent.scopeDigest, allowBillableCheck: true, signal: active.signal });
        if (request !== active || target() !== selected || props.operations !== operations) return;
        if (active.signal.aborted) throw new Error();
        setOutcome(result.state);
        if (result.state === "supported") props.onSupported(inputMode);
      } else {
        const latest = await operations.reviewFunctionModel({ ...selected, signal: active.signal });
        if (request !== active || target() !== selected || props.operations !== operations) return;
        if (active.signal.aborted) throw new Error();
        setReview(latest);
      }
    } catch {
      if (request === active) setOutcome(consent ? "outcome_unknown" : "review_failed");
    } finally {
      deadline();
      if (request === active) clearRequest();
    }
  }
  const actions = () => <>
    <Show when={!mode()}><p class="profile-wizard__hint">{props.profile === "" ? "Choose Input support above to review a check." :
      "This model provider and agent engine don’t share a tool mode for these inputs."}</p></Show>
    <Show when={review()} fallback={
      <Show when={!inline || (!working() && outcome() !== "outcome_unknown" && outcome() !== "supported")}>
        <Button type="button" variant={inline ? "primary" : "secondary"} disabled={!target() || working() || props.disabled}
          onClick={() => void inspectOrCheck()}>Review model check</Button>
      </Show>
    }>{current => <>
      <p>Use saved connection <code>{current().connectionId}</code> to ask
        {" "}<strong>{providerDisplayName(current().providerId, current().providerPluginId)}</strong> whether
        {" "}<strong>{current().modelId}</strong> can propose a tool call with “{functionToolInputLabel(mode())}”.
        {" "}Only built-in test data is sent. No tool runs. The provider may charge for this check.</p>
      <Button type="button" variant="secondary" disabled={working() || props.disabled}
        onClick={() => void inspectOrCheck(current())}>Allow one model check</Button>
    </>}</Show>
    <Show when={working() || message()}><p role="status">{working() ? "Checking…" : message()}</p></Show>
  </>;
  if (inline) return actions();
  return <Show when={props.selectedModel} fallback={
    <ProfileDisclosure title="Check an unlisted model">
      <ProfileSelect label="Provider to check" value={providerKey()} disabled={working() || props.disabled}
        options={props.providers.map(p => ({ value: key(p), label: providerDisplayName(p.providerId, p.providerPluginId) }))}
        onChange={setProviderKey} />
      <ProfileTextField label="Exact model ID" value={modelId()} maxLength={255} disabled={working() || props.disabled}
        onChange={setModelId} />
      {actions()}
    </ProfileDisclosure>
  }>
    <div class="profile-editor-fields__column">
      <ProfileSelect label="Input support to check" value={mode()} placeholder="No shared tool mode"
        disabled={!mode() || working() || props.disabled} options={functionToolInputOptions(undefined, available())}
        onChange={value => props.onModeChange?.(value as FunctionToolExecutionProfile)} />
      {actions()}
      <Show when={mode() && !review() && !working() && !message()}>
        <p class="profile-wizard__hint">{target() ? "Check whether this model can use tools from apps and connections."
          : "Choose an inference provider and enter an exact model ID to check tool support."}</p>
      </Show>
    </div>
  </Show>;
}
