import { For, Show } from "solid-js";

import type { ActivatedSettingsCatalog } from "../../../contracts/plugins/pluginSystem";
import type { PluginSettingsSnapshot } from "../../../contracts/plugins/pluginSettings";
import { PluginIcon } from "../plugins/SystemPluginsPanel";
import { UiLoadingIndicator, UiTooltip } from "../../ui/UiPrimitives";

interface SystemPluginSettingsPanelProps {
  authorityAvailable: boolean;
  catalog: ActivatedSettingsCatalog | undefined;
  catalogError: string | undefined;
  catalogLoading: boolean;
  loading: boolean;
  saving: boolean;
  error: string | undefined;
  status: string | undefined;
  selectedPluginId: string | undefined;
  selectedDraft: string;
  selectedSnapshot: PluginSettingsSnapshot | undefined;
  onSelect(pluginId: string): void;
  onDraft(value: string): void;
  onRefresh(): void;
  onSave(): void;
}

export function SystemPluginSettingsPanel(
  props: SystemPluginSettingsPanelProps,
) {
  const selectedFields = () =>
    schemaPropertyKeys(props.catalog, props.selectedPluginId);

  return (
    <>
      <div class="plugin-settings-toolbar" aria-label="Plugin settings controls">
        <UiTooltip label="Edit complete JSON documents against their current Core revisions. Secrets are references; never paste raw credentials. Revision conflicts refresh Core state and are never retried automatically.">
          {(descriptionId) => (
            <button
              class="system-icon-action settings-icon-action"
              type="button"
              aria-label="About plugin settings"
              aria-describedby={descriptionId}
            >
              <InfoIcon />
            </button>
          )}
        </UiTooltip>
        <UiTooltip label="Reload plugin settings snapshots from Core">
          {(descriptionId) => (
            <button
              class="system-icon-action settings-icon-action"
              type="button"
              aria-label="Refresh plugin settings"
              aria-describedby={descriptionId}
              disabled={!props.authorityAvailable || props.loading || props.saving}
              onClick={props.onRefresh}
            >
              <RefreshIcon />
            </button>
          )}
        </UiTooltip>
      </div>
      <Show when={props.catalogError}>
        {(message) => <SystemError message={message()} />}
      </Show>
      <Show when={props.catalog?.lifecycleError}>
        {(message) => (
          <SystemError message={`Lifecycle projection: ${message()}`} />
        )}
      </Show>
      <Show when={props.catalog?.activationError}>
        {(message) => (
          <SystemError message={`Activation projection: ${message()}`} />
        )}
      </Show>
      <Show when={!props.authorityAvailable}>
        <SystemError message="Command authority is unavailable. Settings remain read-only until the Shell is launched from Core." />
      </Show>
      <Show when={props.loading}>
        <UiLoadingIndicator
          class="system-empty"
          label="Reading plugin settings from Core…"
        />
      </Show>
      <Show when={!props.loading && props.catalogLoading}>
        <UiLoadingIndicator
          class="system-empty"
          label="Refreshing activated settings schemas from Core…"
          variant="linear"
        />
      </Show>
      <Show
        when={(props.catalog?.schemas.length ?? 0) > 0}
        fallback={
          <Show when={!props.loading && !props.catalogLoading}>
            <p class="system-empty">
              No activated plugin currently declares a settings schema.
            </p>
          </Show>
        }
      >
        <div class="settings-workbench">
          <nav class="settings-plugin-list" aria-label="Plugins with settings">
            <For each={props.catalog?.schemas ?? []}>
              {(schema) => (
                <button
                  class={
                    props.selectedPluginId === schema.pluginId
                      ? "settings-plugin-list__item settings-plugin-list__item--active"
                      : "settings-plugin-list__item"
                  }
                  type="button"
                  disabled={props.saving}
                  aria-label={`${pluginDisplayName(schema.pluginId)} settings`}
                  aria-current={
                    props.selectedPluginId === schema.pluginId
                      ? "true"
                      : undefined
                  }
                  onClick={() => props.onSelect(schema.pluginId)}
                >
                  <PluginIcon pluginId={schema.pluginId} />
                  <strong>{pluginDisplayName(schema.pluginId)}</strong>
                </button>
              )}
            </For>
          </nav>
          <section
            class="settings-document"
            aria-label="Selected plugin settings"
          >
            <header class="settings-document__header">
              <div class="settings-document__identity">
                <h4>{pluginDisplayName(props.selectedPluginId)}</h4>
                <Show when={props.selectedPluginId}>
                  {(pluginId) => (
                    <small class="settings-document__plugin-id">
                      {pluginId()}
                    </small>
                  )}
                </Show>
              </div>
              <div
                class="settings-document__controls"
                aria-label="Settings document controls"
              >
                <UiTooltip label={schemaFieldsTooltip(selectedFields())}>
                  {(descriptionId) => (
                    <button
                      class="settings-schema-summary"
                      type="button"
                      aria-label="Accepted settings fields"
                      aria-describedby={descriptionId}
                    >
                      <SchemaIcon />
                      <span>{schemaFieldsCount(selectedFields())}</span>
                    </button>
                  )}
                </UiTooltip>
                <UiTooltip label="The exact Core revision used for this compare-and-swap write">
                  {(descriptionId) => (
                    <code
                      class="settings-revision"
                      tabIndex={0}
                      aria-label={`Core revision ${props.selectedSnapshot?.revision ?? "new document"}`}
                      aria-describedby={descriptionId}
                    >
                      {props.selectedSnapshot?.revision ?? "new document"}
                    </code>
                  )}
                </UiTooltip>
                <UiTooltip label="Replace the complete settings document only if this Core revision is still current. Conflicts are refreshed and never retried automatically.">
                  {(descriptionId) => (
                    <button
                      class="system-action settings-save-action"
                      type="button"
                      aria-describedby={descriptionId}
                      disabled={
                        !props.authorityAvailable ||
                        props.loading ||
                        props.saving ||
                        props.selectedPluginId === undefined
                      }
                      onClick={props.onSave}
                    >
                      {props.saving ? "Saving…" : "Save current revision"}
                    </button>
                  )}
                </UiTooltip>
              </div>
            </header>
            <div class="settings-document__editor">
              <textarea
                rows={12}
                spellcheck={false}
                aria-label={`Complete settings document for ${pluginDisplayName(props.selectedPluginId)}`}
                value={props.selectedDraft}
                disabled={!props.authorityAvailable || props.saving}
                onInput={(event) => props.onDraft(event.currentTarget.value)}
              />
            </div>
            <Show when={props.error}>
              {(message) => <SystemError message={message()} />}
            </Show>
            <Show when={props.status}>
              {(message) => (
                <p class="system-success" role="status">
                  {message()}
                </p>
              )}
            </Show>
          </section>
        </div>
      </Show>
    </>
  );
}

