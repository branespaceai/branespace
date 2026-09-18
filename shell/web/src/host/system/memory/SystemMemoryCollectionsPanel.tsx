import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
} from "solid-js";
import type {
  MemoryRebuildOperations,
  MemoryRebuildPreview,
  MemoryRebuildRequest,
  MemoryRebuildStatus,
} from "../../../contracts/memory/memoryRebuild";
import type { EmbeddingTargetPreset } from "../../../contracts/onboarding/onboarding";
import type { ActivatedSettingsCatalog } from "../../../contracts/plugins/pluginSystem";
import type {
  JsonValue,
  PluginSettingsOperations,
  PluginSettingsSnapshot,
} from "../../../contracts/plugins/pluginSettings";

export interface MemoryCollectionChoice {
  readonly pluginId: string;
  readonly providerId: string;
  readonly scopeId: string;
  readonly profileNames: readonly string[];
}

export function SystemMemoryCollectionsPanel(props: {
  readonly collections: readonly MemoryCollectionChoice[];
  readonly operations?: MemoryRebuildOperations;
  readonly settings?: PluginSettingsOperations;
  readonly settingsCatalog?: ActivatedSettingsCatalog;
  readonly embeddingProfiles: readonly EmbeddingTargetPreset[];
  readonly onChanged?: () => void;
}) {
  const [selection, setSelection] = createSignal("");
  const [snapshot, setSnapshot] = createSignal<PluginSettingsSnapshot>();
  const [preview, setPreview] = createSignal<MemoryRebuildPreview>();
  const [status, setStatus] = createSignal<MemoryRebuildStatus>();
  const [error, setError] = createSignal<string>();
  const [busy, setBusy] = createSignal(false);
  const [embeddingProfile, setEmbeddingProfile] = createSignal("");
  const [uncertain, setUncertain] = createSignal(false);
  let startAttempt:
    | (MemoryRebuildRequest & { approvalDigest: string; actionId: string })
    | undefined;
  let generation = 0;
  let poll: ReturnType<typeof setTimeout> | undefined;
  let disposed = false;
  const key = (value: MemoryCollectionChoice) =>
    JSON.stringify([value.providerId, value.scopeId]);
  const collection = createMemo(
    () =>
      props.collections.find((value) => key(value) === selection()) ??
      props.collections[0],
  );
  const live = () => ["queued", "running"].includes(status()?.jobState ?? "");
  const request = (): MemoryRebuildRequest | undefined => {
    const item = collection();
    const settings = snapshot();
    return item && settings
      ? {
          memoryProviderId: item.providerId,
          memoryScopeId: item.scopeId,
          expectedSettingsRevision: settings.revision,
        }
      : undefined;
  };
  const selectorPath = () => {
    const schema = props.settingsCatalog?.schemas.find(
      (entry) => entry.pluginId === collection()?.pluginId,
    )?.schema;
    return embeddingSelectorPath(schema);
  };

  onCleanup(() => {
    disposed = true;
    generation++;
    clearTimeout(poll);
  });
  createEffect(() => {
    const current = collection();
    if (current) void refresh(current);
  });

  async function refresh(item = collection()) {
    if (!item || !props.settings || !props.operations) return;
    const ticket = ++generation;
    clearTimeout(poll);
    setBusy(true);
    setError(undefined);
    setPreview(undefined);
    setStatus(undefined);
    setSnapshot(undefined);
    try {
      const values = await props.settings.listPluginSettings();
      const settings = values.snapshots.find(
        (value) => value.pluginId === item.pluginId,
      );
      if (!settings) throw new Error("settings_unavailable");
      const result = await props.operations.previewMemoryRebuild({
        memoryProviderId: item.providerId,
        memoryScopeId: item.scopeId,
        expectedSettingsRevision: settings.revision,
      });
      if (disposed || ticket !== generation) return;
      setSnapshot(settings);
      setPreview(result);
      if (result.latestJobId) await watch(result.latestJobId, ticket);
    } catch {
      if (!disposed && ticket === generation)
        setError(
          "Could not inspect this collection. Check the Memory module and its saved provider connection, then refresh.",
        );
    } finally {
      if (!disposed && ticket === generation) setBusy(false);
    }
  }

  async function watch(
    jobId: string,
    ticket = generation,
    settlesStart = false,
  ) {
    try {
      const result = await props.operations!.memoryRebuildStatus(jobId);
      if (disposed || ticket !== generation) return;
      setStatus(result);
      if (settlesStart) {
        setUncertain(false);
        startAttempt = undefined;
      }
      if (["queued", "running"].includes(result.jobState)) {
        poll = setTimeout(() => void watch(jobId, ticket), 1500);
      } else if (result.jobState === "completed") {
        props.onChanged?.();
        const input = request();
        if (input) {
          const current = await props.operations!.previewMemoryRebuild(input);
          if (!disposed && ticket === generation) setPreview(current);
        }
      }
    } catch {
      if (!disposed && ticket === generation)
        setError(
          "Could not read rebuild progress. Refresh to check its saved status.",
        );
    }
  }

  async function start(reconcile = false) {
    const input = request();
    const approved = preview()?.approvalDigest;
    if (
      !input ||
      !approved ||
      !props.operations ||
      busy() ||
      live() ||
      (uncertain() && !reconcile)
    )
      return;
    if (!reconcile)
      startAttempt = {
        ...input,
        approvalDigest: approved,
        actionId: crypto.randomUUID(),
      };
    if (!startAttempt) return;
    const ticket = generation;
    setBusy(true);
    setUncertain(true);
    setError(undefined);
    try {
      const result = await props.operations.startMemoryRebuild(startAttempt);
      if (disposed || ticket !== generation) return;
      setPreview(result);
      if (result.jobId) await watch(result.jobId, ticket, true);
      else if (result.resultState === "outcome_unknown") {
        setUncertain(true);
        setError(
          "The start could not be confirmed. Refresh to check the saved rebuild before trying again.",
        );
      } else {
        setUncertain(false);
        startAttempt = undefined;
        setError(rebuildMessage(result.resultState));
      }
    } catch {
      if (!disposed && ticket === generation) {
        setUncertain(true);
        setError(
          "The start could not be confirmed. Refresh to check the saved rebuild before trying again.",
        );
      }
    } finally {
      if (!disposed && ticket === generation) setBusy(false);
    }
  }

  async function cancel() {
    const job = status();
    if (!job || !props.operations) return;
    const ticket = generation;
    setBusy(true);
    setError(undefined);
    try {
      await props.operations.cancelMemoryRebuild(
        job.jobId,
        crypto.randomUUID(),
      );
      await watch(job.jobId, ticket);
    } catch {
      if (ticket === generation)
        setError(
          "Cancellation could not be confirmed. Refresh to check the saved rebuild.",
        );
    } finally {
      if (!disposed && ticket === generation) setBusy(false);
    }
  }

  async function useEmbeddingProfile() {
    const target = props.embeddingProfiles.find(
      (value) => value.presetId === embeddingProfile(),
    );
    const saved = snapshot();
    const path = selectorPath();
    if (!target || !saved || !path || !props.settings || busy() || live())
      return;
    const ticket = generation;
    setBusy(true);
    setError(undefined);
    setPreview(undefined);
    try {
      const settings = replaceSelector(saved.settings, path, {
        provider_id: target.embeddingProviderId,
        model_id: target.embeddingModelId,
      });
      await props.settings.replacePluginSettings({
        pluginId: saved.pluginId,
        expectedRevision: saved.revision,
        settings,
      });
      if (!disposed && ticket === generation) {
        props.onChanged?.();
        await refresh();
      }
    } catch {
      if (!disposed && ticket === generation)
        setError(
          "Could not change the Memory embedding profile. Refresh and check its provider connection.",
        );
    } finally {
      if (!disposed && ticket === generation) setBusy(false);
    }
  }

  return (
    <section
      class="profile-details memory-collections"
      aria-label="Memory collections"
    >
      <h3>Memory collections</h3>
      <p>
        A collection holds learned memories shared by profiles that use the same
        Memory plugin and collection name. “default” is the shared collection.
        Your conversation history is stored separately.
      </p>
      <Show
        when={props.collections.length > 0}
        fallback={
          <p class="system-empty">
            Enable Memory in a Run profile to choose its collection.
          </p>
        }
      >
        <label>
          <span>Collection</span>
          <select
            class="profile-agenda-select"
            aria-label="Memory collection"
            value={key(collection()!)}
            disabled={busy() || uncertain()}
            onChange={(event) => {
              setSelection(event.currentTarget.value);
              setEmbeddingProfile("");
            }}
          >
            <For each={props.collections}>
              {(item) => (
                <option value={key(item)}>
                  {item.scopeId}{item.profileNames.length > 0 ? ` · ${item.profileNames.join(", ")}` : ""}
                </option>
              )}
            </For>
          </select>
        </label>
        <button
          class="system-action system-action--quiet"
          type="button"
          disabled={busy()}
          onClick={() => void refresh()}
        >
          {busy() ? "Checking…" : "Refresh collection"}
        </button>
        <Show when={preview()}>
          {(value) => (
            <>
              <p role="status">{rebuildMessage(value().resultState)}</p>
              <Show when={value().targetModelId}>
                <p>
                  Index: {value().sourceModelId}. Selected embedding model:{" "}
                  <strong>{value().targetModelId}</strong> (
                  {value().targetProviderId}).
                </p>
              </Show>
            </>
          )}
        </Show>
        <Show
          when={
            snapshot() && selectorPath() && props.embeddingProfiles.length > 0
          }
        >
          <label>
            <span>Embedding profile for Memory</span>
            <select
              class="profile-agenda-select"
              aria-label="Embedding profile for Memory"
              value={embeddingProfile()}
              disabled={busy() || live() || uncertain()}
              onChange={(event) =>
                setEmbeddingProfile(event.currentTarget.value)
              }
            >
              <option value="">Keep current embedding model</option>
              <For each={props.embeddingProfiles}>
                {(profile) => (
                  <option
                    value={profile.presetId}
                    disabled={profile.availability !== "available"}
                  >
                    {profile.displayName} · {profile.embeddingModelId}
                  </option>
                )}
              </For>
            </select>
          </label>
          <Show when={embeddingProfile()}>
            <p>
              This changes the embedding setting for every collection in this
              Memory plugin. Each existing index is preserved until its
              collection is rebuilt.
            </p>
            <button
              class="system-action"
              type="button"
              disabled={busy() || live() || uncertain()}
              onClick={() => void useEmbeddingProfile()}
            >
              Use embedding profile for Memory
            </button>
          </Show>
        </Show>
        <Show when={uncertain()}>
          <button
            class="system-action"
            type="button"
            disabled={busy()}
            onClick={() => void start(true)}
          >
            Check the previous start
          </button>
        </Show>
        <Show when={status()}>
          {(job) => (
            <p role="status">
              Rebuild:{" "}
              {job().authorizationState === "cancel_requested"
                ? "cancellation requested"
                : job().jobState}
              .
            </p>
          )}
        </Show>
        <Show when={live()}>
          <button
            class="system-action"
            type="button"
            disabled={busy() || status()?.authorizationState !== "active"}
            onClick={() => void cancel()}
          >
            Cancel rebuild
          </button>
        </Show>
        <Show
          when={preview()?.resultState === "ready" && !live() && !uncertain()}
        >
          <p>
            {preview()?.externalEgress
              ? "Rebuilding sends the learned memories in this collection to the selected embedding provider using your saved connection. Provider usage charges may apply."
              : "Rebuilding processes this collection with the selected local embedding provider."}{" "}
            The current index stays intact until its replacement is ready.
          </p>
          <p>
            You approve one rebuild, without per-batch prompts, and allow the
            Memory plugin to use this exact embedding model.
          </p>
          <button
            class="system-action"
            type="button"
            disabled={busy() || !props.operations}
            onClick={() => void start()}
          >
            Approve and rebuild collection
          </button>
        </Show>
      </Show>
      <Show when={error()}>
        <p class="system-callout system-callout--warning" role="alert">
          {error()}
        </p>
      </Show>
    </section>
  );
}

