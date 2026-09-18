import { Show, createEffect, createSignal, onCleanup, onMount } from "solid-js";
import {
  TEXT_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  type AgentToolSelection, type FunctionToolExecutionProfile, type FunctionToolOptions,
} from "../../../../contracts/functionTools/functionTools";
import type { FunctionToolProfileServices } from "../functionTools/functionToolProfilesController";
import { FunctionToolCatalogPicker, type SelectedFunctionCatalog } from "../functionTools/FunctionToolCatalogPicker";
import { FunctionToolSelectionFields, reconcileFunctionToolSelection, type SelectedFunctionTool } from "../functionTools/FunctionToolSelectionFields";
import { ProfileFieldLabel } from "./ProfileWizard";
import { UiAlert, UiLoadingIndicator } from "../../../ui/UiPrimitives";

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
  readonly presetId?: string;
  readonly presetRevision?: string;
  readonly disabled: boolean;
  readonly onChange: (draft: AgentToolsDraft) => void;
  readonly onBusyChange: (busy: boolean) => void;
}) {
  const [profile, setProfile] = createSignal<FunctionToolExecutionProfile>(TEXT_FUNCTION_TOOLS);
  const [catalogs, setCatalogs] = createSignal<readonly SelectedFunctionCatalog[]>([]);
  const [selected, setSelected] = createSignal<readonly SelectedFunctionTool[]>([]);
  const [options, setOptions] = createSignal<FunctionToolOptions>();
  const [loading, setLoading] = createSignal(false);
  const [catalogBusy, setCatalogBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [expires, setExpires] = createSignal(0);
  const [now, setNow] = createSignal(Date.now());
  let read: AbortController | undefined;
  let disposed = false;
  const clock = window.setInterval(() => setNow(Date.now()), 1_000);
  const fresh = () => !!options() && now() < expires();
  createEffect(() => {
    props.services; props.agentProviderId; props.modelProviderId; props.modelId;
    props.presetId; props.presetRevision; profile(); catalogs();
    read?.abort(); read = undefined;
    setLoading(false); setOptions(undefined); setExpires(0); setError(undefined);
    setSelected((items) => items.map((item) => ({ ...item, current: false })));
  });
  createEffect(() => props.onBusyChange(loading() || catalogBusy()));
  createEffect(() => {
    const valid = selected().every((item) => item.current);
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
      selection: selected().length && valid && fresh() ? {
        executionProfile: profile(), snapshotId: options()!.snapshotId,
        bindingIds: selected().map((item) => item.option.bindingId),
      } : undefined,
    });
  });
  onMount(() => queueMicrotask(() => { if (!disposed && !catalogBusy()) void loadTools(); }));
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
    const timer = window.setTimeout(() => active.abort(), 8_000);
    setLoading(true); setExpires(0); setError(undefined);
    try {
      const choices = await operations.listFunctionToolCompositionOptions({
        executionProfile: profile(), signal: active.signal,
      });
      if (read !== active || active.signal.aborted) return;
      if (!choices.agentOptions.some((item) => item.providerId === props.agentProviderId) ||
          !choices.modelOptions.some((item) => item.providerId === props.modelProviderId && item.modelId === props.modelId)) {
        setError("The selected engine or model does not support these tools and conversation inputs. Choose a compatible engine and model in Agent & model.");
        return;
      }
      const result = await operations.listFunctionToolOptions({
        executionProfile: profile(), modelProviderId: props.modelProviderId, modelId: props.modelId,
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
    } catch {
      if (read === active) setError("Tool options could not be loaded. Check the selected model and connections, then try again.");
    } finally {
      window.clearTimeout(timer);
      if (read === active) {
        if (active.signal.aborted && !error()) setError("Loading tool options timed out. Try again.");
        read = undefined; setLoading(false);
      }
    }
  }

  return <Show when={props.services?.profiles} fallback={<p class="system-muted">Tool management is unavailable in this connection. You can save this Agent profile and add tools later.</p>}>
    <Show when={error()}>{(message) => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <Show when={loading()}><UiLoadingIndicator label="Loading compatible tools…" variant="linear" /></Show>
    <FunctionToolCatalogPicker services={props.services} selected={catalogs()}
      disabled={props.disabled || loading()} onChange={setCatalogs} onBusyChange={setCatalogBusy} onReady={connectionReady} />
    <FunctionToolSelectionFields options={options()} catalogs={catalogs()} selected={selected()}
      fresh={fresh()} disabled={props.disabled || catalogBusy()} loading={loading()}
      canLoad={!!props.agentProviderId && !!props.modelProviderId && !!props.modelId}
      onLoad={() => void loadTools()} onChange={setSelected} />
    <details class="function-tool-input-options"><summary>Conversation inputs</summary>
    <div class="profile-editor-fields">
      <label><ProfileFieldLabel label="Conversation inputs for tools" help="Choose messages alone or optional file attachments. The engine and model must support the chosen inputs." />
        <select aria-label="Conversation inputs for tools" value={profile()} disabled={props.disabled || loading() || catalogBusy()}
          onChange={(event) => setProfile(event.currentTarget.value as FunctionToolExecutionProfile)}>
          <option value={TEXT_FUNCTION_TOOLS}>Messages</option>
          <option value={OPTIONAL_CONTEXT_FUNCTION_TOOLS}>Files optional</option>
        </select>
      </label>
    </div>
    </details>
  </Show>;
}
