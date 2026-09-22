import { Badge, Button, Tabs } from "@brane-uikit";
import { For, Show, createMemo, createSignal } from "solid-js";
import { Portal } from "solid-js/web";

import type { EmbeddingTargetPreset } from "../../../../contracts/onboarding/onboarding";

import type {
  SystemProfilesController,
  SystemProfilesControllerProps,
} from "./systemProfilesController";
import {
  ProfileDialog,
  ProfileError,
  ProfileHelpTip,
  ProfileStatus,
  providerDisplayName,
} from "./SystemProfilePresentation";
import { UiAlert, UiAsyncButton, UiKeyValueTable } from "../../../ui/UiPrimitives";
import { ProfileDisclosure, ProfileIconAction } from "../configuration/ProfileControls";
import { EmbeddingProfileEditor } from "../configuration/EmbeddingProfileEditor";
import type { RunControlsOperations } from "../../../../contracts/agents/runRequestControls";
import { ContractProfilesPanel } from "./ContractProfilesPanel";

interface SystemProfileSecondaryPanelsProps
  extends SystemProfilesControllerProps {
  controller: SystemProfilesController;
  readonly query?: string;
  readonly toolbarActionMount: () => HTMLDivElement | undefined;
  readonly runControlOperations?: RunControlsOperations;
}

type EmbeddingDialog =
  | { readonly kind: "create" }
  | {
      readonly kind: "edit" | "details" | "delete";
      readonly preset: EmbeddingTargetPreset;
    };

