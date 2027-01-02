import type { RuntimeSetupOperations, RuntimeSetupStatus } from "../../../contracts/onboarding/runtimeSetup";
import { Accordion, Button, Checkbox, Icon, Progress, TextField } from "@brane-uikit";
import { For, Show, createUniqueId, createSignal, onMount, onCleanup } from "solid-js";
import type { OnboardingProviderStatus, OnboardingSnapshot } from "../../../contracts/onboarding/onboarding";
import { ollamaSetupHint, type ProviderModelOption, type ProviderSelection } from "./providerSelection";
import { SchemaFields } from "../../ui/SchemaFields";
import { UiAlert } from "../../ui/UiPrimitives";
import { agentModelHint } from "../../ui/providerLabels";
import { AgentModelGuidance } from "../../ui/AgentModelGuidance";
import { ProviderModelCombobox } from "./ProviderModelCombobox";

export function ProviderSetupTable(props: {
  selection: ProviderSelection;
  snapshot: OnboardingSnapshot;
  busy: boolean;
  selectionLocked?: boolean;
  single?: boolean;
  runtimeSetup?: RuntimeSetupOperations;
  ollamaEmbeddingModel?: string;
  prepareOllamaSetup?: (signal: AbortSignal) => Promise<boolean>;
  useOllamaModels?: (inferenceModel: string, embeddingModel: string) => void;
  discoveringProviderKey?: string;
  discoveryDisabled: (provider: OnboardingProviderStatus) => boolean;
  discover: (key: string) => void;
}) {
  const selection = props.selection;
  const selectionLocked = () => props.selectionLocked ?? props.busy;
  return (
    <div class="onboarding__provider-table-wrap">
      <Show when={selection.unresolvedSaved()}>
        {(saved) => (
          <UiAlert severity="warning" class="onboarding__notice" title={`Saved ${selection.role} provider is unavailable`}>
            <span>
              Saved provider <code>{saved().providerId}</code> (<code>{saved().providerPluginId}</code>) · {selection.label} model ID: <code>{saved().modelId}</code>.{" "}
              Select an available replacement {selection.role} provider below before continuing.
            </span>
          </UiAlert>
        )}
      </Show>
      <table class="onboarding__provider-table">
        <caption class="br-sr-only">{selection.label} providers</caption>
        <thead><tr><th scope="col">Provider</th><th scope="col">Connection</th><Show when={!props.single}><th scope="col">Initial default</th></Show><th scope="col"><span class="br-sr-only">Options</span></th></tr></thead>
        <For each={props.snapshot.providers}>
          {(provider) => {
            const key = provider.providerKey;
            const credentials = Object.entries(provider.connectionSecretRequirements);
            const id = `${selection.role}-options-${createUniqueId()}`;
            const supported = () => provider.supportState === "supported" && selection.providerId(provider) !== null;
            const connectionStatus = () => {
              if (provider.supportState !== "supported") return "Runtime not shipped";
              if (!selection.providerId(provider)) return selection.role === "embedding" ? "Inference only" : "Embeddings only";
              return provider.defaultConnectionAvailable ? "Connection saved" : "Setup needed";
            };
            const checked = () => selection.selected(key);
            const expanded = () => checked() && selection.draft(key).expanded;
            const localSetup = () => selection.role === "inference" && key === "ollama" && supported() && props.runtimeSetup;
            const modelHint = () => props.single ? "" : selection.modelHint(key);
            const otherAddress = () => {
              const address = selection.settings(key).base_url;
              if (!address) return provider.defaultConnectionAvailable;
              try { return typeof address !== "string" || new URL(address).href !== "http://127.0.0.1:11434/"; }
              catch { return true; }
            };
            const modelError = () => {
              const issue = selection.error(key, "modelId");
              return issue && localSetup() && !selection.draft(key).modelId.trim() ? `${issue} ${ollamaSetupHint}` : issue;
            };
            return (
              <tbody classList={{ "is-selected": checked() }}>
                <tr>
                  <th scope="row">
                    <Show when={props.single} fallback={<Checkbox class="br-checkbox" name={`${selection.role}-providers`} value={key}
                      checked={checked()} disabled={selectionLocked() || !supported()}
                      onChange={(value) => selection.toggle(key, value)}>
                      <Checkbox.Input aria-label={`Use ${provider.label} for ${selection.role === "embedding" ? "embeddings" : "inference"}`} />
                      <Checkbox.Control class="br-checkbox__control">
                        <Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator>
                      </Checkbox.Control>
                      <Checkbox.Label>{provider.label}</Checkbox.Label>
                    </Checkbox>}>
                      <label><input type="radio" class="br-native-choice" name="chat-provider" checked={checked()}
                        disabled={selectionLocked() || !supported()} onChange={() => selection.chooseOne(key)} /> {provider.label}</label>
                    </Show>
                  </th>
                  <td><span class="onboarding__provider-kind">{provider.kind === "local" ? "Local runtime" : "Cloud API"}</span>
                    <small>{connectionStatus()}</small>
                  </td>
                  <Show when={!props.single}><td><input type="radio" class="br-native-choice" name={`${selection.role}-default`} value={key}
                    aria-label={`Use ${provider.label} as the initial ${selection.role === "embedding" ? "embedding " : ""}default`}
                    checked={selection.defaultKey() === key} disabled={selectionLocked() || !checked()}
                    onClick={() => selection.setDefault(key)} /></td></Show>
                  <td><Button variant="quiet" size="small" type="button"
                    aria-label={`${expanded() ? "Collapse" : "Expand"} ${provider.label}${selection.role === "embedding" ? " embedding" : ""} options`}
                    aria-expanded={expanded()} aria-controls={id} disabled={selectionLocked() || !checked()}
                    onClick={() => selection.patch(key, { expanded: !expanded() })}>
                    <span class="onboarding__row-chevron" classList={{ "is-expanded": expanded() }}><Icon name="chevron" /></span>
                  </Button></td>
                </tr>
                <Show when={checked()}>
                  <tr hidden={!expanded()}><td colSpan={props.single ? 3 : 4} class="onboarding__provider-options-cell">
                    <div id={id} role="group" aria-label={`${provider.label} ${selection.role} options`} class="onboarding__provider-options">
                      <Show when={localSetup()}>
                        <OllamaSetupPanel operations={props.runtimeSetup!} disabled={props.busy}
                          inferenceModel={(!otherAddress() && selection.draft(key).modelId) || provider.suggestedModelIds[0] || ""}
                          agentModels={props.single || otherAddress() ? undefined : selection.draft(key).options}
                          visibleModelHint={modelHint()}
                          embeddingModel={props.ollamaEmbeddingModel || provider.suggestedEmbeddingModelIds[0] || "qwen3-embedding:0.6b"}
                          cliAvailable={props.snapshot.ollamaCliAvailable} canFetch={!props.discoveryDisabled(provider)}
                          prepare={props.prepareOllamaSetup!} useModels={props.useOllamaModels!} />
                      </Show>
                      <Show when={!selection.sharesConnection(key)}>
                        <For each={credentials}>{([name, requirement]) =>
                          <ProviderCredential label={credentials.length === 1 ? `${selection.label} ${requirement.displayName}` : requirement.displayName}
                            name={name} providerKey={key}
                            selection={selection} required={requirement.required && selection.requiresConnection(key)} disabled={props.busy} />
                        }</For>
                        <Show when={provider.defaultConnectionAvailable && !credentials.length}>
                          <span class="onboarding__provider-help">Unchanged settings reuse the saved connection.</span>
                        </Show>
                        <SchemaFields schema={provider.connectionSettingsSchema} values={selection.settings(key)} disabled={props.busy} showDefaultHints compactHelp
                          onChange={(settings) => { selection.patch(key, { settings }); selection.touch(key, "connection"); }} />
                        <Show when={selection.error(key, "connection")}>{(issue) => <span class="br-error onboarding__provider-issue" role="alert">{issue()}</span>}</Show>
                      </Show>
                      <Show when={selection.sharesConnection(key)}>
                        <span class="onboarding__provider-help">Connection from inference</span>
                      </Show>
                      <div class="onboarding__provider-model">
                        <ProviderModelCombobox role={selection.role} allowManual manual={selection.draft(key).manualModel} onManualChange={(manualModel) => selection.patch(key, { manualModel })} value={selection.draft(key).modelId} options={selection.draft(key).options}
                          suggestions={selection.suggestions(provider)} disabled={props.busy}
                          error={modelError()}
                          help={selection.role === "embedding" ? embeddingHelp(provider, selection) : undefined}
                          helpLabel={`About embedding models for ${provider.label}`}
                          onChange={(value) => selection.setField(key, "modelId", value)} onBlur={() => selection.touch(key, "modelId")}
                          actions={<Button variant="secondary" size="small" type="button" class="system-action ui-async-button" disabled={props.discoveryDisabled(provider)}
                            aria-label={`Fetch ${selection.role} models from ${provider.label}`}
                            aria-busy={props.discoveringProviderKey === key}
                            onClick={() => props.discover(key)}>
                            Fetch models
                            <Show when={props.discoveringProviderKey === key}>
                              <span class="ui-async-button__spinner" aria-hidden="true" />
                            </Show>
                          </Button>} />
                        <Show when={!props.single && selection.role === "inference" && provider.kind === "local"}>
                          <AgentModelGuidance models={selection.draft(key).options.filter(o => o.availability === "available")}
                            value={selection.draft(key).modelId} disabled={props.busy}
                            onChoose={id => selection.setField(key, "modelId", id)} />
                        </Show>
                      </div>
                    </div>
                  </td></tr>
                </Show>
              </tbody>
            );
          }}
        </For>
      </table>
    </div>
  );
}

