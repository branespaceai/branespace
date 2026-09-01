import { For, Show, createMemo, createSignal } from "solid-js";
import { Portal } from "solid-js/web";

import type { EmbeddingTargetPreset } from "../contracts/onboarding";
import type { ContractProfile } from "../contracts/pluginSystem";

import type {
  SystemProfilesController,
  SystemProfilesControllerProps,
} from "./systemProfilesController";
import {
  ProfileError,
  ProfileHelpTip,
  ProfileStatus,
  humanizeCapability,
  providerDisplayName,
  providerOptionLabel,
} from "./SystemProfilePresentation";
import { UiLoadingIndicator } from "./UiPrimitives";

interface SystemProfileSecondaryPanelsProps
  extends SystemProfilesControllerProps {
  controller: SystemProfilesController;
  readonly toolbarActionMount: () => HTMLDivElement | undefined;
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
  const [embeddingDialog, setEmbeddingDialog] =
    createSignal<EmbeddingDialog>();
  const [makeEmbeddingDefault, setMakeEmbeddingDefault] = createSignal(true);
  const [contractDetails, setContractDetails] =
    createSignal<ContractProfile>();
  const {
    agenda,
    agenticProviders,
    busyPresetId,
    clearDefaultEmbeddingPreset,
    confirmDeleteEmbeddingPreset,
    createEmbeddingPreset,
    discoverEmbeddingOptions,
    embeddingDisplayName,
    embeddingModelId,
    embeddingOptions,
    embeddingPresetError,
    embeddingPresets,
    embeddingProviderId,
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
          embeddingDialog() === undefined
            ? embeddingPresetError()
            : undefined,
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

  return (
    <>
      <Show when={agenda() === "embedding"}>
        <>
          <Show when={props.toolbarActionMount()}>
            {(mount) => (
              <Portal mount={mount()}>
                <ProfileHelpTip
                  ariaLabel="About embedding profiles"
                  label="Embedding profiles are independent from inference. Their Vector target v1 default applies only to future selections; it never mutates existing corpora, mixes vector spaces, or starts revectorization."
                />
                <button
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
                </button>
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
            when={(embeddingPresets()?.presets.length ?? 0) > 0}
            fallback={
              <Show when={!props.controller.presetsLoading()}>
                <p class="system-empty">
                  No embedding targets are saved. Create one to define this
                  family’s reusable default.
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
                      <th scope="col">Provider</th>
                      <th scope="col">Model</th>
                      <th scope="col">Availability</th>
                      <th scope="col">Family default</th>
                      <th scope="col" class="profile-inventory__actions-heading">
                        Actions
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <For each={embeddingPresets()?.presets ?? []}>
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
                              {providerDisplayName(
                                preset.embeddingProviderId,
                                preset.embeddingProviderPluginId,
                              )}
                            </td>
                            <td>{preset.embeddingModelId}</td>
                            <td>
                              <ProfileStatus
                                isDefault={false}
                                availability={preset.availability}
                              />
                            </td>
                            <td>
                              <span
                                class={
                                  isDefault()
                                    ? "profile-family-default profile-family-default--active"
                                    : "profile-family-default"
                                }
                              >
                                {isDefault() ? "Family default" : "Not default"}
                              </span>
                            </td>
                            <td>
                              <div class="profile-inventory__row-actions">
                                <button
                                  class="system-action system-action--quiet"
                                  type="button"
                                  aria-label={`View details for ${preset.displayName}`}
                                  onClick={() =>
                                    openEmbeddingDialog({
                                      kind: "details",
                                      preset,
                                    })
                                  }
                                >
                                  Details
                                </button>
                                <button
                                  class="system-action system-action--quiet"
                                  type="button"
                                  aria-label={`Edit ${preset.displayName}`}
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
                                >
                                  Edit
                                </button>
                                <button
                                  class="system-action system-action--quiet"
                                  type="button"
                                  aria-label={`${isDefault() ? "Clear default for" : "Make default"} ${preset.displayName}`}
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
                                >
                                  {isDefault() ? "Clear default" : "Set default"}
                                </button>
                                <button
                                  class="system-action system-action--quiet system-action--danger"
                                  type="button"
                                  aria-label={`Delete ${preset.displayName}`}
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
                                >
                                  Delete
                                </button>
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

          <Show when={embeddingDialog()}>
            {(dialog) => (
              <div
                class="profile-subdialog-layer"
                role="presentation"
                onClick={(event) => {
                  if (event.target === event.currentTarget) {
                    dismissEmbeddingDialog();
                  }
                }}
              >
                <section
                  class="profile-subdialog"
                  role="dialog"
                  aria-modal="true"
                  aria-busy={busyPresetId() === "embedding-options"}
                  aria-labelledby={`embedding-${dialog().kind}-title`}
                  tabIndex={-1}
                  onKeyDown={(event) => {
                    if (event.key === "Escape") dismissEmbeddingDialog();
                  }}
                >
                  <header class="profile-subdialog__header">
                    <div>
                      <p class="system-chart__eyebrow">Embedding targets</p>
                      <h4 id={`embedding-${dialog().kind}-title`}>
                        {dialog().kind === "create"
                          ? "Create embedding target"
                          : dialog().kind === "edit"
                            ? "Edit embedding target"
                            : dialog().kind === "delete"
                              ? "Delete embedding target?"
                              : "Embedding target details"}
                      </h4>
                    </div>
                    <button
                      class="profile-subdialog__close"
                      type="button"
                      aria-label="Close embedding target dialog"
                      onClick={dismissEmbeddingDialog}
                    >
                      ×
                    </button>
                  </header>

                  <Show
                    when={
                      dialog().kind === "create" || dialog().kind === "edit"
                    }
                  >
                    <div class="profile-subdialog__content">
                      <For each={embeddingEditorErrors()}>
                        {(message) => <ProfileError message={message} />}
                      </For>
                      <Show when={busyPresetId() === "embedding-options"}>
                        <UiLoadingIndicator
                          class="system-empty"
                          label="Fetching available embedding models…"
                          variant="linear"
                        />
                      </Show>
                      <div class="profile-builder-fields">
                        <label>
                          <span>Embedding provider</span>
                          <select
                            value={embeddingProviderId()}
                            disabled={
                              props.operations === undefined ||
                              busyPresetId() !== undefined
                            }
                            onChange={(event) => {
                              setEmbeddingProviderId(event.currentTarget.value);
                              setEmbeddingModelId("");
                              setEmbeddingOptions([]);
                            }}
                          >
                            <For
                              each={agenticProviders()?.embeddingProviders ?? []}
                            >
                              {(provider) => (
                                <option value={provider.providerId}>
                                  {providerOptionLabel(
                                    provider,
                                    agenticProviders()?.embeddingProviders ?? [],
                                  )}
                                </option>
                              )}
                            </For>
                          </select>
                        </label>
                        <label>
                          <span>Embedding model</span>
                          <Show
                            when={embeddingOptions().length > 0}
                            fallback={
                              <input
                                aria-label="Embedding model ID"
                                placeholder="Enter an embedding model ID"
                                value={embeddingModelId()}
                                disabled={
                                  props.operations === undefined ||
                                  busyPresetId() !== undefined
                                }
                                onInput={(event) =>
                                  setEmbeddingModelId(event.currentTarget.value)
                                }
                              />
                            }
                          >
                            <select
                              aria-label="Embedding model ID"
                              value={embeddingModelId()}
                              disabled={
                                props.operations === undefined ||
                                busyPresetId() !== undefined
                              }
                              onChange={(event) =>
                                setEmbeddingModelId(event.currentTarget.value)
                              }
                            >
                              <For each={embeddingOptions()}>
                                {(option) => (
                                  <option value={option.modelId}>
                                    {option.modelId} · {option.dimensions}d
                                  </option>
                                )}
                              </For>
                            </select>
                          </Show>
                        </label>
                        <label class="profile-builder-fields__wide">
                          <span>Target name</span>
                          <input
                            aria-label="Embedding preset name"
                            placeholder="e.g. Local semantic memory"
                            value={embeddingDisplayName()}
                            disabled={
                              props.operations === undefined ||
                              busyPresetId() !== undefined
                            }
                            onInput={(event) =>
                              setEmbeddingDisplayName(event.currentTarget.value)
                            }
                          />
                        </label>
                      </div>
                      <p class="profile-subdialog__note">
                        {dialog().kind === "create"
                          ? "Create a reusable target for this embedding family. This does not revectorize existing data."
                          : "Saving replaces this exact Core revision. It does not revectorize existing data or change the family default."}
                      </p>
                      <Show when={dialog().kind === "create"}>
                        <label class="profile-subdialog__default-choice">
                          <input
                            type="checkbox"
                            checked={makeEmbeddingDefault()}
                            disabled={busyPresetId() !== undefined}
                            onChange={(event) =>
                              setMakeEmbeddingDefault(event.currentTarget.checked)
                            }
                          />
                          <span>
                            Make this the explicit embedding-family default
                          </span>
                        </label>
                      </Show>
                      <div class="profile-subdialog__actions">
                        <button
                          class="system-action system-action--quiet"
                          type="button"
                          disabled={
                            props.operations === undefined ||
                            props.agenticHost === undefined ||
                            !embeddingProviderId() ||
                            busyPresetId() !== undefined
                          }
                          onClick={() => void discoverEmbeddingOptions()}
                        >
                          Discover models
                        </button>
                        <button
                          class="system-action system-action--quiet"
                          type="button"
                          disabled={busyPresetId() !== undefined}
                          onClick={dismissEmbeddingDialog}
                        >
                          Cancel
                        </button>
                        <button
                          class="system-action"
                          type="button"
                          disabled={
                            props.operations === undefined ||
                            !embeddingProviderId() ||
                            !embeddingModelId().trim() ||
                            busyPresetId() !== undefined
                          }
                          onClick={async () => {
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
                            if (succeeded) {
                              closeEmbeddingDialog();
                            }
                          }}
                        >
                          {dialog().kind === "edit"
                            ? "Save changes"
                            : makeEmbeddingDefault()
                              ? "Create and set default"
                              : "Create target"}
                        </button>
                      </div>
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
                        <dl>
                          <div>
                            <dt>Name</dt>
                            <dd>{preset().displayName}</dd>
                          </div>
                          <div>
                            <dt>Provider</dt>
                            <dd>
                              {providerDisplayName(
                                preset().embeddingProviderId,
                                preset().embeddingProviderPluginId,
                              )}
                            </dd>
                          </div>
                          <div>
                            <dt>Model</dt>
                            <dd>{preset().embeddingModelId}</dd>
                          </div>
                          <div>
                            <dt>Family default</dt>
                            <dd>
                              {embeddingPresets()?.defaultPresetId ===
                              preset().presetId
                                ? "Yes"
                                : "No"}
                            </dd>
                          </div>
                          <div>
                            <dt>Availability</dt>
                            <dd>{preset().availability}</dd>
                          </div>
                        </dl>
                        <Show when={preset().availabilityReason}>
                          {(reason) => (
                            <p class="system-note system-note--attention">
                              {reason()}
                            </p>
                          )}
                        </Show>
                        <details class="profile-technical-details">
                          <summary>Technical details</summary>
                          <dl>
                            <div>
                              <dt>Preset ID</dt>
                              <dd>{preset().presetId}</dd>
                            </div>
                            <div>
                              <dt>Provider ID</dt>
                              <dd>{preset().embeddingProviderId}</dd>
                            </div>
                            <div>
                              <dt>Provider plugin</dt>
                              <dd>{preset().embeddingProviderPluginId}</dd>
                            </div>
                            <div>
                              <dt>Revision</dt>
                              <dd>{preset().revision}</dd>
                            </div>
                            <Show when={preset().resolvedVectorSpaceDigest}>
                              {(digest) => (
                                <div>
                                  <dt>Vector space</dt>
                                  <dd>
                                    <code>{digest()}</code>
                                  </dd>
                                </div>
                              )}
                            </Show>
                          </dl>
                        </details>
                        <Show when={dialog().kind === "delete"}>
                          <p class="profile-subdialog__warning">
                            {embeddingPresets()?.defaultPresetId ===
                            preset().presetId
                              ? "This is the embedding-family default. Deleting it leaves the family without a default until you choose another target."
                              : "This removes the saved target from Core. Existing corpora and vectors are not deleted."}
                          </p>
                          <div class="profile-subdialog__actions">
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busyPresetId() !== undefined}
                              onClick={dismissEmbeddingDialog}
                            >
                              Cancel
                            </button>
                            <button
                              class="system-action system-action--danger"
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
                            </button>
                          </div>
                        </Show>
                        <Show when={dialog().kind === "details"}>
                          <div class="profile-subdialog__actions">
                            <button
                              class="system-action"
                              type="button"
                              onClick={dismissEmbeddingDialog}
                            >
                              Done
                            </button>
                          </div>
                        </Show>
                      </div>
                    )}
                  </Show>
                </section>
              </div>
            )}
          </Show>
          </section>
        </>
      </Show>

      <Show when={agenda() === "contracts"}>
        <>
          <Show when={props.toolbarActionMount()}>
            {(mount) => (
              <Portal mount={mount()}>
                <ProfileHelpTip
                  ariaLabel="About capability contract profiles"
                  label="Capability contract profiles are read-only identities published by plugins; they are not user run profiles. Create, edit, default, and delete apply only to run and embedding profiles."
                />
              </Portal>
            )}
          </Show>

          <section
            class="profile-inventory"
            aria-label="Capability contract profiles"
          >
          <Show when={props.error}>
            {(message) => <ProfileError message={message()} />}
          </Show>
          <Show when={props.profiles?.structurallyValid === false}>
            <ProfileError message="Core reports that the capability-contract catalog is structurally invalid." />
          </Show>
          <Show when={props.profiles?.allReferencesResolved === false}>
            <ProfileError message="Core reports unresolved capability-contract references." />
          </Show>
          <Show
            when={(props.profiles?.profiles.length ?? 0) > 0}
            fallback={
              <Show when={!props.loading && props.error === undefined}>
                <p class="system-empty">No capability contract profiles found.</p>
              </Show>
            }
          >
            <div
              class="system-inventory__scroll profile-inventory__scroll"
              aria-label="Capability contract profiles table"
              tabIndex={0}
            >
              <table
                class="system-inventory__table profile-inventory__table"
                aria-label="Capability contract profiles"
              >
                <thead>
                  <tr>
                    <th scope="col">Capability</th>
                    <th scope="col">Steward</th>
                    <th scope="col">Media type</th>
                    <th scope="col" class="profile-inventory__actions-heading">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <For each={props.profiles?.profiles ?? []}>
                    {(profile) => (
                      <tr>
                        <th scope="row">
                          {humanizeCapability(profile.capabilityName)}
                        </th>
                        <td>
                          {providerDisplayName(
                            profile.stewardPluginId,
                            profile.stewardPluginId,
                          )}
                        </td>
                        <td>{profile.mediaType}</td>
                        <td>
                          <div class="profile-inventory__row-actions">
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              aria-label={`View details for ${humanizeCapability(profile.capabilityName)}`}
                              onClick={() => setContractDetails(profile)}
                            >
                              Details
                            </button>
                          </div>
                        </td>
                      </tr>
                    )}
                  </For>
                </tbody>
              </table>
            </div>
          </Show>
          <Show when={contractDetails()}>
            {(profile) => (
              <div
                class="profile-subdialog-layer"
                role="presentation"
                onClick={(event) => {
                  if (event.target === event.currentTarget) {
                    setContractDetails(undefined);
                  }
                }}
              >
                <section
                  class="profile-subdialog"
                  role="dialog"
                  aria-modal="true"
                  aria-labelledby="contract-profile-details-title"
                  tabIndex={-1}
                  onKeyDown={(event) => {
                    if (event.key === "Escape") setContractDetails(undefined);
                  }}
                >
                  <header class="profile-subdialog__header">
                    <div>
                      <p class="system-chart__eyebrow">
                        Capability contract
                      </p>
                      <h4 id="contract-profile-details-title">
                        {humanizeCapability(profile().capabilityName)}
                      </h4>
                    </div>
                    <button
                      class="profile-subdialog__close"
                      type="button"
                      aria-label="Close capability contract details"
                      onClick={() => setContractDetails(undefined)}
                    >
                      ×
                    </button>
                  </header>
                  <div class="profile-subdialog__details">
                    <dl>
                      <div>
                        <dt>Steward</dt>
                        <dd>
                          {providerDisplayName(
                            profile().stewardPluginId,
                            profile().stewardPluginId,
                          )}
                        </dd>
                      </div>
                      <div>
                        <dt>Media type</dt>
                        <dd>{profile().mediaType}</dd>
                      </div>
                    </dl>
                    <details class="profile-technical-details" open>
                      <summary>Technical identities</summary>
                      <dl>
                        <div>
                          <dt>Profile ID</dt>
                          <dd>{profile().profileId}</dd>
                        </div>
                        <div>
                          <dt>Capability</dt>
                          <dd>{profile().capabilityName}</dd>
                        </div>
                        <div>
                          <dt>Steward plugin</dt>
                          <dd>{profile().stewardPluginId}</dd>
                        </div>
                        <div>
                          <dt>Contract ID</dt>
                          <dd>{profile().contractId}</dd>
                        </div>
                        <div>
                          <dt>Contract digest</dt>
                          <dd>
                            <code>{profile().contractDigest}</code>
                          </dd>
                        </div>
                        <div>
                          <dt>Request schema</dt>
                          <dd>{profile().requestSchemaId}</dd>
                        </div>
                        <div>
                          <dt>Response schema</dt>
                          <dd>{profile().responseSchemaId}</dd>
                        </div>
                      </dl>
                    </details>
                    <div class="profile-subdialog__actions">
                      <button
                        class="system-action"
                        type="button"
                        onClick={() => setContractDetails(undefined)}
                      >
                        Done
                      </button>
                    </div>
                  </div>
                </section>
              </div>
            )}
          </Show>
          </section>
        </>
      </Show>
    </>
  );
}