export function SystemProfileSecondaryPanels(
  props: SystemProfileSecondaryPanelsProps,
) {
  const [embeddingDialog, setEmbeddingDialog] = createSignal<EmbeddingDialog>();
  const [makeEmbeddingDefault, setMakeEmbeddingDefault] = createSignal(true);
  const {
    agenticProviders,
    busyPresetId,
    clearDefaultEmbeddingPreset,
    confirmDeleteEmbeddingPreset,
    createEmbeddingPreset,
    embeddingPresetError,
    embeddingPresets,
    providerError,
    replaceEmbeddingPreset,
    setDefaultEmbeddingPreset,
    setEmbeddingDisplayName,
    setEmbeddingModelId,
    setEmbeddingOptions,
    setEmbeddingPresetError,
    setEmbeddingProviderId,
  } = props.controller;

  function openEmbeddingDialog(dialog: EmbeddingDialog): void {
    setEmbeddingPresetError(undefined);
    setEmbeddingDialog(dialog);
  }

  function closeEmbeddingDialog(): void {
    setEmbeddingDialog(undefined);
  }

  function dismissEmbeddingDialog(): void {
    if (busyPresetId() !== undefined) return;
    closeEmbeddingDialog();
    setEmbeddingPresetError(undefined);
  }

  function embeddingEditorOpen(): boolean {
    const dialog = embeddingDialog();
    return dialog?.kind === "create" || dialog?.kind === "edit";
  }

  const embeddingPanelErrors = createMemo<readonly string[]>(() =>
    Array.from(
      new Set(
        [
          embeddingEditorOpen() ? undefined : providerError(),
          embeddingDialog() === undefined ? embeddingPresetError() : undefined,
        ].filter((message): message is string => message !== undefined),
      ),
    ),
  );

  const embeddingEditorErrors = createMemo<readonly string[]>(() =>
    Array.from(
      new Set(
        [providerError(), embeddingPresetError()].filter(
          (message): message is string => message !== undefined,
        ),
      ),
    ),
  );

  const matches = (...values: string[]) => values.join(" ").toLowerCase().includes((props.query ?? "").trim().toLowerCase());
  const embeddings = () => (embeddingPresets()?.presets ?? []).filter(preset => matches(preset.displayName, preset.embeddingModelId, providerDisplayName(preset.embeddingProviderId, preset.embeddingProviderPluginId)));
  return (
    <>
      <Tabs.Content class="profile-category" value="embedding">
        <>
          <Show when={props.toolbarActionMount()}>
            {(mount) => (
              <Portal mount={mount()}>
                <ProfileHelpTip
                  ariaLabel="About embedding profiles"
                  label="Embedding profiles are independent from inference. Their Vector target v1 default applies only to future selections; it never mutates existing corpora, mixes vector spaces, or starts revectorization."
                />
                <Button variant="primary"
                  class="system-action"
                  type="button"
                  disabled={
                    props.operations === undefined ||
                    busyPresetId() !== undefined ||
                    (agenticProviders()?.embeddingProviders.length ?? 0) === 0
                  }
                  onClick={() => {
                    setMakeEmbeddingDefault(true);
                    setEmbeddingDisplayName("");
                    openEmbeddingDialog({ kind: "create" });
                  }}
                >
                  Create embedding target
                </Button>
              </Portal>
            )}
          </Show>

          <section
            class="profile-inventory"
            aria-label="Embedding target presets"
          >
          <For each={embeddingPanelErrors()}>
            {(message) => <ProfileError message={message} />}
          </For>
          <Show
            when={embeddings().length > 0}
            fallback={
              <Show when={!props.controller.presetsLoading()}>
                <p class="system-empty">
                  {props.query?.trim() ? "No matching embedding profiles. Try another search." : "No embedding profiles yet. Create one to save a reusable model choice."}
                </p>
              </Show>
            }
          >
            <div
              class="system-inventory__scroll profile-inventory__scroll"
              aria-label="Embedding target profiles table"
              tabIndex={0}
            >
              <table
                class="system-inventory__table profile-inventory__table"
                aria-label="Saved embedding target profiles"
              >
                  <thead>
                    <tr>
                      <th scope="col">Name</th>
                      <th scope="col">Provider and model</th>
                      <th scope="col">Status</th>
                      <th scope="col">Default</th>
                      <th scope="col" class="profile-inventory__actions-heading">
                        Actions
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <For each={embeddings()}>
                      {(preset) => {
                        const isDefault = () =>
                          embeddingPresets()?.defaultPresetId === preset.presetId;
                        return (
                          <tr data-profile-id={preset.presetId}>
                            <th scope="row">
                              <strong class="profile-inventory__name">
                                {preset.displayName}
                              </strong>
                            </th>
                            <td>
                              <span class="profile-provider-model">{providerDisplayName(preset.embeddingProviderId, preset.embeddingProviderPluginId)} <code>({preset.embeddingModelId})</code></span>
                            </td>
                            <td>
                              <ProfileStatus
                                isDefault={false}
                                availability={preset.availability}
                              />
                            </td>
                            <td>
                              <Show when={isDefault()} fallback={<span class="system-muted">—</span>}><Badge class="br-badge">Default</Badge></Show>
                            </td>
                            <td>
                              <div class="profile-inventory__row-actions">
                                <ProfileIconAction icon="eye"
                                  label={`View details for ${preset.displayName}`}
                                  onClick={() =>
                                    openEmbeddingDialog({
                                      kind: "details",
                                      preset,
                                    })
                                  }
                                 />
                                <ProfileIconAction icon="edit" primary
                                  label={`Edit ${preset.displayName}`}
                                  disabled={
                                    props.operations === undefined ||
                                    busyPresetId() !== undefined ||
                                    !(agenticProviders()?.embeddingProviders ?? []).some(
                                      (provider) =>
                                        provider.providerId ===
                                        preset.embeddingProviderId,
                                    )
                                  }
                                  onClick={() => {
                                    setEmbeddingProviderId(
                                      preset.embeddingProviderId,
                                    );
                                    setEmbeddingModelId(preset.embeddingModelId);
                                    setEmbeddingOptions([]);
                                    setEmbeddingDisplayName(preset.displayName);
                                    openEmbeddingDialog({
                                      kind: "edit",
                                      preset,
                                    });
                                  }}
                                 />
                                <ProfileIconAction icon="star"
                                  label={`${isDefault() ? "Clear default for" : "Make default"} ${preset.displayName}`}
                                  disabled={
                                    props.operations === undefined ||
                                    busyPresetId() !== undefined
                                  }
                                  onClick={() =>
                                    void (isDefault()
                                      ? clearDefaultEmbeddingPreset()
                                      : setDefaultEmbeddingPreset(
                                          preset.presetId,
                                          preset.revision,
                                        ))
                                  }
                                 />
                                <ProfileIconAction icon="trash" danger
                                  label={`Delete ${preset.displayName}`}
                                  disabled={
                                    props.operations === undefined ||
                                    busyPresetId() !== undefined
                                  }
                                  onClick={() =>
                                    openEmbeddingDialog({
                                      kind: "delete",
                                      preset,
                                    })
                                  }
                                 />
                              </div>
                            </td>
                          </tr>
                        );
                      }}
                    </For>
                  </tbody>
              </table>
            </div>
          </Show>

            <p class="profile-inventory__count">Embedding profiles: {embeddings().length}{props.query?.trim() ? ` of ${embeddingPresets()?.presets.length ?? 0}` : ""}</p>
            <Show when={embeddingDialog()}>
              {(dialog) => (
                <ProfileDialog wizard={embeddingEditorOpen()}
                  title={dialog().kind === "create" ? "Create embedding target" : dialog().kind === "edit" ? "Edit embedding target" : dialog().kind === "delete" ? "Delete embedding target?" : "Embedding target details"}
                  closeLabel="Close embedding target dialog" locked={busyPresetId() !== undefined} onClose={dismissEmbeddingDialog}>
                    <Show
                      when={
                        dialog().kind === "create" || dialog().kind === "edit"
                      }
                    >
                      <div class="profile-subdialog__content">
                        <EmbeddingProfileEditor
                          controller={props.controller}
                          editing={dialog().kind === "edit"}
                          available={props.operations !== undefined}
                          discoveryAvailable={props.agenticHost !== undefined}
                          makeDefault={makeEmbeddingDefault()}
                          onMakeDefault={setMakeEmbeddingDefault}
                          onCancel={dismissEmbeddingDialog}
                          notices={
                            <For each={embeddingEditorErrors()}>
                              {(message) => <ProfileError message={message} />}
                            </For>
                          }
                          onFinish={async () => {
                            const value = dialog();
                            const succeeded =
                              value.kind === "edit" && "preset" in value
                                ? await replaceEmbeddingPreset(
                                    value.preset.presetId,
                                    value.preset.revision,
                                  )
                                : await createEmbeddingPreset(
                                    makeEmbeddingDefault(),
                                  );
                            if (succeeded) closeEmbeddingDialog();
                          }}
                        />
                      </div>
                    </Show>

                  <Show
                    when={(() => {
                      const value = dialog();
                      return value.kind === "details" || value.kind === "delete"
                        ? value.preset
                        : undefined;
                    })()}
                  >
                    {(preset) => (
                      <div class="profile-subdialog__details">
                        <Show when={embeddingPresetError()}>
                          {(message) => <ProfileError message={message()} />}
                        </Show>
                        <UiKeyValueTable label="Profile information" compact>
                          <tr><th scope="row">Name</th><td>{preset().displayName}</td></tr>
                          <tr><th scope="row">Provider</th><td>
                              {providerDisplayName(
                                preset().embeddingProviderId,
                                preset().embeddingProviderPluginId,
                              )}
                            </td></tr>
                          <tr><th scope="row">Model</th><td>{preset().embeddingModelId}</td></tr>
                          <tr><th scope="row">Family default</th><td>
                              {embeddingPresets()?.defaultPresetId ===
                              preset().presetId
                                ? "Yes"
                                : "No"}
                            </td></tr>
                          <tr><th scope="row">Availability</th><td>{preset().availability}</td></tr>
                        </UiKeyValueTable>
                        <Show when={preset().availabilityReason}>
                          {(reason) => (
                            <UiAlert severity="warning">
                              {reason()}
                            </UiAlert>
                          )}
                        </Show>
                        <ProfileDisclosure title="Technical details">
                          <UiKeyValueTable label="Profile information" compact>
                            <tr><th scope="row">Preset ID</th><td>{preset().presetId}</td></tr>
                            <tr><th scope="row">Provider ID</th><td>{preset().embeddingProviderId}</td></tr>
                            <tr><th scope="row">Provider plugin</th><td>{preset().embeddingProviderPluginId}</td></tr>
                            <tr><th scope="row">Revision</th><td>{preset().revision}</td></tr>
                            <Show when={preset().resolvedVectorSpaceDigest}>
                              {(digest) => (
                                <tr><th scope="row">Vector space</th><td>
                                    <code>{digest()}</code>
                                  </td></tr>
                              )}
                            </Show>
                          </UiKeyValueTable>
                        </ProfileDisclosure>
                        <Show when={dialog().kind === "delete"}>
                          <UiAlert severity="warning">
                            {embeddingPresets()?.defaultPresetId ===
                            preset().presetId
                              ? "This is the embedding-family default. Deleting it leaves the family without a default until you choose another target."
                              : "This removes the saved target from Core. Existing corpora and vectors are not deleted."}
                          </UiAlert>
                          <div class="profile-subdialog__actions">
                            <Button variant="quiet"
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busyPresetId() !== undefined}
                              onClick={dismissEmbeddingDialog}
                            >
                              Cancel
                            </Button>
                            <UiAsyncButton variant="quiet"
                              class="system-action profile-danger-action"
                              type="button"
                              disabled={
                                props.operations === undefined ||
                                busyPresetId() !== undefined
                              }
                              onClick={async () => {
                                const succeeded =
                                  await confirmDeleteEmbeddingPreset(
                                    preset().presetId,
                                    preset().revision,
                                  );
                                if (succeeded) {
                                  closeEmbeddingDialog();
                                }
                              }}
                            >
                              Delete target
                            </UiAsyncButton>
                          </div>
                        </Show>
                        <Show when={dialog().kind === "details"}>
                          <div class="profile-subdialog__actions">
                            <Button variant="secondary"
                              class="system-action"
                              type="button"
                              onClick={dismissEmbeddingDialog}
                            >
                              Done
                            </Button>
                          </div>
                        </Show>
                      </div>
                    )}
                  </Show>
              </ProfileDialog>
            )}
          </Show>
          </section>
        </>
      </Tabs.Content>

      <Tabs.Content class="profile-category" value="contracts">
        <Show when={props.toolbarActionMount()}>
          {mount => <Portal mount={mount()}>
            <ProfileHelpTip ariaLabel="About capability contract profiles"
              label="Each capability groups its declared contract variants and versions. Expand a row to compare their identities. Policy defaults are available on the applicable capability; plugin settings remain in Modules." />
          </Portal>}
        </Show>
        <ContractProfilesPanel profiles={props.profiles} loading={props.loading} error={props.error}
          query={props.query} runControlOperations={props.runControlOperations} />
      </Tabs.Content>
    </>
  );
}