function ProviderCredential(props: {
  label: string; name: string; providerKey: string; selection: ProviderSelection; required: boolean; disabled: boolean;
}) {
  const id = `${props.selection.role}-field-${createUniqueId()}`;
  const key = props.providerKey, field = `secret:${props.name}` as const;
  const error = () => props.selection.error(key, field);
  return (
    <div class="onboarding__provider-field">
      <label for={id}><span>{props.label}<Show when={props.required}> <span aria-hidden="true">*</span></Show></span></label>
      <input id={id} class="br-input" type="password" autocomplete="off"
        value={props.selection.draft(key).secrets[props.name] ?? ""} required={props.required} disabled={props.disabled}
        placeholder={props.selection.requiresConnection(key) ? undefined : "Leave blank to reuse the saved credential"}
        aria-invalid={Boolean(error())} data-invalid={error() ? "" : undefined}
        aria-describedby={error() ? `${id}-error` : undefined}
        onBlur={() => props.selection.touch(key, field)}
        onInput={(event) => props.selection.setField(key, field, event.currentTarget.value)} />
      <Show when={error()}>{(issue) => <span id={`${id}-error`} class="br-error" role="alert">{issue()}</span>}</Show>
    </div>
  );
}

function embeddingHelp(provider: OnboardingProviderStatus, selection: ProviderSelection): string {
  const row = selection.draft(provider.providerKey);
  const digest = row.options.find((option) => option.modelId === row.modelId)?.vectorSpaceDigest;
  return [
    "Choose a model for semantic search, independently of the model that writes replies.",
    selection.sharesConnection(provider.providerKey)
      ? "This provider reuses the connection configured in the inference step; edit its connection there." : "",
    provider.kind === "local"
      ? `Run ${provider.label} with an embedding model and configure its connection, then fetch models.`
      : "Cloud embedding providers receive the content you choose to embed.",
    "Model dimensions describe the vector length; matching dimensions alone do not make different models compatible.",
    digest ? `Selected vector space: ${digest}.` : "",
    "Changing the initial default does not rebuild existing indexes.",
  ].filter(Boolean).join(" ");
}

