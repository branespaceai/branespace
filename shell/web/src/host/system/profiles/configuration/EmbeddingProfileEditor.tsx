import { For, Show, createSignal, type JSX } from "solid-js";
import type { SystemProfilesController } from "../catalog/systemProfilesController";
import {
  ProfileWizard,
  ProfileFieldLabel,
  ProfileReview,
} from "./ProfileWizard";
import {
  providerDisplayName,
  providerOptionLabel,
} from "../catalog/SystemProfilePresentation";
import { UiLoadingIndicator } from "../../../ui/UiPrimitives";

export function EmbeddingProfileEditor(props: {
  readonly controller: SystemProfilesController;
  readonly editing: boolean;
  readonly available: boolean;
  readonly discoveryAvailable: boolean;
  readonly makeDefault: boolean;
  readonly onMakeDefault: (value: boolean) => void;
  readonly onFinish: () => void;
  readonly onCancel: () => void;
  readonly notices?: JSX.Element;
}) {
  const c = props.controller;
  const [step, setStep] = createSignal("basics");
  const busy = () => c.busyPresetId() !== undefined;
  const disabled = () => !props.available || busy();
  const steps = () => [
    {
      id: "basics",
      title: "Purpose",
      description:
        "An embedding profile turns content into vectors for finding related information. It is separate from the model that writes replies.",
      issue: !c.embeddingDisplayName().trim()
        ? "Give your embedding profile a name."
        : undefined,
    },
    {
      id: "model",
      title: "Embedding model",
      description: "Choose where embeddings are computed and the model to use.",
      issue:
        !c.embeddingProviderId() || !c.embeddingModelId().trim()
          ? "Choose an embedding provider and model."
          : undefined,
    },
    {
      id: "review",
      title: "Review",
      description: "Save this reusable target. Existing indexes are preserved.",
    },
  ];
  const provider = () =>
    c
      .agenticProviders()
      ?.embeddingProviders.find(
        (item) => item.providerId === c.embeddingProviderId(),
      );
  return (
    <ProfileWizard
      steps={steps()}
      step={step()}
      onStep={setStep}
      editing={props.editing}
      busy={busy()}
      canFinish={props.available && steps().every((item) => !item.issue)}
      onFinish={props.onFinish}
      onCancel={props.onCancel}
      notices={
        <>
          {props.notices}
          <Show when={c.busyPresetId() === "embedding-options"}>
            <UiLoadingIndicator
              label="Fetching available embedding models…"
              variant="linear"
            />
          </Show>
        </>
      }
    >
      <section hidden={step() !== "basics"}>
        <div class="profile-editor-fields profile-editor-fields--identity">
          <label>
            <ProfileFieldLabel
              label="Profile name"
              help="Use a recognizable name when choosing an embedding profile for Memory or related content. This name does not change the model or its vectors."
            />
            <input
              aria-label="Embedding preset name"
              value={c.embeddingDisplayName()}
              maxLength={128}
              placeholder="e.g. Local semantic search"
              disabled={disabled()}
              onInput={(event) =>
                c.setEmbeddingDisplayName(event.currentTarget.value)
              }
            />
          </label>
        </div>
        <p class="profile-wizard__hint">
          Use one inference profile for replies and an independent embedding
          profile for semantic search. The two can use different providers.
        </p>
      </section>
      <section hidden={step() !== "model"}>
        <div class="profile-editor-fields">
          <label>
            <ProfileFieldLabel
              label="Embedding provider"
              help="The provider computes vectors. Remote providers receive the content being embedded and may charge for usage; local providers process it on the configured computer."
            />
            <select
              aria-label="Embedding provider"
              value={c.embeddingProviderId()}
              disabled={disabled()}
              onChange={(event) => {
                c.setEmbeddingProviderId(event.currentTarget.value);
                c.setEmbeddingModelId("");
                c.setEmbeddingOptions([]);
              }}
            >
              <option value="">Choose an embedding provider</option>
              <For each={c.agenticProviders()?.embeddingProviders ?? []}>
                {(item) => (
                  <option value={item.providerId}>
                    {providerOptionLabel(
                      item,
                      c.agenticProviders()?.embeddingProviders ?? [],
                    )}
                  </option>
                )}
              </For>
            </select>
          </label>
          <label>
            <ProfileFieldLabel
              label="Embedding model"
              help="Vectors from different models or dimensions cannot generally be compared. Changing a saved profile does not rebuild existing indexes; Memory collections provides that workflow separately."
            />
            <Show
              when={c.embeddingOptions().length > 0}
              fallback={
                <input
                  aria-label="Embedding model ID"
                  value={c.embeddingModelId()}
                  placeholder="Enter a model ID or load available models"
                  disabled={disabled()}
                  onInput={(event) =>
                    c.setEmbeddingModelId(event.currentTarget.value)
                  }
                />
              }
            >
              <select
                aria-label="Embedding model ID"
                value={c.embeddingModelId()}
                disabled={disabled()}
                onChange={(event) =>
                  c.setEmbeddingModelId(event.currentTarget.value)
                }
              >
                <Show
                  when={
                    c.embeddingModelId() &&
                    !c
                      .embeddingOptions()
                      .some((item) => item.modelId === c.embeddingModelId())
                  }
                >
                  <option value={c.embeddingModelId()}>
                    {c.embeddingModelId()} · Not in the latest list
                  </option>
                </Show>
                <For each={c.embeddingOptions()}>
                  {(item) => (
                    <option value={item.modelId}>
                      {item.modelId} · {item.dimensions} dimensions
                    </option>
                  )}
                </For>
              </select>
            </Show>
          </label>
        </div>
        <button
          type="button"
          class="system-action system-action--quiet"
          disabled={
            disabled() || !props.discoveryAvailable || !c.embeddingProviderId()
          }
          onClick={() => void c.discoverEmbeddingOptions()}
        >
          Discover models
        </button>
        <p class="profile-wizard__hint">
          Providers use their saved connections. Manage credentials in Settings
          → Connections.
        </p>
      </section>
      <section hidden={step() !== "review"}>
        <ProfileReview
          items={[
            { label: "Profile", value: c.embeddingDisplayName() },
            {
              label: "Provider",
              value: provider()
                ? providerDisplayName(
                    provider()!.providerId,
                    provider()!.providerPluginId,
                  )
                : "Not selected",
            },
            { label: "Model", value: c.embeddingModelId() },
          ]}
        />
        <Show when={!props.editing}>
          <label class="profile-editor-default">
            <input
              type="checkbox"
              checked={props.makeDefault}
              disabled={disabled()}
              onChange={(event) =>
                props.onMakeDefault(event.currentTarget.checked)
              }
            />
            <span>
              <ProfileFieldLabel
                label="Use as the default"
                help="Sets the preferred embedding target for future selections. Existing profiles, Memory settings and indexes do not change automatically."
              />
              <small>Default for future embedding selections.</small>
            </span>
          </label>
        </Show>
        <p class="profile-wizard__hint">
          To apply this model to learned Memory, choose it in Memory collections
          and rebuild only when needed.
        </p>
      </section>
    </ProfileWizard>
  );
}
