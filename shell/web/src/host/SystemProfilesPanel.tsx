import { Show, createSignal } from "solid-js";

import {
  createSystemProfilesController,
  type SystemProfilesControllerProps,
} from "./systemProfilesController";
import { SystemProfileSecondaryPanels } from "./SystemProfileSecondaryPanels";
import { ProfileError, ProfileHelpTip } from "./SystemProfilePresentation";
import { SystemRunProfilesPanel } from "./SystemRunProfilesPanel";
import { UiTooltip } from "./UiPrimitives";

export function SystemProfilesPanel(props: SystemProfilesControllerProps) {
  const controller = createSystemProfilesController(props);
  const [toolbarActionMount, setToolbarActionMount] =
    createSignal<HTMLDivElement>();
  const {
    agenda,
    busyPresetId,
    compositionPresets,
    embeddingPresets,
    providerError,
    refreshPresets,
    refreshProviders,
    sequentialPresets,
    setAgenda,
  } = controller;

  const runProfileCount = () =>
    (compositionPresets()?.presets.length ?? 0) +
    (sequentialPresets()?.presets.length ?? 0);

  function selectAgenda(value: string) {
    if (value === "run" || value === "embedding" || value === "contracts") {
      setAgenda(value);
    }
  }

  return (
    <div class="profiles-agenda">
      <div class="profile-agenda-toolbar">
        <div class="profile-agenda-toolbar__primary">
          <select
            class="profile-agenda-select"
            aria-label="Profile category"
            value={agenda()}
            onChange={(event) => selectAgenda(event.currentTarget.value)}
          >
            <option value="run">Run profiles · {runProfileCount()}</option>
            <option value="embedding">
              Embedding profiles · {embeddingPresets()?.presets.length ?? 0}
            </option>
            <option value="contracts">
              Capability contracts · {props.profiles?.profiles.length ?? 0}
            </option>
          </select>
          <div
            class="profile-agenda-toolbar__category-actions"
            ref={setToolbarActionMount}
          />
        </div>
        <div class="profile-agenda-toolbar__actions">
          <ProfileHelpTip
            ariaLabel="About profiles"
            label="Profiles are reusable Core-owned capability compositions. Each profile family maintains its own explicit default."
          />
          <UiTooltip label="Reload profile providers and presets from Core">
            {(descriptionId) => (
              <button
                class="profile-icon-action"
                type="button"
                aria-label="Refresh profiles"
                aria-describedby={descriptionId}
                disabled={busyPresetId() !== undefined}
                onClick={() => {
                  void refreshProviders();
                  void refreshPresets();
                }}
              >
                <svg viewBox="0 0 20 20" aria-hidden="true">
                  <path d="M15.1 7.3A5.8 5.8 0 1 0 15.5 12M15.1 3.8v3.7h-3.7" />
                </svg>
              </button>
            )}
          </UiTooltip>
        </div>
      </div>

      <Show when={providerError()}>
        {(message) => <ProfileError message={message()} />}
      </Show>

      <Show when={agenda() === "run"}>
        <SystemRunProfilesPanel
          {...props}
          controller={controller}
          toolbarActionMount={toolbarActionMount}
        />
      </Show>

      <SystemProfileSecondaryPanels
        {...props}
        controller={controller}
        toolbarActionMount={toolbarActionMount}
      />
    </div>
  );
}
