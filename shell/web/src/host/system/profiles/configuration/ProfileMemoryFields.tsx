import { For, Show, createMemo, createSignal } from "solid-js";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";
import type { MemoryRebuildOperations } from "../../../../contracts/memory/memoryRebuild";
import type { PluginSettingsOperations } from "../../../../contracts/plugins/pluginSettings";
import type { ActivatedSettingsCatalog } from "../../../../contracts/plugins/pluginSystem";
import type { EmbeddingTargetPreset } from "../../../../contracts/onboarding/onboarding";
import {
  SystemMemoryCollectionsPanel,
  type MemoryCollectionChoice,
} from "../../memory/SystemMemoryCollectionsPanel";
import { ProfileFieldLabel } from "./ProfileWizard";
import { providerOptionLabel } from "../catalog/SystemProfilePresentation";

export interface ProfileMemoryManagement {
  readonly collections: readonly MemoryCollectionChoice[];
  readonly operations?: MemoryRebuildOperations;
  readonly settings?: PluginSettingsOperations;
  readonly settingsCatalog?: ActivatedSettingsCatalog;
  readonly embeddingProfiles: readonly EmbeddingTargetPreset[];
}

export function ProfileMemoryFields(props: {
  readonly providers?: AgenticProviderCatalog;
  readonly management?: ProfileMemoryManagement;
  readonly mode: "disabled" | "bound";
  readonly recallId: string;
  readonly observeId: string;
  readonly scope: string;
  readonly disabled?: boolean;
  readonly onMode: (value: "disabled" | "bound") => void;
  readonly onProvider: (recallId: string, observeId: string) => void;
  readonly onScope: (value: string) => void;
}) {
  const [newCollection, setNewCollection] = createSignal(false);
  const [manage, setManage] = createSignal(false);
  const recallProviders = () => props.providers?.memoryRecallProviders ?? [];
  const selected = () =>
    recallProviders().find((item) => item.providerId === props.recallId);
  const observers = () =>
    (props.providers?.memoryObserveProviders ?? []).filter(
      (item) => item.providerPluginId === selected()?.providerPluginId,
    );
  const names = createMemo(() => [
    ...new Set([
      "default",
      ...(props.management?.collections ?? [])
        .filter((item) => item.pluginId === selected()?.providerPluginId)
        .map((item) => item.scopeId),
    ]),
  ]);
  const separate = () =>
    newCollection() || (!!props.scope && !names().includes(props.scope));
  const managedCollection = createMemo(() => {
    const providers = (
      props.providers?.memoryRevectorizeProviders ?? []
    ).filter((item) => item.providerPluginId === selected()?.providerPluginId);
    if (providers.length !== 1 || !props.scope.trim()) return undefined;
    return {
      pluginId: providers[0]!.providerPluginId,
      providerId: providers[0]!.providerId,
      scopeId: props.scope.trim(),
      profileNames: [],
    };
  });
  function chooseProvider(id: string) {
    const provider = recallProviders().find((item) => item.providerId === id);
    const options = (props.providers?.memoryObserveProviders ?? []).filter(
      (item) => item.providerPluginId === provider?.providerPluginId,
    );
    props.onProvider(id, options.length === 1 ? options[0]!.providerId : "");
    setManage(false);
  }
  function enable() {
    props.onMode("bound");
    if (!props.scope) props.onScope("default");
    if (!selected() && recallProviders().length === 1)
      chooseProvider(recallProviders()[0]!.providerId);
  }
  return (
    <div class="profile-memory-setup">
      <fieldset class="profile-memory-choice" disabled={props.disabled}>
        <legend>
          <ProfileFieldLabel
            label="Learned Memory"
            help="Memory can retain useful information from completed work and recall it in later conversations. Conversation history and related-message search are stored separately."
          />
        </legend>
        <label>
          <input
            type="radio"
            name="profile-memory-mode"
            checked={props.mode === "disabled"}
            onChange={() => props.onMode("disabled")}
          />
          Off
        </label>
        <label>
          <input
            type="radio"
            name="profile-memory-mode"
            checked={props.mode === "bound"}
            onChange={enable}
            disabled={props.disabled || recallProviders().length === 0}
          />
          Use a Memory collection
        </label>
      </fieldset>
      <Show when={recallProviders().length === 0}>
        <p class="system-callout">
          Enable a Memory plugin in Settings → Plugins to use learned Memory.
        </p>
      </Show>
      <Show when={props.mode === "disabled"}>
        <p class="profile-wizard__hint">
          This profile will not use learned Memory. Your conversations remain
          saved.
        </p>
      </Show>
      <Show when={props.mode === "bound"}>
        <div class="profile-editor-fields">
          <label class="profile-editor-fields__wide">
            <ProfileFieldLabel
              label="Memory provider"
              help="The installed plugin that learns and recalls memories. Collections belong to this plugin; the same name in a different plugin is a different collection."
            />
            <select
              aria-label="Memory provider"
              value={props.recallId}
              disabled={props.disabled}
              onChange={(event) => chooseProvider(event.currentTarget.value)}
            >
              <option value="">Choose a Memory provider</option>
              <Show when={props.recallId && !selected()}>
                <option value={props.recallId}>
                  Saved Memory provider unavailable
                </option>
              </Show>
              <For each={recallProviders()}>
                {(item) => (
                  <option value={item.providerId}>
                    {providerOptionLabel(item, recallProviders())}
                  </option>
                )}
              </For>
            </select>
          </label>
          <Show
            when={
              selected() &&
              (observers().length !== 1 ||
                props.observeId !== observers()[0]?.providerId)
            }
          >
            <label class="profile-editor-fields__wide">
              <ProfileFieldLabel
                label="Memory learning provider"
                help="Choose the learning capability from the same Memory plugin. Most plugins provide one and it is selected automatically."
              />
              <select
                aria-label="Memory learning provider"
                value={props.observeId}
                disabled={props.disabled}
                onChange={(event) =>
                  props.onProvider(props.recallId, event.currentTarget.value)
                }
              >
                <option value="">Choose a learning provider</option>
                <For each={observers()}>
                  {(item) => (
                    <option value={item.providerId}>
                      {providerOptionLabel(item, observers())}
                    </option>
                  )}
                </For>
              </select>
            </label>
          </Show>
          <label class="profile-editor-fields__wide">
            <ProfileFieldLabel
              label="Memory collection"
              help="A named group of learned memories, also called a scope. Profiles using the same provider and collection share these memories. A separate collection starts empty; choosing it does not move or delete existing memories."
            />
            <select
              aria-label="Choose Memory collection"
              value={
                separate() ? "new" : JSON.stringify(props.scope || "default")
              }
              disabled={props.disabled || !selected()}
              onChange={(event) => {
                const value = event.currentTarget.value;
                setNewCollection(value === "new");
                setManage(false);
                props.onScope(value === "new" ? "" : JSON.parse(value));
              }}
            >
              <For each={names()}>
                {(name) => (
                  <option value={JSON.stringify(name)}>
                    {name === "default" ? "default · Shared collection" : name}
                  </option>
                )}
              </For>
              <option value="new">Create a separate collection…</option>
            </select>
          </label>
          <Show when={separate()}>
            <label class="profile-editor-fields__wide">
              <ProfileFieldLabel
                label="Collection name"
                help="Choose a recognizable name such as research or work. The collection starts storing memories when this profile first retains something. No database setup is needed."
              />
              <input
                aria-label="Memory collection"
                value={props.scope}
                maxLength={255}
                placeholder="e.g. research"
                disabled={props.disabled}
                onInput={(event) => {
                  props.onScope(event.currentTarget.value);
                  setManage(false);
                }}
              />
              <small>
                Created when the first memory is retained. Use the same name in
                another profile to share it.
              </small>
              <Show when={names().includes(props.scope.trim())}>
                <small>
                  This name already refers to a shared collection in this
                  plugin.
                </small>
              </Show>
            </label>
          </Show>
        </div>
        <Show when={!separate()}>
          <p class="profile-wizard__hint">
            Profiles using <strong>{props.scope || "default"}</strong> in this
            Memory plugin share learned memories.
          </p>
        </Show>
        <Show
          when={
            managedCollection() &&
            props.management?.operations &&
            props.management?.settings
          }
        >
          <button
            type="button"
            class="system-action system-action--quiet"
            disabled={props.disabled}
            aria-expanded={manage()}
            onClick={() => setManage(!manage())}
          >
            {manage()
              ? "Hide collection management"
              : "Check or manage this collection"}
          </button>
          <Show when={manage()}>
            <div class="profile-memory-setup__management">
              <p class="profile-wizard__hint">
                Collection changes have their own explicit save or approval and
                affect every profile using this Memory plugin. Your profile
                draft stays here.
              </p>
              <SystemMemoryCollectionsPanel
                collections={[managedCollection()!]}
                operations={props.management?.operations}
                settings={props.management?.settings}
                settingsCatalog={props.management?.settingsCatalog}
                embeddingProfiles={props.management?.embeddingProfiles ?? []}
              />
            </div>
          </Show>
        </Show>
      </Show>
    </div>
  );
}
