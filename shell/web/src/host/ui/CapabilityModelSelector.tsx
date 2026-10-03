import { Button, Combobox, Icon, Select } from "@brane-uikit";
import { Show, createEffect, createMemo, createSignal, onCleanup, onMount, untrack } from "solid-js";
import type { AgenticProvider, AgenticProviderCatalog, AgenticViewOperations, ModelOption } from "../../contracts/agents/agentic";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { discoverInferenceModels, modelOptionChoice } from "../models/discovery";
import { UiAsyncButton } from "./UiPrimitives";
import { providerDisplayName, providerOptionLabel } from "./providerLabels";

export interface CapabilityModelOptionsOperations {
  listProviders(options?: { signal?: AbortSignal }): Promise<AgenticProviderCatalog>;
  listModelOptions: AgenticViewOperations["listModelOptions"];
  listProviderAccountModels: AgenticViewOperations["listProviderAccountModels"];
  listEmbeddingModelOptions: AgenticViewOperations["listEmbeddingModelOptions"];
}

export type ModelSelectorCapability = "model.infer" | "model.embed";

function object(value: JsonValue | undefined): value is Record<string, JsonValue> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/** The inert SDK annotation selects a capability, never a concrete provider or field name. */
export function modelSelectorCapability(field: Record<string, JsonValue>): ModelSelectorCapability | undefined {
  const annotation = field["x-branespace-options"];
  if (!object(annotation) || Object.keys(annotation).length !== 3 ||
      annotation.kind !== "capability-model-selector" || annotation.cardinality !== "one" ||
      (annotation.capability !== "model.infer" && annotation.capability !== "model.embed") ||
      field.type !== "object" || field.additionalProperties !== false ||
      !object(field.properties) || Object.keys(field.properties).length !== 2 ||
      !Array.isArray(field.required) || field.required.length !== 2 ||
      !field.required.includes("provider_id") || !field.required.includes("model_id") ||
      !object(field.properties.provider_id) || field.properties.provider_id.type !== "string" ||
      !object(field.properties.model_id) || field.properties.model_id.type !== "string") return;
  return annotation.capability;
}

interface Choice { value: string; label: string; description?: string; disabled?: boolean }

