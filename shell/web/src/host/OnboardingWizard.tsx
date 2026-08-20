import { For, Show, createMemo, createSignal, onCleanup, onMount } from "solid-js";

import { fetchPluginInventory } from "../bridge/pluginSystemClient";
import type { AgenticHostOperations, ModelOption } from "../contracts/agentic";
import type { OnboardingOperations, OnboardingSnapshot } from "../contracts/onboarding";
import type { PluginLifecycleOperations } from "../contracts/pluginLifecycle";
import type { PluginLifecycleProjection } from "../contracts/pluginSystem";

interface OnboardingWizardProps {
  operations: (OnboardingOperations & PluginLifecycleOperations) | undefined;
  agenticHost: AgenticHostOperations | undefined;
}

export function OnboardingWizard(props: OnboardingWizardProps) {
  const [snapshot, setSnapshot] = createSignal<OnboardingSnapshot>();
  const [providerKey, setProviderKey] = createSignal("openai");
  const [apiKey, setApiKey] = createSignal("");
  const [organizationId, setOrganizationId] = createSignal("");
  const [baseUrl, setBaseUrl] = createSignal("");
  const [modelId, setModelId] = createSignal("gpt-5.5");
  const [modelOptions, setModelOptions] = createSignal<readonly ModelOption[]>([]);
  const [busy, setBusy] = createSignal(false);
  const [expanded, setExpanded] = createSignal(true);
  const [error, setError] = createSignal<string>();
  const [progress, setProgress] = createSignal<string>();
  let controller: AbortController | undefined;

  const selectedProvider = createMemo(() =>
    snapshot()?.providers.find((provider) => provider.providerKey === providerKey()),
  );
  const missingSource = createMemo(() => [
    ...(snapshot()?.foundations ?? []),
    ...(selectedProvider() === undefined ? [] : [selectedProvider()!]),
  ].filter((plugin) => !plugin.sourceDiscovered));

  onMount(() => void refresh());
  onCleanup(() => controller?.abort());

  async function refresh() {
    const operations = props.operations;
    if (operations === undefined) return;
    controller?.abort();
    controller = new AbortController();
    setError(undefined);
    try {
      const next = await operations.inspectOnboarding({ signal: controller.signal });
      setSnapshot(next);
      if (next.state === "configured") setExpanded(false);
    } catch (caught) {
      setError(message(caught));
    }
  }

  function chooseProvider(key: string) {
    setProviderKey(key);
    setModelOptions([]);
    const provider = snapshot()?.providers.find((item) => item.providerKey === key);
    setModelId(provider?.suggestedModelIds[0] ?? "");
    setApiKey("");
    setOrganizationId("");
    setBaseUrl("");
  }

  async function discoverModels() {
    const provider = selectedProvider();
    const host = props.agenticHost;
    if (provider?.modelProviderId === null || provider === undefined || host === undefined) return;
    setBusy(true);
    setError(undefined);
    try {
      const catalog = await host.bindAgenticView({
        moduleId: "ai.branespace.shell.onboarding",
        viewId: "local-model-selection",
      }).listModelOptions(provider.modelProviderId);
      if (catalog.state !== "ready") throw new Error(catalog.reason ?? "Model discovery is unavailable.");
      setModelOptions(catalog.options);
      if (catalog.options[0] !== undefined) setModelId(catalog.options[0].modelId);
    } catch (caught) {
      setError(message(caught));
    } finally {
      setBusy(false);
    }
  }

  async function finish() {
    const operations = props.operations;
    const current = snapshot();
    const provider = selectedProvider();
    if (operations === undefined || current === undefined || provider === undefined || busy()) return;
    if (!modelId().trim()) {
      setError("Choose an exact model ID before compiling the preset.");
      return;
    }
    if (provider.requiredSecretNames.includes("api_key") && !apiKey()) {
      setError(`${provider.label} requires an API key.`);
      return;
    }
    setBusy(true);
    setError(undefined);
    controller?.abort();
    controller = new AbortController();
    try {
      for (const plugin of [...current.foundations, provider]) {
        setProgress(`Preparing ${plugin.label}…`);
        await ensurePlugin(operations, plugin.pluginId, controller.signal);
      }
      setProgress(`Configuring ${provider.label}…`);
      const settings: Record<string, string> = {};
      if (provider.providerKey === "openai" && organizationId().trim()) {
        settings.organization_id = organizationId().trim();
      }
      if (provider.providerKey === "ollama" && baseUrl().trim()) {
        settings.base_url = baseUrl().trim();
      }
      await operations.onboardConnection({
        connectionTypeId: provider.connectionTypeId,
        displayName: `${provider.label} (onboarding)`,
        settings,
        secretValues: apiKey() ? { api_key: apiKey() } : {},
        signal: controller.signal,
      });
      setApiKey("");
      setProgress("Compiling Agentic composition preset…");
      const preset = await operations.createCompositionPreset({
        displayName: `${provider.label} — ${modelId().trim()}`,
        agentProviderId: current.agentProviderId,
        agentProviderPluginId: current.agentPluginId,
        modelProviderId: provider.modelProviderId!,
        modelProviderPluginId: provider.pluginId,
        modelId: modelId().trim(),
        signal: controller.signal,
      });
      await operations.setDefaultCompositionPreset({
        presetId: preset.presetId,
        expectedRevision: preset.revision,
        signal: controller.signal,
      });
      setProgress("Setup compiled. Restart Core if runtime-loaded indicators are pending.");
      await refresh();
    } catch (caught) {
      setApiKey("");
      setError(message(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section class="onboarding" aria-labelledby="onboarding-title">
      <div class="onboarding__header">
        <div><p class="system-eyebrow">Bundled contribution</p><h2 id="onboarding-title">First-run setup</h2><p>{snapshot()?.state === "configured" ? "A default Agentic preset is configured." : "Prepare a provider and compile your first Agentic composition preset."}</p></div>
        <button class="shell-button" type="button" onClick={() => setExpanded((value) => !value)}>{expanded() ? "Collapse" : "Configure"}</button>
      </div>
      <Show when={props.operations === undefined}><p class="system-callout">Trusted command authority is required to run onboarding.</p></Show>
      <Show when={expanded() && snapshot()}>
        {(current) => (
          <div class="onboarding__body">
            <div class="onboarding__checklist"><For each={current().foundations}>{(plugin) => <SetupStatus label={plugin.label} ready={plugin.runtimeLoaded} discovered={plugin.sourceDiscovered} />}</For></div>
            <fieldset class="onboarding__providers" disabled={busy()}><legend>Model provider</legend><For each={current().providers}>{(provider) => (
              <label class={`onboarding__provider ${provider.supportState === "contract_only" ? "is-disabled" : ""}`}>
                <input type="radio" name="provider" value={provider.providerKey} checked={providerKey() === provider.providerKey} disabled={provider.supportState !== "supported"} onChange={() => chooseProvider(provider.providerKey)} />
                <span><strong>{provider.label}</strong><small>{provider.supportState === "supported" ? (provider.kind === "local" ? "Local runtime" : "Cloud API") : "Contract available; runtime not shipped"}</small></span>
              </label>
            )}</For></fieldset>
            <Show when={selectedProvider()}>{(provider) => (
              <div class="onboarding__fields">
                <Show when={provider().requiredSecretNames.includes("api_key")}><label>API key<input type="password" autocomplete="off" value={apiKey()} onInput={(event) => setApiKey(event.currentTarget.value)} /></label></Show>
                <Show when={provider().providerKey === "openai"}><label>Organization ID <span>(optional)</span><input value={organizationId()} onInput={(event) => setOrganizationId(event.currentTarget.value)} /></label></Show>
                <Show when={provider().providerKey === "ollama"}>
                  <label>Ollama base URL <span>(optional)</span><input placeholder="http://127.0.0.1:11434" value={baseUrl()} onInput={(event) => setBaseUrl(event.currentTarget.value)} /></label>
                  <p>{current().ollamaCliAvailable ? "Ollama is installed on this host." : <><a href={current().ollamaDownloadUrl} target="_blank" rel="noreferrer">Download Ollama</a>, then restart Core before model discovery.</>}</p>
                  <button class="shell-button" type="button" disabled={busy() || !provider().runtimeLoaded} onClick={() => void discoverModels()}>Discover installed models</button>
                </Show>
                <label>Model ID<Show when={modelOptions().length > 0} fallback={<input value={modelId()} onInput={(event) => setModelId(event.currentTarget.value)} />}><select value={modelId()} onChange={(event) => setModelId(event.currentTarget.value)}><For each={modelOptions()}>{(option) => <option value={option.modelId}>{option.modelId}</option>}</For></select></Show></label>
              </div>
            )}</Show>
            <Show when={missingSource().length > 0}><p class="system-callout system-callout--warning">Missing plugin source: {missingSource().map((plugin) => plugin.pluginId).join(", ")}. Add its source root to Core before continuing.</p></Show>
            <Show when={error()}>{(text) => <p class="system-callout system-callout--error" role="alert">{text()}</p>}</Show>
            <Show when={progress()}>{(text) => <p class="system-callout" aria-live="polite">{text()}</p>}</Show>
            <button class="shell-button shell-button--primary" type="button" disabled={busy() || missingSource().length > 0 || selectedProvider()?.modelProviderId === null} onClick={() => void finish()}>{busy() ? "Applying…" : "Install, configure, and compile preset"}</button>
          </div>
        )}
      </Show>
    </section>
  );
}

function SetupStatus(props: { label: string; ready: boolean; discovered: boolean }) {
  return <span class={`onboarding__status ${props.ready ? "is-ready" : ""}`}>{props.label}: {props.ready ? "runtime ready" : props.discovered ? "setup required" : "source missing"}</span>;
}

async function ensurePlugin(operations: PluginLifecycleOperations, pluginId: string, signal: AbortSignal): Promise<void> {
  let plugin = await currentPlugin(pluginId, signal);
  if (!plugin.sourceDiscovered) throw new Error(`Plugin source is unavailable: ${pluginId}.`);
  if (plugin.installed !== true) { await operations.installPlugin({ plugin, signal }); plugin = await currentPlugin(pluginId, signal); }
  if (plugin.enabled !== true) { await operations.enablePlugin({ plugin, signal }); plugin = await currentPlugin(pluginId, signal); }
  if (!plugin.activated) {
    const result = await operations.activatePlugin({ plugin, signal });
    if (result.activated !== true) throw new Error(result.failureDetail ?? `Activation failed for ${pluginId}.`);
  }
}

async function currentPlugin(pluginId: string, signal: AbortSignal): Promise<PluginLifecycleProjection> {
  const plugin = (await fetchPluginInventory({ signal })).entries.find((entry) => entry.pluginId === pluginId);
  if (plugin === undefined) throw new Error(`Plugin is not discoverable: ${pluginId}.`);
  return plugin;
}

function message(caught: unknown): string { return caught instanceof Error ? caught.message : "Onboarding could not continue."; }
