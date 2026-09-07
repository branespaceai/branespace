import { Show, createSignal } from "solid-js";

import {
  createSystemProfilesController,
  type SystemProfilesControllerProps,
} from "./systemProfilesController";
import { SystemProfileSecondaryPanels } from "./SystemProfileSecondaryPanels";
import { ProfileHelpTip } from "./SystemProfilePresentation";
import { SystemRunProfilesPanel } from "./SystemRunProfilesPanel";
import { UiLoadingIndicator, UiTooltip } from "./UiPrimitives";
import {
  createFunctionToolProfilesController,
  type FunctionToolProfileServices,
} from "./functionToolProfilesController";

export function SystemProfilesPanel(
  props: SystemProfilesControllerProps & {
    readonly functionTools?: FunctionToolProfileServices;
  },
) {
  const controller = createSystemProfilesController(props);
  const functionProfiles = createFunctionToolProfilesController({
    get operations() {
      return props.functionTools?.profiles;
    },
    onChanged: () => props.onRunProfilesChanged?.(),
  });
  const [toolbarActionMount, setToolbarActionMount] =
    createSignal<HTMLDivElement>();
  const {
    agenda,
    busyPresetId,
    compositionPresets,
    embeddingPresets,
    providersLoading,
    refreshPresets,
    refreshProviders,
    presetsLoading,
    sequentialPresets,
    setAgenda,
  } = controller;

  const runProfileCount = () =>
    presetsLoading() &&
    compositionPresets() === undefined &&
    sequentialPresets() === undefined
      ? "…"
      : (compositionPresets()?.presets.length ?? 0) +
        (sequentialPresets()?.presets.length ?? 0) +
        functionProfiles.presets().length +
        (functionProfiles.nextAfter() ? "+" : "");
  const embeddingProfileCount = () =>
    presetsLoading() && embeddingPresets() === undefined
      ? "…"
      : (embeddingPresets()?.presets.length ?? 0);
  const contractProfileCount = () =>
    props.loading && props.profiles === undefined
      ? "…"
      : (props.profiles?.profiles.length ?? 0);
  const loadingLabel = () =>
    runProfileCreatePending(busyPresetId())
      ? undefined
      : profileLoadingLabel(
          props.loading,
          providersLoading(),
          presetsLoading(),
        );

  function selectAgenda(value: string) {
    if (value === "run" || value === "embedding" || value === "contracts") {
      setAgenda(value);
    }
  }

  return (
    <div class="profiles-agenda" aria-busy={loadingLabel() !== undefined}>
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
              Embedding profiles · {embeddingProfileCount()}
            </option>
            <option value="contracts">
              Capability contracts · {contractProfileCount()}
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
            label="Profiles save exact provider and tool choices. Core checks their availability and permissions before each Run."
          />
          <UiTooltip label="Reload profile providers and presets from Core">
            {(descriptionId) => (
              <button
                class="profile-icon-action"
                type="button"
                aria-label="Refresh profiles"
                aria-describedby={descriptionId}
                disabled={
                  loadingLabel() !== undefined || busyPresetId() !== undefined
                }
                onClick={() => {
                  void refreshProviders();
                  void refreshPresets();
                  void functionProfiles.refresh();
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

      <Show when={loadingLabel()}>
        {(label) => (
          <UiLoadingIndicator
            class="system-empty"
            label={label()}
            variant="linear"
          />
        )}
      </Show>

      <Show when={agenda() === "run"}>
        <SystemRunProfilesPanel
          {...props}
          controller={controller}
          functionProfiles={functionProfiles}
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

function profileLoadingLabel(
  systemLoading: boolean,
  providersLoading: boolean,
  presetsLoading: boolean,
): string | undefined {
  if (systemLoading || providersLoading || presetsLoading) {
    return "Loading profile catalogs from Core…";
  }
  return undefined;
}

function runProfileCreatePending(busyPresetId: string | undefined): boolean {
  return (
    busyPresetId === "composition-create" ||
    busyPresetId === "sequential-create"
  );
}
