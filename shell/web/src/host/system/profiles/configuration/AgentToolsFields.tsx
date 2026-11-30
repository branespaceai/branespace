import { Button } from "@brane-uikit";
import { Show, createEffect, createSignal, on, onCleanup } from "solid-js";
import { startRequestDeadline } from "../../../../bridge/transport/apiClient";
import {
  TEXT_FUNCTION_TOOLS, FunctionToolOptionsReadError,
  type AgentToolSelection, type FunctionToolExecutionProfile, type FunctionToolOptions,
} from "../../../../contracts/functionTools/functionTools";
import type { FunctionToolProfileServices } from "../functionTools/functionToolProfilesController";
import { FunctionToolCatalogPicker, type SelectedFunctionCatalog } from "../functionTools/FunctionToolCatalogPicker";
import { FunctionToolSelectionFields, reconcileFunctionToolSelection, type SelectedFunctionTool } from "../functionTools/FunctionToolSelectionFields";
import { ProfileDisclosure, ProfileSelect } from "./ProfileControls";
import { UiAlert } from "../../../ui/UiPrimitives";
import { defaultToolInputModes, functionToolInputOptions, toolModelsForAgent } from "./functionToolInputSupport";

export interface AgentToolsDraft {
  readonly selection?: AgentToolSelection;
  readonly names: readonly string[];
  readonly issue?: string;
  readonly prepare?: () => Promise<boolean>;
}

