import { Button } from "@brane-uikit";
import { Show, createEffect, createSignal, on, onCleanup, type JSX } from "solid-js";
import { startRequestDeadline } from "../../../../bridge/transport/apiClient";
import {
  TEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS, FunctionToolOptionsReadError,
  type AgentToolSelection, type FunctionToolExecutionProfile, type FunctionToolOptions,
} from "../../../../contracts/functionTools/functionTools";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";
import type { FunctionToolProfileServices } from "../functionTools/functionToolProfilesController";
import { FunctionToolCatalogPicker, type SelectedFunctionCatalog } from "../functionTools/FunctionToolCatalogPicker";
import { FunctionToolSelectionFields, reconcileFunctionToolSelection, type SelectedFunctionTool } from "../functionTools/FunctionToolSelectionFields";
import { ProfileCheckbox, ProfileDisclosure, ProfileSelect } from "./ProfileControls";
import { UiAlert } from "../../../ui/UiPrimitives";
import { defaultToolInputModes, functionToolInputLabel, functionToolInputOptions, registeredToolModes, toolModelsForAgent } from "./functionToolInputSupport";

export interface AgentToolsDraft {
  readonly selection?: AgentToolSelection;
  readonly names: readonly string[];
  readonly issue?: string;
  readonly prepare?: () => Promise<boolean>;
}

