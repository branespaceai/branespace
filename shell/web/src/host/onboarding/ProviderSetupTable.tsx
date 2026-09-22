import { Button, Checkbox, Icon } from "@brane-uikit";
import { For, Show, createUniqueId } from "solid-js";
import type { OnboardingProviderStatus, OnboardingSnapshot } from "../../contracts/onboarding/onboarding";
import type { ProviderField as ProviderFieldName, ProviderSelection } from "./providerSelection";
import { ProviderModelCombobox } from "./ProviderModelCombobox";

export function ProviderSetupTable(props: {
  selection: ProviderSelection;
  snapshot: OnboardingSnapshot;
  busy: boolean;
  discoveringProviderKey?: string;
  discoveryDisabled: (provider: OnboardingProviderStatus) => boolean;
  discover: (key: string) => void;
}) {
  const selection = props.selection;
  return (
    <div class="onboarding__provider-table-wrap">
      <table class="onboarding__provider-table">
        <caption class="br-sr-only">{selection.label} providers</caption>
        <thead><tr><th scope="col">Provider</th><th scope="col">Connection</th><th scope="col">Initial default</th><th scope="col"><span class="br-sr-only">Options</span></th></tr></thead>
        <For each={props.snapshot.providers}>
          {(provider) => {
            const key = provider.providerKey;
            const id = `${selection.role}-options-${createUniqueId()}`;
            const supported = () => provider.supportState === "supported" && selection.providerId(provider) !== null;
            const checked = () => selection.selected(key);
            const expanded = () => checked() && selection.draft(key).expanded;
            return (
              <tbody classList={{ "is-selected": checked() }}>
                <tr>
                  <th scope="row">
                    <Checkbox class="br-checkbox" name={`${selection.role}-providers`} value={key}
                      checked={checked()} disabled={props.busy || !supported()}
                      onChange={(value) => selection.toggle(key, value)}>
                      <Checkbox.Input aria-label={`Use ${provider.label} for ${selection.role === "embedding" ? "embeddings" : "inference"}`} />
                      <Checkbox.Control class="br-checkbox__control">
                        <Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator>
                      </Checkbox.Control>
                      <Checkbox.Label>{provider.label}</Checkbox.Label>
                    </Checkbox>
                  </th>
                  <td><span class="onboarding__provider-kind">{provider.kind === "local" ? "Local runtime" : "Cloud API"}</span>
                    <small>{!supported() ? "Runtime not shipped" : provider.defaultConnectionAvailable ? "Configured" : "Setup needed"}</small>
                  </td>
                  <td><input type="radio" class="br-native-choice" name={`${selection.role}-default`} value={key}
                    aria-label={`Use ${provider.label} as the initial ${selection.role === "embedding" ? "embedding " : ""}default`}
                    checked={selection.defaultKey() === key} disabled={props.busy || !checked()}
                    onChange={() => selection.setDefault(key)} /></td>
                  <td><Button variant="quiet" size="small" type="button"
                    aria-label={`${expanded() ? "Collapse" : "Expand"} ${provider.label}${selection.role === "embedding" ? " embedding" : ""} options`}
                    aria-expanded={expanded()} aria-controls={id} disabled={props.busy || !checked()}
                    onClick={() => selection.patch(key, { expanded: !expanded() })}>
                    <span class="onboarding__row-chevron" classList={{ "is-expanded": expanded() }}><Icon name="chevron" /></span>
                  </Button></td>
                </tr>
                <Show when={checked()}>
                  <tr hidden={!expanded()}><td colSpan={4} class="onboarding__provider-options-cell">
                    <div id={id} role="group" aria-label={`${provider.label} ${selection.role} options`} class="onboarding__fields onboarding__provider-options">
                      <Show when={!selection.sharesConnection(key) && provider.requiredSecretNames.includes("api_key")}>
                        <ProviderField label={`${selection.label} API key`} field="apiKey" provider={provider} selection={selection}
                          required={!provider.defaultConnectionAvailable || Object.keys(selection.settings(key)).length > 0}
                          disabled={props.busy} type="password"
                          placeholder={provider.defaultConnectionAvailable ? "Saved key will be reused" : undefined} />
                      </Show>
                      <Show when={!selection.sharesConnection(key) && key === "openai"}>
                        <ProviderField label="Organization ID" field="organizationId" provider={provider} selection={selection} disabled={props.busy} />
                      </Show>
                      <Show when={!selection.sharesConnection(key) && key === "ollama"}>
                        <ProviderField label={`${selection.role === "embedding" ? "Embedding " : ""}Ollama base URL`} field="baseUrl" provider={provider} selection={selection}
                          required={!provider.defaultConnectionAvailable} disabled={props.busy}
                          placeholder={provider.defaultConnectionAvailable ? "Saved endpoint will be reused" : provider.suggestedBaseUrl ?? undefined} />
                      </Show>
                      <Show when={selection.sharesConnection(key)}>
                        <span class="onboarding__provider-help">Connection from inference</span>
                      </Show>
                      <div class="onboarding__provider-model">
                        <ProviderModelCombobox role={selection.role} value={selection.draft(key).modelId} options={selection.draft(key).options}
                          suggestions={selection.suggestions(provider)} disabled={props.busy}
                          error={selection.error(key, "modelId")}
                          help={selection.role === "embedding" ? embeddingHelp(provider, selection) : undefined}
                          helpLabel={`About embedding models for ${provider.label}`}
                          onChange={(value) => selection.setField(key, "modelId", value)} onBlur={() => selection.touch(key, "modelId")} />
                        <Button variant="secondary" type="button" class="system-action ui-async-button" disabled={props.discoveryDisabled(provider)}
                          aria-label={`Fetch ${selection.role} models from ${provider.label}`}
                          aria-busy={props.discoveringProviderKey === key}
                          onClick={() => props.discover(key)}>
                          Fetch models
                          <Show when={props.discoveringProviderKey === key}>
                            <span class="ui-async-button__spinner" aria-hidden="true" />
                          </Show>
                        </Button>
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

function ProviderField(props: {
  label: string; field: ProviderFieldName; provider: OnboardingProviderStatus; selection: ProviderSelection;
  required?: boolean; disabled: boolean; type?: "password"; placeholder?: string;
}) {
  const id = `${props.selection.role}-field-${createUniqueId()}`;
  const key = props.provider.providerKey;
  const error = () => props.selection.error(key, props.field);
  return (
    <div class="onboarding__provider-field">
      <label for={id}><span>{props.label}<Show when={props.required}> <span aria-hidden="true">*</span></Show></span></label>
      <input id={id} class="br-input" type={props.type ?? "text"} autocomplete="off"
        value={props.selection.draft(key)[props.field]} required={props.required} disabled={props.disabled}
        placeholder={props.placeholder} aria-invalid={Boolean(error())} data-invalid={error() ? "" : undefined}
        aria-describedby={error() ? `${id}-error` : undefined}
        onBlur={() => props.selection.touch(key, props.field)}
        onInput={(event) => props.selection.setField(key, props.field, event.currentTarget.value)} />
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
      ? "Run Ollama and install a model that advertises embedding capability, then fetch models."
      : "Cloud embedding providers receive the content you choose to embed.",
    "Model dimensions describe the vector length; matching dimensions alone do not make different models compatible.",
    digest ? `Selected vector space: ${digest}.` : "",
    "Changing the initial default does not rebuild existing indexes.",
  ].filter(Boolean).join(" ");
}
