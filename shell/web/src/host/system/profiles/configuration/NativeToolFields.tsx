import { For, Show, createSignal, onCleanup } from "solid-js";
import type { NativeToolOption, OnboardingOperations, SequentialCompositionPreset } from "../../../../contracts/onboarding/onboarding";
import { providerDisplayName } from "../catalog/SystemProfilePresentation";
import { ProfileFetchButton, ProfileSelect } from "./ProfileControls";

export type NativeToolBindings = Pick<SequentialCompositionPreset,
  "imageGenerationProviderId" | "imageGenerationProviderPluginId" | "imageGenerationModelId" |
  "webSearchProviderId" | "webSearchProviderPluginId" | "webSearchModelId">;

export function nativeToolBindings(value?: NativeToolBindings): NativeToolBindings {
  return {
    imageGenerationProviderId: value?.imageGenerationProviderId ?? null,
    imageGenerationProviderPluginId: value?.imageGenerationProviderPluginId ?? null,
    imageGenerationModelId: value?.imageGenerationModelId ?? null,
    webSearchProviderId: value?.webSearchProviderId ?? null,
    webSearchProviderPluginId: value?.webSearchProviderPluginId ?? null,
    webSearchModelId: value?.webSearchModelId ?? null,
  };
}

export function nativeToolLabel(value: NativeToolBindings, role: "image" | "web"): string {
  const provider = role === "image" ? value.imageGenerationProviderId : value.webSearchProviderId;
  const plugin = role === "image" ? value.imageGenerationProviderPluginId : value.webSearchProviderPluginId;
  const model = role === "image" ? value.imageGenerationModelId : value.webSearchModelId;
  return provider && plugin && model ? `${providerDisplayName(provider, plugin)} · ${model}` : "Off";
}

const roles = [
  { capability: "image.generate", label: "Image generation", provider: "imageGenerationProviderId", plugin: "imageGenerationProviderPluginId", model: "imageGenerationModelId" },
  { capability: "web.search", label: "Web search", provider: "webSearchProviderId", plugin: "webSearchProviderPluginId", model: "webSearchModelId" },
] as const;
const key = (provider: string, plugin: string, model: string) => JSON.stringify([provider, plugin, model]);

export function NativeToolFields(props: {
  operations?: Pick<OnboardingOperations, "listNativeToolOptions">;
  value: NativeToolBindings;
  disabled: boolean;
  onChange: (value: NativeToolBindings) => void;
  onBusy?: (busy: boolean) => void;
}) {
  const [options, setOptions] = createSignal<readonly NativeToolOption[]>([]);
  const [loading, setLoading] = createSignal(false);
  const [fetched, setFetched] = createSignal(false);
  const [error, setError] = createSignal<string>();
  let request: AbortController | undefined;
  onCleanup(() => { request?.abort(); request = undefined; props.onBusy?.(false); });
  async function fetchOptions() {
    const operation = props.operations?.listNativeToolOptions;
    if (!operation || loading()) return;
    const active = new AbortController();
    request = active;
    const timeout = window.setTimeout(() => active.abort(), 8_000);
    setLoading(true); props.onBusy?.(true); setError(undefined);
    try {
      const result = await operation({ signal: active.signal });
      if (request !== active || active.signal.aborted) return;
      setOptions(result); setFetched(true);
    } catch {
      if (request === active) setError("Tool choices could not be fetched. Your selected image and Web providers have been kept.");
    } finally {
      window.clearTimeout(timeout);
      if (request === active) {
        request = undefined; setLoading(false); props.onBusy?.(false);
      }
    }
  }
  return <section class="profile-editor-fields" aria-label="Image and Web tools">
    <div class="profile-editor-fields__wide">
      <p class="profile-wizard__hint">Image generation and Web search are separate tools. Choose their provider and model explicitly; access is reviewed when you authorize the saved profile.</p>
      <ProfileFetchButton label="Fetch image and Web tools" busy={loading()} disabled={props.disabled || !props.operations?.listNativeToolOptions} onClick={() => void fetchOptions()} />
    </div>
    <For each={roles}>{role => {
      const currentKey = () => props.value[role.provider] && props.value[role.plugin] && props.value[role.model]
        ? key(props.value[role.provider]!, props.value[role.plugin]!, props.value[role.model]!) : "";
      const candidates = () => options().filter(item => item.capabilityName === role.capability);
      const choices = () => {
        const entries = [{ value: "", label: "Off" }, ...candidates().map(item => ({
          value: key(item.providerId, item.providerPluginId, item.modelId),
          label: `${providerDisplayName(item.providerId, item.providerPluginId)} · ${item.modelId}`,
        }))];
        if (currentKey() && !entries.some(item => item.value === currentKey())) entries.push({
          value: currentKey(), label: `${providerDisplayName(props.value[role.provider]!, props.value[role.plugin]!)} · ${props.value[role.model]} · saved selection`,
        });
        return entries;
      };
      return <div>
        <ProfileSelect label={role.label} value={currentKey()} options={choices()} disabled={props.disabled || loading()}
          onChange={value => {
            if (value === currentKey()) return;
            const candidate = candidates().find(item => key(item.providerId, item.providerPluginId, item.modelId) === value);
            if (value && !candidate) return;
            props.onChange({ ...props.value, [role.provider]: candidate?.providerId ?? null, [role.plugin]: candidate?.providerPluginId ?? null, [role.model]: candidate?.modelId ?? null });
          }} />
        <Show when={fetched() && candidates().length === 0}>
          <p class="profile-wizard__hint">No ready provider is available. Install a plugin that supplies this tool and configure its connection in System settings, then fetch again.</p>
        </Show>
      </div>;
    }}</For>
    <Show when={error()}>{message => <p role="alert" class="br-error profile-editor-fields__wide">{message()}</p>}</Show>
  </section>;
}