export function rebuildMessage(state: string): string {
  return (
    (
      {
        ready:
          "This collection needs rebuilding for the selected embedding model.",
        compatible:
          "This collection is ready to use. Its existing embeddings are compatible; no rebuild is needed.",
        no_generation:
          "This collection is empty. Memory will create its index when it first retains a memory.",
        queued: "The rebuild is queued and will continue in the background.",
        completed: "The collection is ready to use.",
        revision_conflict:
          "Memory settings changed. Refresh the collection before continuing.",
        consent_required:
          "The collection or embedding target changed. Refresh and review the new rebuild preview.",
        conflict:
          "A rebuild is already in progress. Refresh to see its status.",
        authority_denied:
          "The selected embedding model is not authorized. Refresh and approve the collection rebuild.",
        unavailable:
          "The Memory collection is unavailable. Check the Memory module and its provider connection, then refresh.",
      } as Record<string, string>
    )[state] ?? "Refresh the collection to check the saved rebuild status."
  );
}

function object(
  value: JsonValue | undefined,
): Readonly<Record<string, JsonValue>> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Readonly<Record<string, JsonValue>>)
    : undefined;
}
/** Read the SDK annotation, never a provider-specific settings key. */
export function embeddingSelectorPath(
  schema: JsonValue | undefined,
): readonly string[] | undefined {
  const found: string[][] = [];
  function visit(value: JsonValue | undefined, path: string[]) {
    if (path.length > 8) return;
    const node = object(value);
    const options = object(node?.["x-branespace-options"]);
    if (
      options?.kind === "capability-model-selector" &&
      options.capability === "model.embed" &&
      options.cardinality === "one"
    ) {
      found.push(path);
      return;
    }
    for (const [key, child] of Object.entries(object(node?.properties) ?? {}))
      visit(child, [...path, key]);
  }
  visit(schema, []);
  return found.length === 1 && found[0]!.length > 0 ? found[0] : undefined;
}
function replaceSelector(
  settings: Readonly<Record<string, JsonValue>>,
  path: readonly string[],
  target: JsonValue,
): Readonly<Record<string, JsonValue>> {
  const [head, ...rest] = path;
  if (!head || ["__proto__", "constructor", "prototype"].includes(head))
    throw new Error("Invalid settings path.");
  return {
    ...settings,
    [head]: rest.length
      ? replaceSelector(object(settings[head]) ?? {}, rest, target)
      : target,
  };
}
