import { Show, createSignal, type JSX } from "solid-js";
import type { SystemProfilesController } from "../catalog/systemProfilesController";
import {
  ProfileWizard,
  ProfileReview,
} from "./ProfileWizard";
import {
  providerDisplayName,
  providerOptionLabel,
} from "../catalog/SystemProfilePresentation";
import { ProfileCheckbox, ProfileFetchButton, ProfileModelCombobox, ProfileSelect, ProfileTextField } from "./ProfileControls";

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
      notices={props.notices}
    >
      <section hidden={step() !== "basics"}>
        <div class="profile-editor-fields profile-editor-fields--identity">
          <ProfileTextField label="Profile name" ariaLabel="Embedding preset name" required value={c.embeddingDisplayName()}
            maxLength={128} placeholder="e.g. Local semantic search" disabled={disabled()} onChange={c.setEmbeddingDisplayName} />
        </div>
        <p class="profile-wizard__hint">
          Use one inference profile for replies and an independent embedding
          profile for semantic search. The two can use different providers.
        </p>
      </section>
      <section hidden={step() !== "model"}>
        <div class="profile-editor-fields">
          <ProfileSelect label="Embedding provider" required value={c.embeddingProviderId()} disabled={disabled()}
            options={(c.agenticProviders()?.embeddingProviders ?? []).map(item => ({ value: item.providerId, label: providerOptionLabel(item, c.agenticProviders()?.embeddingProviders ?? []) }))}
            onChange={value => { c.setEmbeddingProviderId(value); c.setEmbeddingModelId(""); c.setEmbeddingOptions([]); }} />
          <ProfileModelCombobox label="Embedding model ID" value={c.embeddingModelId()} disabled={disabled()} allowCustom={c.embeddingOptions().length === 0}
            options={c.embeddingOptions().map(item => ({ value: item.modelId, label: `${item.modelId} · ${item.dimensions} dimensions` }))}
            onChange={c.setEmbeddingModelId} />
        </div>
        <ProfileFetchButton busy={c.busyPresetId() === "embedding-options"}
          disabled={disabled() || !props.discoveryAvailable || !c.embeddingProviderId()}
          onClick={() => void c.discoverEmbeddingOptions()} />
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
          <ProfileCheckbox label="Use as the default" checked={props.makeDefault} disabled={disabled()} onChange={props.onMakeDefault} />
          <p class="profile-wizard__hint">Applies to future embedding selections. Existing profiles and indexes keep their current model.</p>
        </Show>
        <p class="profile-wizard__hint">
          To apply this model to learned Memory, choose it in Memory collections
          and rebuild only when needed.
        </p>
      </section>
    </ProfileWizard>
  );
}