function schemaFieldsCount(fields: readonly string[]): string {
  return `${fields.length} ${fields.length === 1 ? "field" : "fields"}`;
}

function schemaFieldsTooltip(fields: readonly string[]): string {
  if (fields.length === 0) {
    return "No named settings fields are exposed by the activated plugin schema.";
  }
  const visible = fields.slice(0, 8);
  const overflow = fields.length - visible.length;
  return `Accepted fields from the activated plugin schema: ${visible.join(", ")}${overflow > 0 ? `, and ${overflow} more` : ""}.`;
}

function schemaPropertyKeys(
  catalog: ActivatedSettingsCatalog | undefined,
  pluginId: string | undefined,
): readonly string[] {
  const schema = catalog?.schemas.find((item) => item.pluginId === pluginId)?.schema;
  if (typeof schema !== "object" || schema === null || Array.isArray(schema)) {
    return [];
  }
  const properties = (schema as Readonly<Record<string, unknown>>).properties;
  if (
    typeof properties !== "object" ||
    properties === null ||
    Array.isArray(properties)
  ) {
    return [];
  }
  return Object.keys(properties);
}

function pluginDisplayName(pluginId: string | undefined): string {
  if (!pluginId) return "Plugin settings";
  const known: Readonly<Record<string, string>> = {
    "ai.branespace.provider.openai": "OpenAI",
    "ai.branespace.provider.ollama": "Ollama",
    "ai.branespace.core.agentic_engine": "Agentic Engine",
  };
  if (known[pluginId] !== undefined) return known[pluginId];
  const segment = pluginId.split(".").at(-1) ?? pluginId;
  return segment
    .split(/[_-]+/u)
    .filter(Boolean)
    .map((part) => part[0]?.toUpperCase() + part.slice(1))
    .join(" ");
}

function SystemError(props: { message: string }) {
  return (
    <p class="system-error" role="alert">
      {props.message}
    </p>
  );
}

function InfoIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <circle cx="10" cy="10" r="7.25" />
      <path d="M10 8.6v5M10 6.2h.01" />
    </svg>
  );
}

function RefreshIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M15.8 7.4A6.2 6.2 0 1 0 16 12" />
      <path d="M15.8 3.9v3.5h-3.5" />
    </svg>
  );
}

function SchemaIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M7.3 4.7H5.8v10.6h1.5M12.7 4.7h1.5v10.6h-1.5" />
    </svg>
  );
}
