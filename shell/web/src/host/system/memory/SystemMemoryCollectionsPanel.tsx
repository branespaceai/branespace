import { IndexProgress } from "../../indexing/IndexingDialog";
import { UiAlert, UiAsyncButton, UiKeyValueTable } from "../../ui/UiPrimitives";
import { ProfileSelect } from "../profiles/configuration/ProfileControls";
import {
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  type JSX,
} from "solid-js";
import type {
  MemoryCollectionNavigationTarget,
  MemoryRebuildLastCheckStatus,
  MemoryRebuildOperations,
  MemoryRebuildPausedReason,
  MemoryRebuildPreview,
  MemoryRebuildRequest,
  MemoryRebuildStatus,
} from "../../../contracts/memory/memoryRebuild";
import type { OperationalFailureOperations } from "../../../bridge/operational/types";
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
  readonly collectionRequest?: { readonly id: number; readonly target: MemoryCollectionNavigationTarget };
  readonly operations?: MemoryRebuildOperations;
  readonly operationalFailures?: OperationalFailureOperations;
  readonly settings?: PluginSettingsOperations;
  readonly settingsCatalog?: ActivatedSettingsCatalog;
  readonly embeddingProfiles: readonly EmbeddingTargetPreset[];
  readonly onChanged?: () => void;
  readonly headerActions?: () => JSX.Element;
}) {
  const [selection, setSelection] = createSignal("");
  const [snapshot, setSnapshot] = createSignal<PluginSettingsSnapshot>();
  const [preview, setPreview] = createSignal<MemoryRebuildPreview>();
  const [status, setStatus] = createSignal<MemoryRebuildStatus>();
  const [error, setError] = createSignal<string>();
  const [checkFeedback, setCheckFeedback] = createSignal<string>();
  const [busy, setBusy] = createSignal(false);
  const [checking, setChecking] = createSignal(false);
  const [embeddingProfile, setEmbeddingProfile] = createSignal("");
  const [uncertain, setUncertain] = createSignal(false);
  let startAttempt:
    | (MemoryRebuildRequest & { approvalDigest: string; actionId: string })
    | undefined;
  let generation = 0;
  let poll: ReturnType<typeof setTimeout> | undefined;
  let disposed = false;
  let lastRefreshedSignature = "";
  const key = (value: MemoryCollectionChoice) =>
    JSON.stringify([value.providerId, value.scopeId]);
  const collection = createMemo(
    () =>
      props.collections.find((value) => key(value) === selection()) ??
      props.collections[0],
  );
  const live = () => ["queued", "running"].includes(status()?.jobState ?? "");
  const embeddingPaused = () =>
    live() &&
    status()?.pausedReason === "outcome_unconfirmed" &&
    status()?.authorizationState === "active";
  const nativeUnconfirmed = () =>
    live() &&
    isNativePausedReason(status()?.pausedReason) &&
    status()?.authorizationState === "active";
  const verifying = () =>
    nativeUnconfirmed() &&
    (checking() || status()?.verificationState === "verifying");
  const waitingForVerification = () => nativeUnconfirmed() && !verifying();
  const paused = () => embeddingPaused() || nativeUnconfirmed();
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
    const request = props.collectionRequest;
    if (!request) return;
    const { target } = request;
    if (target.providerId && target.scopeId) {
      setSelection(JSON.stringify([target.providerId, target.scopeId]));
      setEmbeddingProfile("");
      return;
    }
    const byPlugin = props.collections.find((item) => item.pluginId === target.pluginId);
    if (byPlugin) {
      setSelection(key(byPlugin));
      setEmbeddingProfile("");
    }
  });
  createEffect(() => {
    const current = collection();
    const requestId = props.collectionRequest?.id ?? 0;
    if (!current) {
      lastRefreshedSignature = "";
      return;
    }
    const signature = `${key(current)}|${current.pluginId}|${requestId}`;
    if (signature === lastRefreshedSignature) return;
    lastRefreshedSignature = signature;
    void refresh(current);
  });

  async function refresh(item = collection()) {
    if (!item || !props.settings || !props.operations) return;
    const ticket = ++generation;
    clearTimeout(poll);
    setBusy(true);
    setError(undefined);
    setCheckFeedback(undefined);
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
    refreshOnTerminal = false,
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
        poll = setTimeout(() => void watch(jobId, ticket, false, true), 1500);
      } else if (
        result.jobState === "completed" ||
        (refreshOnTerminal && ["cancelled", "failed"].includes(result.jobState))
      ) {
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
      if (result.jobId) await watch(result.jobId, ticket, true, true);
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
      setCheckFeedback(undefined);
      clearTimeout(poll);
      await watch(job.jobId, ticket, false, true);
    } catch {
      if (ticket === generation)
        setError(
          "Cancellation could not be confirmed. Refresh to check the saved rebuild.",
        );
    } finally {
      if (!disposed && ticket === generation) setBusy(false);
    }
  }

  async function checkNativeStep(usePending = false) {
    const job = status();
    const operational = props.operationalFailures;
    if (!job || !operational || checking() || busy()) return;
    const failureId = job.operationalFailureId;
    if (!failureId) return;
    const pending = job.operationalPendingRecovery;
    const payload = usePending
      ? pending
        ? {
            failureId,
            actionId: pending.actionId,
            expectedRevision: pending.expectedRevision,
            requestId: pending.requestId,
          }
        : undefined
      : job.operationalFailureRevision && job.operationalRecoveryActionId
        ? {
            failureId,
            actionId: job.operationalRecoveryActionId,
            expectedRevision: job.operationalFailureRevision,
            requestId: crypto.randomUUID(),
          }
        : undefined;
    if (!payload) return;
    if (!usePending && job.verificationState === "verifying") return;
    const ticket = generation;
    setChecking(true);
    setError(undefined);
    setCheckFeedback(undefined);
    try {
      const result = await operational.requestOperationalRecovery(payload);
      if (disposed || ticket !== generation) return;
      if (!result.resolved && result.detail) setCheckFeedback(result.detail);
      props.onChanged?.();
      clearTimeout(poll);
      await watch(job.jobId, ticket, false, true);
    } catch {
      if (!disposed && ticket === generation) {
        setCheckFeedback(
          "The verification outcome could not be confirmed. It will not be repeated. Refresh to inspect its saved status.",
        );
        props.onChanged?.();
        clearTimeout(poll);
        await watch(job.jobId, ticket, false, true);
      }
    } finally {
      if (!disposed && ticket === generation) setChecking(false);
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
    setCheckFeedback(undefined);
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
         <header class="memory-collections__header">
            <h3>Memory collections</h3>
            <div class="memory-collections__actions">{props.headerActions?.()}</div>
          </header>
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
        <ProfileSelect label="Memory collection" value={key(collection()!)} disabled={busy() || uncertain()}
          options={props.collections.map(item => ({ value: key(item), label: `${item.scopeId}${item.profileNames.length ? ` · ${item.profileNames.join(", ")}` : ""}` }))}
          onChange={value => { setSelection(value); setEmbeddingProfile(""); }} />
        <UiAsyncButton variant="secondary" class="system-action" type="button" disabled={busy()} onClick={refresh}>Refresh collection</UiAsyncButton>
        <Show when={preview()}>
          {(value) => (
            <>
              <UiAlert severity={value().resultState === "unavailable" ? "warning" : "info"} role="status">{rebuildMessage(value().resultState)}</UiAlert>
              <Show when={value().targetModelId}>
                <UiKeyValueTable label="Collection models" compact>
                  <tr><th scope="row">Current index</th><td>{value().sourceModelId || "Not created"}</td></tr>
                  <tr><th scope="row">Selected model</th><td>{value().targetModelId}</td></tr>
                  <tr><th scope="row">Provider</th><td>{value().targetProviderId}</td></tr>
                </UiKeyValueTable>
              </Show>
            </>
          )}
        </Show>
        <Show
          when={
            snapshot() && selectorPath() && props.embeddingProfiles.length > 0
          }
        >
          <ProfileSelect label="Embedding profile for Memory" value={embeddingProfile()} disabled={busy() || live() || uncertain()}
            options={[{ value: "", label: "Keep current embedding model" }, ...props.embeddingProfiles.map(profile => ({ value: profile.presetId, label: `${profile.displayName} (${profile.embeddingModelId})`, disabled: profile.availability !== "available" }))]}
            onChange={setEmbeddingProfile} />
          <Show when={embeddingProfile()}>
            <p>
              This changes the embedding setting for every collection in this
              Memory plugin. Each existing index is preserved until its
              collection is rebuilt.
            </p>
            <UiAsyncButton variant="primary"
              class="system-action"
              type="button"
              disabled={busy() || live() || uncertain()}
              onClick={useEmbeddingProfile}
            >
              Use embedding profile for Memory
            </UiAsyncButton>
          </Show>
        </Show>
        <Show when={uncertain()}>
          <UiAsyncButton variant="primary"
            class="system-action"
            type="button"
            disabled={busy()}
            onClick={() => start(true)}
          >
            Check the previous start
          </UiAsyncButton>
        </Show>
        <Show when={status()}>
          {(job) => (
            <p role="status">
              Rebuild:{" "}
              {job().authorizationState === "cancel_requested"
                ? "cancellation requested"
                : embeddingPaused()
                  ? "paused (embedding outcome unconfirmed)"
                  : verifying()
                    ? nativeVerifyingLabel(job().pausedReason)
                    : waitingForVerification()
                      ? "waiting for verification"
                      : job().jobState}
              .
            </p>
          )}
        </Show>
        <Show when={embeddingPaused()}>
          <UiAlert severity="warning" role="alert">
            This rebuild is paused because an embedding step ended without a
            confirmed result. Branespace will not repeat model work
            automatically. Cancel this rebuild to discard the unfinished index,
            then start a fresh rebuild.
          </UiAlert>
        </Show>
        <Show when={nativeUnconfirmed()}>
          <UiAlert severity="warning" role="alert">
            {nativeUnconfirmedMessage(status()?.pausedReason)}
            <Show when={checkFeedback() ?? lastCheckNote(status()?.operationalLastCheckStatus)}>
              {(note) => <> {note()}</>}
            </Show>
          </UiAlert>
        </Show>
        <Show when={live()}>
          <Show when={!paused() || verifying()}>
            <IndexProgress entry={{ state: "indexing", jobId: status()?.jobId ?? null, completed: null, total: null }} />
          </Show>
          <Show when={nativeUnconfirmed()}>
            <Show when={status()?.operationalPendingRecovery}>
              <UiAsyncButton
                variant="secondary"
                class="system-action"
                type="button"
                disabled={busy() || checking() || !props.operationalFailures}
                onClick={() => void checkNativeStep(true)}
              >
                Check recovery outcome
              </UiAsyncButton>
            </Show>
            <Show when={status()?.operationalRecoveryActionId}>
              <UiAsyncButton
                variant="primary"
                class="system-action"
                type="button"
                disabled={
                  busy() ||
                  checking() ||
                  verifying() ||
                  !props.operationalFailures ||
                  !status()?.operationalFailureId ||
                  !status()?.operationalFailureRevision
                }
                onClick={() => void checkNativeStep(false)}
              >
                Check again
              </UiAsyncButton>
            </Show>
          </Show>
          <UiAsyncButton variant="quiet"
            class="system-action profile-danger-action"
            type="button"
            disabled={busy() || status()?.authorizationState !== "active"}
            onClick={cancel}
          >
            Cancel rebuild
          </UiAsyncButton>
        </Show>
        <Show
          when={preview()?.resultState === "ready" && !live() && !uncertain()}
        >
          <p>
            {preview()?.externalEgress
              ? "Rebuilding sends the learned memories in this collection to the selected embedding provider using your saved connection. Provider usage charges may apply."
              : "Rebuilding processes this collection with the selected local embedding provider."}{" "}
            Rebuilding may take substantial time. The current index stays intact until its replacement is ready.
          </p>
          <p>
            You approve one rebuild, without per-batch prompts, and allow the
            Memory plugin to use this exact embedding model.
          </p>
          <UiAsyncButton variant="primary"
            class="system-action"
            type="button"
            disabled={busy() || !props.operations}
            onClick={() => start()}
          >
            Approve and rebuild collection
          </UiAsyncButton>
        </Show>
      </Show>
      <Show when={error()}>
        <UiAlert severity="warning" role="alert">{error()}</UiAlert>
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

function isNativePausedReason(
  reason: MemoryRebuildPausedReason | null | undefined,
): boolean {
  return (
    reason === "memory_index_unconfirmed" ||
    reason === "memory_layout_table_unconfirmed" ||
    reason === "memory_layout_grant_unconfirmed"
  );
}

function nativeUnconfirmedMessage(
  reason: MemoryRebuildPausedReason | null | undefined,
): string {
  if (reason === "memory_layout_table_unconfirmed") {
    return "The new layout table hasn’t been confirmed. Your current index is still in use.";
  }
  if (reason === "memory_layout_grant_unconfirmed") {
    return "Access permissions for the new layout haven’t been confirmed. Your current index is still in use.";
  }
  return "The new index hasn’t been confirmed. Your current index is still in use.";
}

function nativeVerifyingLabel(
  reason: MemoryRebuildPausedReason | null | undefined,
): string {
  if (reason === "memory_layout_table_unconfirmed") {
    return "checking layout table";
  }
  if (reason === "memory_layout_grant_unconfirmed") {
    return "checking layout permissions";
  }
  return "checking index";
}

function lastCheckNote(
  status: MemoryRebuildLastCheckStatus | null | undefined,
): string | undefined {
  if (status === "inconclusive") {
    return "The latest check found no confirmed resolution.";
  }
  if (status === "failed") {
    return "The latest recovery attempt failed; the problem remains active.";
  }
  if (status === "outcome_unknown") {
    return "The latest check outcome could not be confirmed.";
  }
  return undefined;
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