/** Keep ordinary Agents unchanged unless the user selects tools or opts into Unified. */
export function AgentToolsFields(props: {
  readonly services?: FunctionToolProfileServices;
  readonly providers?: AgenticProviderCatalog;
  readonly agentProviderId: string;
  readonly modelProviderId: string;
  readonly modelId: string;
  readonly hasNativeTools?: boolean;
  readonly input?: { readonly mode: FunctionToolExecutionProfile; readonly checkedGeneration?: string };
  readonly onInputChange?: (mode: FunctionToolExecutionProfile) => void;
  readonly active?: boolean;
  readonly presetId?: string;
  readonly presetRevision?: string;
  readonly disabled: boolean;
  readonly onChange: (draft: AgentToolsDraft) => void;
  readonly onChooseModel?: () => void;
  readonly renderModelCheck?: (mode: FunctionToolExecutionProfile, generation: string) => JSX.Element;
  readonly onBusyChange: (busy: boolean) => void;
}) {
  const [localMode, setLocalMode] = createSignal<FunctionToolExecutionProfile>();
  const selectedInputMode = () => props.input?.mode ?? localMode();
  const [suggestedMode, setSuggestedMode] = createSignal<FunctionToolExecutionProfile>();
  const profile = () => selectedInputMode() ?? suggestedMode();
  const [catalogs, setCatalogs] = createSignal<readonly SelectedFunctionCatalog[]>([]);
  const [selected, setSelected] = createSignal<readonly SelectedFunctionTool[]>([]);
  // Model checks and automatic suggestions can also supply a mode. Only a
  // choice in this editor opts an Agent with no bindings into app conversations.
  const [keepUnified, setKeepUnified] = createSignal(false);
  const needsSnapshot = () => selected().length > 0 || (keepUnified() && selectedInputMode() === UNIFIED_FUNCTION_TOOLS);
  function chooseMode(mode: FunctionToolExecutionProfile) {
    if (selectedInputMode() !== mode) (props.onInputChange ?? setLocalMode)(mode);
    setKeepUnified(mode === UNIFIED_FUNCTION_TOOLS);
  }
  createEffect(() => { if (selectedInputMode() !== UNIFIED_FUNCTION_TOOLS) setKeepUnified(false); });
  const [options, setOptions] = createSignal<FunctionToolOptions>();
  const [loading, setLoading] = createSignal(false);
  const [catalogBusy, setCatalogBusy] = createSignal(false);
  const [generation, setGeneration] = createSignal<string>();
  const checkedHere = () => !!generation() && props.input?.checkedGeneration === generation();
  const canLoad = () => !!props.agentProviderId && !!props.modelProviderId && !!props.modelId;
  const registered = () => registeredToolModes(props.providers, generation(), props.agentProviderId, props.modelProviderId);
  const inputOptions = () => functionToolInputOptions(undefined, registered());
  const [incompatible, setIncompatible] = createSignal<FunctionToolExecutionProfile | "engine" | "provider">();
  const [error, setError] = createSignal<string>();
  const [expires, setExpires] = createSignal(0);
  const [now, setNow] = createSignal(Date.now());
  let read: AbortController | undefined;
  let disposed = false;
  const clock = window.setInterval(() => setNow(Date.now()), 1_000);
  const fresh = () => !!options() && now() < expires();
  createEffect(() => {
    props.services; props.providers; props.agentProviderId; props.modelProviderId; props.modelId;
    props.presetId; props.presetRevision; props.hasNativeTools; props.input; localMode(); catalogs();
    read?.abort(); read = undefined;
    setLoading(false); setOptions(undefined); setExpires(0); setError(undefined); setIncompatible(undefined);
    setSelected((items) => items.map((item) => ({ ...item, current: false })));
  });
  createEffect(() => props.onBusyChange(loading() || catalogBusy()));
  createEffect(() => {
    const valid = selected().every((item) => item.current);
    const executionProfile = profile();
    const requested = needsSnapshot();
    props.onChange({
      names: selected().map((item) => item.option.publicName),
      prepare: async () => {
        if (disposed || requested !== needsSnapshot()) return false;
        if (!requested) return true;
        if ((!options() || Date.now() >= expires()) && !await loadTools(true)) return false;
        return !disposed && needsSnapshot() && executionProfile === profile() && fresh() && selected().every((item) => item.current);
      },
      issue: !valid
        ? "Load and review your selected tools, or remove tools you no longer need."
        : keepUnified() && (incompatible() || error())
        ? "Refresh availability or turn off Unified inputs under Conversation inputs."
        : undefined,
      selection: executionProfile && requested && valid && fresh() ? {
        executionProfile, snapshotId: options()!.snapshotId,
        bindingIds: selected().map((item) => item.option.bindingId),
      } : undefined,
    });
  });
  createEffect(on(() => [props.services?.profiles, props.providers, props.agentProviderId, props.modelProviderId,
    props.modelId, props.input, localMode(), props.hasNativeTools, props.active], () => {
    if (!fresh()) setSuggestedMode(undefined);
    queueMicrotask(() => {
      if (!disposed && props.active !== false && canLoad() && !fresh()) void loadTools();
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
      const defaults: readonly FunctionToolExecutionProfile[] = props.hasNativeTools
        ? [UNIFIED_FUNCTION_TOOLS, ...defaultToolInputModes] : defaultToolInputModes;
      const modes = explicitMode ? [explicitMode] :
        new Set<FunctionToolExecutionProfile>([...defaults, UNIFIED_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS]);
      let current: string | undefined;
      let executionProfile: FunctionToolExecutionProfile | undefined;
      let reviewMode: FunctionToolExecutionProfile | undefined;
      let fallback: FunctionToolExecutionProfile | undefined;
      for (const mode of modes) {
        if (current && !(registered() ?? defaults).includes(mode)) continue;
        clearDeadline();
        clearDeadline = startRequestDeadline(active, 8_000);
        const choices = await operations.listFunctionToolCompositionOptions({ executionProfile: mode, signal: active.signal });
        if (read !== active || active.signal.aborted) return;
        if (current && current !== choices.hostGenerationId) throw new Error("The runtime changed.");
        current = choices.hostGenerationId;
        setGeneration(current);
        const providerModels = toolModelsForAgent(choices, props.agentProviderId).filter(item => item.providerId === props.modelProviderId);
        if (providerModels.some(item => item.modelId === props.modelId)) {
          executionProfile = mode;
          break;
        }
        if (choices.agentOptions.some(item => item.providerId === props.agentProviderId)) {
          fallback = mode;
          if (registered()?.includes(mode) ?? providerModels.length > 0) {
            if (!reviewMode || mode === UNIFIED_FUNCTION_TOOLS) reviewMode = mode;
          }
        }
      }
      if (!executionProfile) {
        const issue = reviewMode ?? (!fallback ? "engine" : registered() ? "provider" : fallback);
        if (issue !== "engine" && issue !== "provider") setSuggestedMode(issue);
        setIncompatible(issue);
        return;
      }
      setSuggestedMode(executionProfile);
      // Each read gets its own deadline; model discovery must not consume the tool list's time.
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
    <Show when={incompatible()} keyed>{issue => <>
      <p role="status">{issue === "engine"
        ? "This agent engine doesn’t offer tools from apps or connections with these conversation inputs."
        : issue === "provider" ? "This model provider and agent engine don’t share a tool mode for these inputs."
        : checkedHere() ? "The model check succeeded. Refresh availability to look for tools without running another model check."
        : `“${functionToolInputLabel(issue)}” is selected. Check that ${props.modelId} can use tools from apps and connections.`}
        {" "}{selected().length ? "Remove your selected tools to continue without them."
          : keepUnified() ? "To continue without Unified, clear the checkbox under Conversation inputs."
          : "You can skip these tools."}</p>
      <div class="profile-tool-row__actions">
        {issue !== "engine" && issue !== "provider" && <Show when={props.active !== false && !checkedHere()}>
          {props.renderModelCheck?.(issue, generation()!)}
        </Show>}
        <Button type="button" variant="secondary" disabled={props.disabled} onClick={() => void loadTools()}>Refresh availability</Button>
        <Show when={selected().length}><Button type="button" variant="quiet" disabled={props.disabled}
          onClick={() => setSelected([])}>Remove selected tools</Button></Show>
        <Show when={props.onChooseModel}><Button type="button" variant="quiet" disabled={props.disabled} onClick={() => props.onChooseModel?.()}>
          {issue === "engine" ? "Choose a compatible engine" : "Choose a compatible chat model"}
        </Button></Show>
      </div>
    </>}</Show>
    <Show when={error()}>{(message) => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <div hidden={Boolean(incompatible())}>
      <FunctionToolCatalogPicker services={props.services} selected={catalogs()}
        selectedTools={selected().filter(item => item.option.sourceClass === "remote_mcp").map(item => item.option)}
        disabled={props.disabled || loading()} onChange={setCatalogs} onBusyChange={setCatalogBusy} onReady={connectionReady} />
      <FunctionToolSelectionFields options={options()} catalogs={catalogs()} selected={selected()}
        fresh={fresh()} disabled={props.disabled || catalogBusy()} loading={loading()}
        canLoad={canLoad()}
        onLoad={() => void loadTools()} onChange={setSelected} />
    </div>
    <ProfileDisclosure title="Conversation inputs" class="function-tool-input-options" open={!!incompatible() || profile() === TEXT_FUNCTION_TOOLS}>
    <div class="profile-editor-fields">
      {/* The select can report its initial value on mount. Only a change is a choice. */}
      <ProfileSelect label="Conversation inputs for tools" value={profile() ?? ""}
        disabled={props.disabled || loading() || catalogBusy() || !inputOptions().length}
        options={inputOptions()}
        description={profile() === TEXT_FUNCTION_TOOLS ? "With text only, the agent can list filenames but can’t inspect images." : undefined}
        onChange={value => { if (value !== selectedInputMode()) chooseMode(value as FunctionToolExecutionProfile); }} />
      <Show when={profile() === UNIFIED_FUNCTION_TOOLS && !selected().length}>
        <ProfileCheckbox label="Use Unified inputs for app conversations without adding tools"
          checked={keepUnified()} disabled={props.disabled || loading() || catalogBusy()}
          onChange={checked => checked ? chooseMode(UNIFIED_FUNCTION_TOOLS) : setKeepUnified(false)} />
      </Show>
    </div>
    </ProfileDisclosure>
  </Show>;
}
