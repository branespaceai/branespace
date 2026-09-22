import { Button, DialogWindow, RadioGroup } from "@brane-uikit";
import { Show, createMemo, createSignal } from "solid-js";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";
import type { MemoryRebuildOperations } from "../../../../contracts/memory/memoryRebuild";
import type { PluginSettingsOperations } from "../../../../contracts/plugins/pluginSettings";
import type { ActivatedSettingsCatalog } from "../../../../contracts/plugins/pluginSystem";
import type { EmbeddingTargetPreset } from "../../../../contracts/onboarding/onboarding";
import {
  SystemMemoryCollectionsPanel,
  type MemoryCollectionChoice,
} from "../../memory/SystemMemoryCollectionsPanel";
import { ProfileSelect, ProfileTextField } from "./ProfileControls";
import { UiAlert } from "../../../ui/UiPrimitives";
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
      <RadioGroup class="profile-memory-choice" value={props.mode} disabled={props.disabled}
        onChange={value => value === "bound" ? enable() : props.onMode("disabled")}>
        <RadioGroup.Label class="br-label">Learned Memory</RadioGroup.Label>
        <RadioGroup.Item class="br-radio" value="disabled">
          <RadioGroup.ItemInput aria-label="Off" /><RadioGroup.ItemControl class="br-radio__control"><RadioGroup.ItemIndicator class="br-radio__indicator" /></RadioGroup.ItemControl>
          <RadioGroup.ItemLabel>Off</RadioGroup.ItemLabel>
        </RadioGroup.Item>
        <RadioGroup.Item class="br-radio" value="bound" disabled={recallProviders().length === 0}>
          <RadioGroup.ItemInput aria-label="Use a Memory collection" /><RadioGroup.ItemControl class="br-radio__control"><RadioGroup.ItemIndicator class="br-radio__indicator" /></RadioGroup.ItemControl>
          <RadioGroup.ItemLabel>Use a Memory collection</RadioGroup.ItemLabel>
        </RadioGroup.Item>
      </RadioGroup>
      <Show when={recallProviders().length === 0}>
        <UiAlert severity="info">
          Enable a Memory plugin in Settings → Plugins to use learned Memory.
        </UiAlert>
      </Show>
      <Show when={props.mode === "disabled"}>
        <p class="profile-wizard__hint">
          This profile will not use learned Memory. Your conversations remain
          saved.
        </p>
      </Show>
      <Show when={props.mode === "bound"}>
        <div class="profile-editor-fields">
          <ProfileSelect label="Memory provider" required value={props.recallId} disabled={props.disabled} onChange={chooseProvider}
            options={[...(props.recallId && !selected() ? [{ value: props.recallId, label: "Saved Memory provider unavailable", disabled: true }] : []),
              ...recallProviders().map(item => ({ value: item.providerId, label: providerOptionLabel(item, recallProviders()) }))]} />
          <Show when={selected() && (observers().length !== 1 || props.observeId !== observers()[0]?.providerId)}>
            <ProfileSelect label="Memory learning provider" required value={props.observeId} disabled={props.disabled}
              options={observers().map(item => ({ value: item.providerId, label: providerOptionLabel(item, observers()) }))}
              onChange={value => props.onProvider(props.recallId, value)} />
          </Show>
          <ProfileSelect label="Choose Memory collection" required value={separate() ? "new" : JSON.stringify(props.scope || "default")}
            disabled={props.disabled || !selected()}
            options={[...names().map(name => ({ value: JSON.stringify(name), label: name === "default" ? "default · Shared collection" : name })), { value: "new", label: "Create a separate collection…" }]}
            onChange={value => { setNewCollection(value === "new"); setManage(false); props.onScope(value === "new" ? "" : JSON.parse(value)); }} />
          <Show when={separate()}>
            <div class="profile-editor-fields__wide">
              <ProfileTextField label="Memory collection" required value={props.scope} maxLength={255} placeholder="e.g. research" disabled={props.disabled}
                onChange={value => { props.onScope(value); setManage(false); }} />
              <p class="profile-wizard__hint">Created when the first memory is retained. Use the same provider and name in another profile to share it.</p>
              <Show when={names().includes(props.scope.trim())}><p class="profile-wizard__hint">This name already refers to a shared collection in this plugin.</p></Show>
            </div>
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
          <Button variant="quiet"
            type="button"
            class="system-action system-action--quiet"
            disabled={props.disabled}
            aria-expanded={manage()}
            onClick={() => setManage(!manage())}
          >
            {manage()
              ? "Hide collection management"
              : "Check or manage this collection"}
          </Button>
          <Show when={manage()}>
            <DialogWindow title="Manage Memory collection" closeLabel="Close collection management" onClose={() => setManage(false)}>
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
            </DialogWindow>
          </Show>
        </Show>
      </Show>
    </div>
  );
}