function downloadSize(bytes: number): string {
  if (bytes < 0) return "size unavailable";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MiB`;
}

export function OllamaSetupPanel(props: {
  operations: RuntimeSetupOperations; disabled: boolean; cliAvailable: boolean; canFetch?: boolean;
  inferenceModel: string; embeddingModel: string;
  agentModels?: readonly ProviderModelOption[];
  visibleModelHint?: string;
  prepare: (signal: AbortSignal) => Promise<boolean>; useModels: (inferenceModel: string, embeddingModel: string) => void;
}) {
  const [status, setStatus] = createSignal<RuntimeSetupStatus>();
  const [inferenceDraft, setInferenceModel] = createSignal<string>();
  const [embeddingDraft, setEmbeddingModel] = createSignal<string>();
  const plannedInference = () => {
    const current = status();
    return current && ["review", "running", "cancelling", "ready", "outcome_unknown"].includes(current.state)
      ? current.plan?.inference_model : undefined;
  };
  const inferenceModel = () => inferenceDraft() ?? plannedInference() ?? props.inferenceModel;
  const setupHint = () => {
    const id = inferenceModel().trim();
    const hint = agentModelHint(props.agentModels?.find(o => o.availability === "available" && o.modelId === id)?.modelAdvice);
    return hint === props.visibleModelHint ? "" : hint;
  };
  const embeddingModel = () => embeddingDraft() ?? status()?.plan?.embedding_model ?? props.embeddingModel;
  const normalize = (value: string) => {
    const trimmed = value.trim();
    return trimmed && !trimmed.includes(":") ? `${trimmed}:latest` : trimmed;
  };
  const visiblePlan = () => {
    const current = status();
    if (!current?.plan || (current.state !== "review" && current.state !== "ready")) return current?.plan;
    const plan = current.plan;
    return normalize(inferenceModel()) === plan.inference_model && normalize(embeddingModel()) === plan.embedding_model
      ? plan : undefined;
  };
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [acknowledged, setAcknowledged] = createSignal(false);
  const controller = new AbortController();
  let timer: number | undefined;
  let disposed = false;
  let requestGeneration = 0;
  const running = () => status()?.state === "running" || status()?.state === "cancelling";
  const measured = () => {
    const progress = status()?.progress;
    return progress && progress.total_bytes > 0 && progress.completed_bytes <= progress.total_bytes ? progress : undefined;
  };
  const locked = () => props.disabled || busy() || running();
  function useModels() {
    const plan = visiblePlan();
    if (!plan || status()?.state !== "ready" || locked() || error()) return;
    setInferenceModel(plan.inference_model);
    setEmbeddingModel(plan.embedding_model);
    props.useModels(plan.inference_model, plan.embedding_model);
  }
  const size = (bytes: number) => bytes === 0 ? "already available" : downloadSize(bytes);
  const modelSize = (bytes: number) => {
    const current = status();
    if (current?.state === "review" && current.plan?.runtime_state === "installed") {
      return `possible download · ${downloadSize(bytes > 0 ? bytes : -1)}`;
    }
    return size(bytes);
  };

  const currentRequest = (generation: number) => !disposed && generation === requestGeneration;
  function beginRequest() {
    window.clearTimeout(timer);
    return ++requestGeneration;
  }
  function accept(next: RuntimeSetupStatus, generation: number) {
    if (!currentRequest(generation)) return;
    setStatus(next);
    setError(undefined);
    if (next.state === "running" || next.state === "cancelling") timer = window.setTimeout(() => void refresh(), 1000);
  }
  async function refresh() {
    if (disposed || busy()) return;
    const generation = beginRequest();
    try { accept(await props.operations.inspect({ signal: controller.signal }), generation); }
    catch { if (currentRequest(generation)) setError("Setup status is unavailable. Refresh before starting another operation."); }
  }
  onMount(() => void refresh());
  onCleanup(() => { disposed = true; controller.abort(); window.clearTimeout(timer); });

  const canReview = () => !!inferenceModel().trim() && !!embeddingModel().trim();
  async function review() {
    if (!canReview()) return;
    const generation = beginRequest();
    setBusy(true); setError(undefined); setAcknowledged(false);
    try {
      const inference = normalize(inferenceModel()), embedding = normalize(embeddingModel());
      setInferenceModel(inference); setEmbeddingModel(embedding);
      if (status()?.state === "review" || status()?.state === "ready") setStatus(undefined);
      const prepared = await props.prepare(controller.signal);
      if (!currentRequest(generation) || !prepared) return;
      accept(await props.operations.review({ inferenceModel: inference, embeddingModel: embedding, signal: controller.signal }), generation);
    } catch { if (currentRequest(generation)) setError("Ollama could not be checked. Check your connection and the Ollama provider in System → Modules, then refresh."); }
    finally { if (currentRequest(generation)) setBusy(false); }
  }
  async function approve() {
    const current = status();
    if (current?.state !== "review" || !current.operation_id || !current.plan_digest || !visiblePlan() || locked() || error()) return;
    const generation = beginRequest();
    setBusy(true); setError(undefined);
    try {
      accept(await props.operations.approve({ operationId: current.operation_id, planDigest: current.plan_digest,
        acknowledgeInterrupted: acknowledged(), signal: controller.signal }), generation);
    } catch {
      if (currentRequest(generation)) setError("The setup response was lost or the review changed. Refresh to inspect the operation; it will not be repeated automatically.");
    } finally { if (currentRequest(generation)) setBusy(false); }
  }
  async function cancel() {
    const id = status()?.operation_id;
    if (!id) return;
    const generation = beginRequest();
    setBusy(true); setError(undefined);
    try { accept(await props.operations.cancel({ operationId: id, signal: controller.signal }), generation); }
    catch { if (currentRequest(generation)) setError("Cancellation could not be confirmed. Refresh to inspect the operation."); }
    finally { if (currentRequest(generation)) setBusy(false); }
  }
  const stageLabel = () => ({ inspecting: "Checking Ollama", downloading: "Downloading Ollama", installing: "Installing Ollama",
    starting: "Starting Ollama", pulling: "Downloading model", verifying: "Verifying runtime and models" }[status()?.progress?.stage ?? ""] ?? "Preparing Ollama");
  return <Accordion class="br-accordion onboarding__runtime-setup" collapsible defaultValue={props.cliAvailable ? [] : ["local-setup"]}>
    <Accordion.Item value="local-setup" class="br-accordion__item">
      <Accordion.Header class="br-accordion__heading"><Accordion.Trigger class="br-accordion__trigger">Set up local Ollama<Icon name="plus" /></Accordion.Trigger></Accordion.Header>
      <Accordion.Content class="br-accordion__content">
        <p class="br-caption">
          Local setup uses 127.0.0.1:11434.
          <Show when={props.canFetch}> To use existing models, start Ollama at the configured address and choose <strong>Fetch models</strong> below.</Show>
        </p>
        <p class="br-caption">
          <Show when={canReview()} fallback="Enter both model IDs to check setup, even if Ollama is stopped. Copy any missing ID from the Ollama model library.">
            Choose <strong>Check and review setup</strong> to look for Ollama even if it’s stopped and see which downloads need your approval.
          </Show>{" "}
          Entering a model ID does not install Ollama or download a model.
        </p>
        <div class="onboarding__runtime-models">
          <TextField class="br-field" value={inferenceModel()} onChange={setInferenceModel} disabled={locked()}>
            <TextField.Label class="br-label">Local inference model to download</TextField.Label><TextField.Input class="br-input" />
          </TextField>
          <TextField class="br-field" value={embeddingModel()} onChange={setEmbeddingModel} disabled={locked()}>
            <TextField.Label class="br-label">Local embedding model to download</TextField.Label><TextField.Input class="br-input" />
          </TextField>
          <Show when={canReview()} fallback={
            <a class="br-button" data-variant="secondary" href="https://ollama.com/library" target="_blank" rel="noopener noreferrer">Browse Ollama model library</a>
          }>
            <Button variant="secondary" disabled={locked()} onClick={() => void review()}>Check and review setup</Button>
          </Show>
          <Button variant="quiet" disabled={busy()} onClick={() => void refresh()}>Refresh setup status</Button>
        </div>
        <Show when={setupHint()}>
          {hint => <p role="status" class="br-caption">{hint()}</p>}
        </Show>
        <Show when={error()}>{message => <p role="alert" class="br-error">{message()}</p>}</Show>
        <Show when={canReview() && status()?.plan && !visiblePlan()}>
          <p role="status" class="br-caption">The model choices changed. Choose Check and review setup to verify them together.</p>
        </Show>
        <Show when={visiblePlan()}>{plan => <>
          <p>Computer: {plan().host_label} ({plan().platform}, {plan().architecture})</p>
          <Show when={plan().platform !== "unsupported" && plan().runtime_state === "missing"}>
            <p>Install Ollama {plan().release_version} ({size(plan().asset_bytes)})</p>
          </Show>
          <Show when={plan().runtime_state === "ready"}><p>Use existing Ollama {plan().runtime_version}</p></Show>
          <p class="br-caption">Location: <code>{plan().runtime_path || plan().install_path}</code></p>
          <Show when={plan().asset_url}><p class="br-caption">Official release: <code>{plan().asset_url}</code></p><p class="br-caption">SHA-256: <code>{plan().asset_sha256}</code></p></Show>
          <p>Inference: {plan().inference_model} · {modelSize(plan().inference_bytes)}</p>
          <p>Embeddings: {plan().embedding_model} · {modelSize(plan().embedding_bytes)}</p>
          <p class="br-caption">Free space in the home directory: {downloadSize(plan().free_disk_bytes)}. Downloads need additional temporary space. Models use the local Ollama model directory. The runtime may keep running after Branespace closes.</p>
          <Show when={plan().native_approval_required}><p>The official Windows installer will open. It may add Ollama to your user PATH and start its app. Complete its prompts before continuing.</p></Show>
          <Show when={plan().platform === "unsupported" || plan().runtime_state === "needs_attention"}><p role="alert">This installation needs attention. Install or repair Ollama using its official installer, then check again.</p></Show>
        </>}</Show>
        <Show when={status()?.state === "review" && visiblePlan() && !error() && status()?.plan?.platform !== "unsupported" && status()?.plan?.runtime_state !== "needs_attention"}>
          <Show when={status()?.plan?.runtime_state === "installed" && !busy() && !error()}>
            <p>Ollama is installed, but Branespace couldn’t verify the local service. It may be stopped. Approving setup lets Branespace start it and download any missing models.</p>
          </Show>
          <Show when={status()?.interrupted_previous}>
            <p role="alert">The previous setup was interrupted. Check whether its installer is still running before approving this new review. Existing downloads may remain.</p>
            <Checkbox class="br-checkbox" checked={acknowledged()} onChange={setAcknowledged}>
              <Checkbox.Input /><Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
              <Checkbox.Label>I checked the previous operation and want to continue with this review.</Checkbox.Label>
            </Checkbox>
          </Show>
          <Button variant="secondary" disabled={locked() || status()?.interrupted_previous === true && !acknowledged()} onClick={() => void approve()}>Install or prepare Ollama and models</Button>
        </Show>
        <Show when={running() && !busy() && !error()}>
          <Progress class="br-progress" value={measured()?.completed_bytes ?? 0} maxValue={measured()?.total_bytes ?? 1}
            indeterminate={!measured()}
            getValueLabel={({ value, max }) => `Current download · ${Math.floor(100 * value / max)}% · ${downloadSize(value)} of ${downloadSize(max)}`}>
            <Progress.Label>{stageLabel()} {status()?.progress?.model}</Progress.Label>
            <Progress.ValueLabel class="br-caption" />
            <Progress.Track class="br-progress__track"><Progress.Fill class="br-progress__fill" /></Progress.Track>
          </Progress>
        </Show>
        <Show when={running()}>
          <p class="br-caption">You can close this dialog and return to its saved operation. Cancellation stops further work; it does not undo an installation or remove downloaded files.</p>
          <Button variant="secondary" disabled={busy() || status()?.state === "cancelling"} onClick={() => void cancel()}>{status()?.state === "cancelling" ? "Stopping…" : "Cancel setup"}</Button>
        </Show>
        <Show when={status()?.state === "outcome_unknown"}><p role="alert">Setup stopped without a confirmed result. Installed software and model downloads may remain. Check the installer, then use “Check and review setup” to inspect what is available.</p></Show>
        <Show when={status()?.state === "review_expired"}><p>This review expired. Check and review setup again before continuing.</p></Show>
        <Show when={status()?.state === "cancelled"}><p>This setup review was cancelled. Check and review setup again to continue.</p></Show>
        <Show when={status()?.state === "needs_attention"}><p role="alert">Ollama setup needs attention. Check the runtime and selected models, then request a fresh review.</p></Show>
        <Show when={status()?.state === "ready" && visiblePlan() && !error()}>
          <p role="status">Setup completed. Ollama and both models were verified. Use these models to replace the suggested choices. Check your defaults before saving.</p>
          <Button variant="secondary" disabled={locked()} onClick={useModels}>Use these models</Button>
        </Show>
      </Accordion.Content>
    </Accordion.Item>
  </Accordion>;
}