/** Adds tools without changing the no-tools execution path or discarding other profile fields. */
export function AgentToolsFields(props: {
  readonly services?: FunctionToolProfileServices;
  readonly agentProviderId: string;
  readonly modelProviderId: string;
  readonly modelId: string;
  readonly reviewedInput?: { readonly mode: FunctionToolExecutionProfile };
  readonly presetId?: string;
  readonly presetRevision?: string;
  readonly disabled: boolean;
  readonly onChange: (draft: AgentToolsDraft) => void;
  readonly onChooseModel?: () => void;
  readonly onReviewModel?: (mode: FunctionToolExecutionProfile) => void;
  readonly onBusyChange: (busy: boolean) => void;
}) {
  const [selectedInputMode, setSelectedInputMode] = createSignal<FunctionToolExecutionProfile>();
  const [compatibleMode, setCompatibleMode] = createSignal<FunctionToolExecutionProfile>();
  const profile = () => selectedInputMode() ?? compatibleMode();
  const [catalogs, setCatalogs] = createSignal<readonly SelectedFunctionCatalog[]>([]);
  const [selected, setSelected] = createSignal<readonly SelectedFunctionTool[]>([]);
  const [options, setOptions] = createSignal<FunctionToolOptions>();
  const [loading, setLoading] = createSignal(false);
  const [catalogBusy, setCatalogBusy] = createSignal(false);
  const [incompatible, setIncompatible] = createSignal<{ engineSupported: boolean; example?: string }>();
  const [error, setError] = createSignal<string>();
  const [expires, setExpires] = createSignal(0);
  const [now, setNow] = createSignal(Date.now());
  let read: AbortController | undefined;
  let disposed = false;
  const clock = window.setInterval(() => setNow(Date.now()), 1_000);
  const fresh = () => !!options() && now() < expires();
  createEffect(() => {
    props.services; props.agentProviderId; props.modelProviderId; props.modelId;
    props.presetId; props.presetRevision; selectedInputMode(); catalogs();
    read?.abort(); read = undefined;
    setLoading(false); setOptions(undefined); setExpires(0); setError(undefined); setIncompatible(undefined);
    setSelected((items) => items.map((item) => ({ ...item, current: false })));
  });
  createEffect(() => props.onBusyChange(loading() || catalogBusy()));
  createEffect(() => {
    const valid = selected().every((item) => item.current);
    const executionProfile = profile();
    props.onChange({
      names: selected().map((item) => item.option.publicName),
      prepare: async () => {
        if (!selected().length) return true;
        if ((!options() || Date.now() >= expires()) && !await loadTools(true)) return false;
        return fresh() && selected().every((item) => item.current);
      },
      issue: selected().length && !valid
        ? "Load and review your selected tools, or remove tools you no longer need."
        : undefined,
      selection: executionProfile && selected().length && valid && fresh() ? {
        executionProfile, snapshotId: options()!.snapshotId,
        bindingIds: selected().map((item) => item.option.bindingId),
      } : undefined,
    });
  });
  createEffect(on(() => [props.services?.profiles, props.agentProviderId, props.modelProviderId, props.modelId, props.reviewedInput], () => {
    if (props.reviewedInput) setSelectedInputMode(props.reviewedInput.mode);
    setCompatibleMode(undefined);
    queueMicrotask(() => {
      if (!disposed && !catalogBusy() && props.agentProviderId && props.modelProviderId && props.modelId) void loadTools();
    });
  }));
  onCleanup(() => { disposed = true; read?.abort(); window.clearInterval(clock); props.onBusyChange(false); });

  function connectionReady() {
    const included = catalogs();
    queueMicrotask(() => { if (!disposed && catalogs() === included) void loadTools(); });
  }

  async function loadTools(forSave = false) {
    const operations = props.services?.profiles;
    if (!operations || props.disabled || loading() || catalogBusy()) return;
    const included = catalogs().filter((catalog) => !forSave || selected().some((item) =>
      item.option.sourceClass === "remote_mcp" && item.option.sourceId === catalog.sourceId &&
      (item.option.connectionId === null || item.option.connectionId === catalog.connectionId)));
    const active = (read = new AbortController());
    let clearDeadline = () => {};
    setLoading(true); setExpires(0); setError(undefined); setIncompatible(undefined);
    try {
      const explicitMode = selectedInputMode();
      const modes = explicitMode ? [explicitMode] : defaultToolInputModes;
      for (const mode of modes) {
        clearDeadline();
        clearDeadline = startRequestDeadline(active, 8_000);
        const choices = await operations.listFunctionToolCompositionOptions({ executionProfile: mode, signal: active.signal });
        if (read !== active || active.signal.aborted) return;
        const engineSupported = choices.agentOptions.some(item => item.providerId === props.agentProviderId);
        const providerModels = toolModelsForAgent(choices, props.agentProviderId).filter(item => item.providerId === props.modelProviderId);
        if (engineSupported && providerModels.some(item => item.modelId === props.modelId)) {
          setCompatibleMode(mode);
          break;
        }
        if (mode === modes[modes.length - 1]) {
          setIncompatible({ engineSupported, example: engineSupported ? providerModels[0]?.modelId : undefined });
          return;
        }
      }
      // Each read gets its own deadline; model discovery must not consume the tool list's time.
      const executionProfile = profile();
      if (!executionProfile) return;
      clearDeadline();
      clearDeadline = startRequestDeadline(active, 8_000);
      const result = await operations.listFunctionToolOptions({
        executionProfile, modelProviderId: props.modelProviderId, modelId: props.modelId,
        presetId: props.presetId, presetRevision: props.presetRevision,
        remoteCatalogOperationIds: included.map((item) => item.operationId), signal: active.signal,
      });
      if (read !== active || active.signal.aborted) return;
      if (result.options.some((item) => item.sourceClass === "remote_mcp" &&
          !included.some((catalog) => item.sourceId === catalog.sourceId &&
            item.connectionId === catalog.connectionId && item.catalogOperationId === catalog.operationId)))
        throw new Error("Catalog selection changed.");
      setOptions(result); setExpires(Date.now() + result.expiresInSeconds * 1_000); setNow(Date.now());
      setSelected((items) => reconcileFunctionToolSelection(items, result.options));
      return true;
    } catch (failure) {
      if (read === active) setError(active.signal.aborted
        ? "Loading tool options timed out. Try again."
        : failure instanceof FunctionToolOptionsReadError
        ? "A selected connection’s tool list has expired or changed. Load that connection’s tools below, then review your selections."
        : "Tool options could not be loaded. Check the selected model and connections, then try again.");
    } finally {
      clearDeadline();
      if (read === active) {
        if (active.signal.aborted && !error()) setError("Loading tool options timed out. Try again.");
        read = undefined; setLoading(false);
      }
    }
  }

  return <Show when={props.services?.profiles} fallback={<p class="system-muted">Tool management is unavailable in this connection. You can save this Agent profile and add tools later.</p>}>
    <Show when={incompatible()}>{issue => <>
      <p role="status">{issue().engineSupported
        ? `Branespace hasn’t confirmed tools from apps or connections for ${props.modelId} with these conversation inputs.`
        : "This agent engine doesn’t offer tools from apps or connections with these conversation inputs."}
        {issue().example && ` Your provider lists ${issue().example} for these tools.`} You can skip these tools.</p>
      <Show when={issue().engineSupported && props.onReviewModel}><Button type="button" variant="secondary"
        onClick={() => props.onReviewModel?.(selectedInputMode() ?? defaultToolInputModes[0]!)}>Review this model</Button></Show>
      <Show when={props.onChooseModel}><Button type="button" variant="secondary" onClick={() => props.onChooseModel?.()}>
        {issue().engineSupported ? "Choose a compatible chat model" : "Choose a compatible engine"}
      </Button></Show>
    </>}</Show>
    <Show when={error()}>{(message) => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <div hidden={Boolean(incompatible())}>
      <FunctionToolCatalogPicker services={props.services} selected={catalogs()}
        selectedTools={selected().filter(item => item.option.sourceClass === "remote_mcp").map(item => item.option)}
        disabled={props.disabled || loading()} onChange={setCatalogs} onBusyChange={setCatalogBusy} onReady={connectionReady} />
      <FunctionToolSelectionFields options={options()} catalogs={catalogs()} selected={selected()}
        fresh={fresh()} disabled={props.disabled || catalogBusy()} loading={loading()}
        canLoad={!!props.agentProviderId && !!props.modelProviderId && !!props.modelId}
        onLoad={() => void loadTools()} onChange={setSelected} />
    </div>
    <ProfileDisclosure title="Conversation inputs" class="function-tool-input-options" open={profile() === TEXT_FUNCTION_TOOLS}>
    <div class="profile-editor-fields">
      <ProfileSelect label="Conversation inputs for tools" value={profile() ?? ""} disabled={props.disabled || loading() || catalogBusy()}
        options={functionToolInputOptions()}
        description={profile() === TEXT_FUNCTION_TOOLS ? "With text only, the agent can list filenames but can’t inspect images. Choose a file-capable input mode for visual inspection." : undefined}
        onChange={value => setSelectedInputMode(value as FunctionToolExecutionProfile)} />
    </div>
    </ProfileDisclosure>
  </Show>;
}