export function CapabilityModelSelector(props: {
  label: string;
  description?: string;
  capability: ModelSelectorCapability;
  required: boolean;
  value: JsonValue | undefined;
  operations: CapabilityModelOptionsOperations;
  disabled?: boolean;
  onChange(value: JsonValue | undefined): void;
}) {
  let root!: HTMLFieldSetElement;
  let modelInput: HTMLInputElement | undefined;
  let outside = false;
  let providerController: AbortController | undefined;
  let modelController: AbortController | undefined;
  const [owner, setOwner] = createSignal<HTMLElement>();
  const [providers, setProviders] = createSignal<readonly AgenticProvider[]>([]);
  const [providersLoaded, setProvidersLoaded] = createSignal(false);
  const [providersBusy, setProvidersBusy] = createSignal(false);
  const [models, setModels] = createSignal<readonly ModelOption[]>([]);
  const [modelsBusy, setModelsBusy] = createSignal(false);
  const [notice, setNotice] = createSignal<string>();
  const [touched, setTouched] = createSignal(false);
  const [query, setQuery] = createSignal("");
  const [modelSearchActive, setModelSearchActive] = createSignal(false);
  const providerId = createMemo(() => object(props.value) && typeof props.value.provider_id === "string" ? props.value.provider_id : "");
  const modelId = () => object(props.value) && typeof props.value.model_id === "string" ? props.value.model_id : "";
  const currentProvider = () => providers().find(provider => provider.providerId === providerId());
  const providerOptions = createMemo<Choice[]>(() => {
    const choices = providers().map(provider => ({ value: provider.providerId, label: providerOptionLabel(provider, providers()) }));
    return providerId() && !choices.some(choice => choice.value === providerId())
      ? [{ value: providerId(), label: `${providerDisplayName(providerId(), providerId())} (unavailable)`, disabled: true }, ...choices] : choices;
  });
  const modelOptions = createMemo<Choice[]>(() => {
    const choices: Choice[] = models().map(modelOptionChoice);
    for (const candidate of [modelId(), query().trim()]) {
      if (candidate && !choices.some(choice => choice.value === candidate))
        choices.push({ value: candidate, label: candidate, description: "Exact model ID · compatibility unconfirmed" });
    }
    return choices;
  });
  const issue = () => {
    if (providersLoaded() && providerId() && !currentProvider()) return "The saved provider is unavailable for this capability.";
    if (models().some(model => model.modelId === modelId() && modelOptionChoice(model).disabled))
      return "The saved model is unavailable. Choose an available model or review the provider connection.";
    if (touched() && (props.required || props.value !== undefined) && (!providerId() || !modelId()))
      return "Choose a provider and model.";
  };

  onMount(() => setOwner(root.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]') ?? root));
  onCleanup(() => { providerController?.abort(); modelController?.abort(); providerController = undefined; modelController = undefined; });
  createEffect(() => { const operations = props.operations; const capability = props.capability; untrack(() => void loadProviders(operations, capability)); });
  createEffect(() => {
    providerId(); props.capability; props.operations;
    modelController?.abort(); modelController = undefined;
    setModels([]); setQuery(""); setModelSearchActive(false); setModelsBusy(false); setNotice(undefined);
  });
  createEffect(() => modelInput?.setCustomValidity(issue() ?? ""));

  async function loadProviders(operations = props.operations, capability = props.capability) {
    providerController?.abort();
    const controller = new AbortController(); providerController = controller;
    const timer = window.setTimeout(() => controller.abort(), 15_000);
    setProvidersBusy(true); setProvidersLoaded(false); setProviders([]); setNotice(undefined);
    try {
      const catalog = await operations.listProviders({ signal: controller.signal });
      if (controller.signal.aborted || providerController !== controller) return;
      if (!catalog.runtimeStarted || catalog.lifecycleError || catalog.activationError) throw new Error("catalog_unavailable");
      setProviders((capability === "model.infer" ? catalog.modelProviders : catalog.embeddingProviders)
        .filter(provider => provider.capabilityName === capability));
      setProvidersLoaded(true);
    } catch {
      if (providerController === controller) setNotice("Providers could not be read. Refresh providers to try again.");
    } finally {
      window.clearTimeout(timer);
      if (providerController === controller) setProvidersBusy(false);
    }
  }

  async function fetchModels() {
    const provider = currentProvider();
    if (props.disabled || modelsBusy() || !provider) return;
    modelController?.abort();
    const controller = new AbortController(); modelController = controller;
    const capability = props.capability;
    const timer = window.setTimeout(() => controller.abort(), 15_000);
    setModelsBusy(true); setNotice(undefined);
    try {
      const result = await (capability === "model.infer"
        ? discoverInferenceModels(props.operations, provider.providerId, controller.signal)
        : props.operations.listEmbeddingModelOptions(provider.providerId, { signal: controller.signal }));
      if (controller.signal.aborted || modelController !== controller) return;
      if (result.state !== "ready" || result.requestedProviderId !== provider.providerId || result.providerId !== provider.providerId ||
          result.providerPluginId !== provider.providerPluginId || result.capabilityName !== capability) throw new Error("options_unavailable");
      setModels(result.options);
      if ("warning" in result && typeof result.warning === "string") setNotice(result.warning);
    } catch {
      if (modelController === controller) {
        setModels([]);
        setNotice("Models could not be fetched. Check the provider connection, then try again, or enter an exact model ID. Your saved selection has been kept.");
      }
    } finally {
      window.clearTimeout(timer);
      if (modelController === controller) setModelsBusy(false);
    }
  }

  return <fieldset ref={root} class="schema-model-selector" disabled={props.disabled}>
    <legend class="br-label">{props.label}{props.required ? " *" : ""}</legend>
    <Show when={props.description}><p class="schema-field__description">{props.description}</p></Show>
    <div class="schema-model-selector__fields">
      <Select<Choice> class="br-field" options={providerOptions()} optionValue={option => `model-provider:${encodeURIComponent(option.value)}`} optionTextValue="label" optionDisabled="disabled"
        value={providerOptions().find(option => option.value === providerId()) ?? null} disallowEmptySelection
        onChange={option => { if (!props.disabled && option && !option.disabled && option.value !== providerId()) {
          setTouched(true); props.onChange({ provider_id: option.value, model_id: "" });
        } }}
        disabled={props.disabled || providersBusy()} required={props.required || props.value !== undefined} placeholder="Choose provider…" placement="bottom-start" sameWidth
        itemComponent={item => <Select.Item item={item.item} class="br-menu-item" data-value={item.item.rawValue.value}>
          <Select.ItemLabel>{item.item.rawValue.label}</Select.ItemLabel><Select.ItemIndicator><Icon name="check" /></Select.ItemIndicator>
        </Select.Item>}>
        <Select.Label class="br-label">Provider</Select.Label>
        <Select.Trigger class="br-select" aria-label={`${props.label} provider`}><Select.Value<Choice>>{state => state.selectedOption()?.label}</Select.Value><Select.Icon><Icon name="chevron" /></Select.Icon></Select.Trigger>
        <Select.Portal mount={owner()}><Select.Content class="br-popup br-select-popup"><Select.Listbox class="br-listbox" /></Select.Content></Select.Portal>
      </Select>
      <Combobox<Choice> class="br-field" options={modelOptions()} optionValue={option => `model:${encodeURIComponent(option.value)}`} optionTextValue="label" optionLabel="label" optionDisabled="disabled"
        value={modelOptions().find(option => option.value === modelId()) ?? null}
        onChange={option => { if (!props.disabled && currentProvider() && option && !option.disabled) {
          setModelSearchActive(false); props.onChange({ provider_id: providerId(), model_id: option.value });
        } }} onInputChange={setQuery}
        disabled={props.disabled || !currentProvider()} required={props.required || props.value !== undefined} validationState={issue() ? "invalid" : "valid"}
        placeholder="Fetch models or enter an exact model ID…" triggerMode="focus" allowsEmptyCollection placement="bottom-start" sameWidth
        onOpenChange={open => { if (open) outside = false; else setModelSearchActive(false); }}
        defaultFilter={(item, query) => (!modelSearchActive() && query === modelId()) || item.label.toLowerCase().includes(query.toLowerCase())}
        itemComponent={item => <Combobox.Item item={item.item} class="br-menu-item" data-value={item.item.rawValue.value}>
          <Combobox.ItemLabel>{item.item.rawValue.label}<Show when={item.item.rawValue.description}>{description => <> · {description()}</>}</Show></Combobox.ItemLabel><Combobox.ItemIndicator><Icon name="check" /></Combobox.ItemIndicator>
        </Combobox.Item>}>
        <Combobox.Label class="br-label">Model</Combobox.Label>
        <Combobox.Control class="br-combobox"><Combobox.Input ref={modelInput} class="br-combobox__input" aria-label={`${props.label} model`} onBlur={() => setTouched(true)}
          onInput={event => { if (!props.disabled && currentProvider()) {
            setModelSearchActive(true); props.onChange({ provider_id: providerId(), model_id: event.currentTarget.value });
          } }} />
          <Combobox.Trigger class="br-combobox__trigger" aria-label={`Show ${props.label.toLowerCase()} models`}><Icon name="chevron" /></Combobox.Trigger></Combobox.Control>
        <Combobox.ErrorMessage class="br-error">{issue()}</Combobox.ErrorMessage>
        <Combobox.Portal mount={owner()}><Combobox.Content class="br-popup br-select-popup" onInteractOutside={event => { if (!event.defaultPrevented) outside = true; }}
          onCloseAutoFocus={event => { if (outside) event.preventDefault(); }}><Combobox.Listbox class="br-listbox" /></Combobox.Content></Combobox.Portal>
      </Combobox>
    </div>
    <div class="schema-model-selector__actions">
      <UiAsyncButton variant="secondary" type="button" disabled={props.disabled || modelsBusy() || !currentProvider() || providersBusy()} onClick={fetchModels}>Fetch models</UiAsyncButton>
      <UiAsyncButton variant="quiet" type="button" disabled={props.disabled || providersBusy() || modelsBusy()} onClick={() => loadProviders()}>Refresh providers</UiAsyncButton>
      <Show when={!props.required && props.value !== undefined}><Button variant="quiet" type="button" disabled={props.disabled} onClick={() => props.onChange(undefined)}>Clear selection</Button></Show>
    </div>
    <Show when={notice()}>{message => <p class="schema-field__description" role="status">{message()}</p>}</Show>
  </fieldset>;
}
