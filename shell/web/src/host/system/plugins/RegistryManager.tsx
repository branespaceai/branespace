import {
  For,
  Show,
  createMemo,
  createSignal,
  createUniqueId,
  onCleanup,
  onMount,
  type JSX,
} from "solid-js";

import { ApiClientError } from "../../../bridge/transport/apiClient";
import type {
  PluginRegistryCatalogPage,
  PluginRegistryKind,
  PluginRegistryList,
  PluginRegistryOperations,
  PluginRegistryProbe,
  PluginRegistrySource,
} from "../../../contracts/plugins/pluginRegistry";
import {
  UiAlert,
  UiLoadingIndicator,
  UiPopoverMenu,
  UiTooltip,
} from "../../ui/UiPrimitives";

interface RegistryManagerProps {
  operations: PluginRegistryOperations | undefined;
  context: "onboarding" | "system";
  onEnabledStateChange?(hasEnabledSource: boolean): void;
  onLocalOnlyChange?(useLocalSourcesOnly: boolean): void;
}

interface CheckedRegistry {
  readonly kind: PluginRegistryKind;
  readonly requestedBaseUrl: string;
  readonly allowInsecureHttp: boolean;
  readonly probe: PluginRegistryProbe;
}

type RegistrySelection = "recommended" | "custom";
type SystemRegistryDialog =
  | "add"
  | "catalog"
  | "delete"
  | "details"
  | "edit";

export function RegistryManager(props: RegistryManagerProps) {
  const [listing, setListing] = createSignal<PluginRegistryList>();
  const [selection, setSelection] = createSignal<RegistrySelection>("recommended");
  const [customUrl, setCustomUrl] = createSignal("");
  const [allowInsecureHttp, setAllowInsecureHttp] = createSignal(false);
  const [checked, setChecked] = createSignal<CheckedRegistry>();
  const [catalog, setCatalog] = createSignal<PluginRegistryCatalogPage>();
  const [catalogSourceId, setCatalogSourceId] = createSignal<string>();
  const [query, setQuery] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  const [loadingSources, setLoadingSources] = createSignal(false);
  const [checking, setChecking] = createSignal(false);
  const [localOnly, setLocalOnly] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [status, setStatus] = createSignal<string>();
  const [deleteConfirmation, setDeleteConfirmation] = createSignal<string>();
  const [editSourceId, setEditSourceId] = createSignal<string>();
  const [editDisplayName, setEditDisplayName] = createSignal("");
  const [editPriority, setEditPriority] = createSignal("");
  const [editEnabled, setEditEnabled] = createSignal(false);
  const [systemDialog, setSystemDialog] = createSignal<SystemRegistryDialog>();
  const [systemSourceId, setSystemSourceId] = createSignal<string>();
  let controller: AbortController | undefined;

  const recommendedUrl = createMemo(
    () => listing()?.recommended.baseUrl ?? "",
  );
  const candidateUrl = createMemo(() =>
    selection() === "recommended" ? recommendedUrl() : customUrl().trim(),
  );
  const sources = createMemo(() =>
    [...(listing()?.sources ?? [])]
      .filter((source) => source.status === "active")
      .sort(
        (left, right) =>
          left.priority - right.priority ||
          (left.sourceId < right.sourceId
            ? -1
            : left.sourceId > right.sourceId
              ? 1
              : 0),
      ),
  );
  const systemSource = createMemo(() =>
    sources().find((source) => source.sourceId === systemSourceId()),
  );
  const checkedSource = createMemo(() => {
    const candidate = checked();
    return candidate === undefined
      ? undefined
      : exactConfiguredSource(sources(), candidate);
  });

  onMount(() => void refreshSources());
  onCleanup(() => controller?.abort());

  function applyListing(next: PluginRegistryList): void {
    setListing(next);
    props.onEnabledStateChange?.(
      next.sources.some((source) => source.status === "active" && source.enabled),
    );
  }

  async function refreshSources(options: { preserveNotice?: boolean } = {}) {
    const operations = props.operations;
    if (operations === undefined) {
      props.onEnabledStateChange?.(false);
      return;
    }
    controller?.abort();
    controller = new AbortController();
    setBusy(true);
    setLoadingSources(true);
    if (!options.preserveNotice) {
      setError(undefined);
      setStatus(undefined);
    }
    try {
      applyListing(
        await operations.listPluginRegistries({ signal: controller.signal }),
      );
    } catch (caught) {
      setError(registryMessage(caught));
      props.onEnabledStateChange?.(false);
    } finally {
      setLoadingSources(false);
      setBusy(false);
    }
  }

  function chooseSelection(next: RegistrySelection): void {
    setSelection(next);
    setChecked(undefined);
    setError(undefined);
    setStatus(undefined);
  }

  function editCustomUrl(value: string): void {
    setCustomUrl(value);
    setChecked(undefined);
    setError(undefined);
    setStatus(undefined);
  }

  function editInsecure(allowed: boolean): void {
    setAllowInsecureHttp(allowed);
    setChecked(undefined);
    setError(undefined);
    setStatus(undefined);
  }

  function continueWithLocalSources(): void {
    setLocalOnly(true);
    setChecked(undefined);
    setError(undefined);
    setStatus(
      "Using Core's local plugin source roots for this Shell session. Continuing this way does not contact a registry and never acquires a plugin.",
    );
    props.onLocalOnlyChange?.(true);
  }

  async function checkRegistry() {
    const operations = props.operations;
    const baseUrl = candidateUrl();
    if (operations === undefined || busy()) return;
    if (!baseUrl) {
      setError("Enter the custom registry base URL before checking it.");
      return;
    }
    controller?.abort();
    controller = new AbortController();
    setBusy(true);
    setChecking(true);
    setChecked(undefined);
    setCatalog(undefined);
    setError(undefined);
    setStatus(undefined);
    try {
      const probe = await operations.probePluginRegistry({
        baseUrl,
        allowInsecureHttp:
          selection() === "recommended"
            ? (listing()?.recommended.allowInsecureHttp ?? false)
            : allowInsecureHttp(),
        signal: controller.signal,
      });
      setChecked({
        kind:
          selection() === "recommended"
            ? (listing()?.recommended.kind ?? "official")
            : "custom",
        requestedBaseUrl: baseUrl,
        allowInsecureHttp:
          selection() === "recommended"
            ? (listing()?.recommended.allowInsecureHttp ?? false)
            : allowInsecureHttp(),
        probe,
      });
      if (!probe.anonymousAccess) {
        setError(
          "This registry requires authentication. Authenticated registry access is not supported by this browsing milestone, so it cannot be added.",
        );
      }
    } catch (caught) {
      setError(registryMessage(caught));
    } finally {
      setChecking(false);
      setBusy(false);
    }
  }

  async function confirmRegistry() {
    const operations = props.operations;
    const candidate = checked();
    if (
      operations === undefined ||
      candidate === undefined ||
      !candidate.probe.anonymousAccess ||
      busy()
    ) {
      return;
    }
    const configured = checkedSource();
    if (configured !== undefined) {
      if (configured.enabled) {
        setStatus(`${configured.displayName} is already added and enabled.`);
        return;
      }
      await toggleSource(configured);
      return;
    }
    controller?.abort();
    controller = new AbortController();
    setBusy(true);
    setError(undefined);
    setStatus(undefined);
    try {
      const existing = sources();
      const priority = nextPriority(existing);
      await operations.addPluginRegistry({
        kind: candidate.kind,
        baseUrl: candidate.requestedBaseUrl,
        allowInsecureHttp: candidate.allowInsecureHttp,
        displayName: candidate.probe.registryName,
        enabled: true,
        priority,
        expectedRegistryId: candidate.probe.registryId,
        expectedIdentityDigest: candidate.probe.identityDigest,
        signal: controller.signal,
      });
      setChecked(undefined);
      if (props.context === "system") closeSystemDialog();
      setStatus(`${candidate.probe.registryName} was added and enabled.`);
      await refreshSources({ preserveNotice: true });
    } catch (caught) {
      await handleCreateFailure(caught, candidate);
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateFailure(
    caught: unknown,
    candidate: CheckedRegistry,
  ): Promise<void> {
    if (caught instanceof ApiClientError && caught.status === 409) {
      await refreshSources({ preserveNotice: true });
      const configured = exactConfiguredSource(sources(), candidate);
      if (configured !== undefined) {
        setError(undefined);
        setStatus(
          configured.enabled
            ? `${configured.displayName} is already added and enabled.`
            : `${configured.displayName} is already added but disabled. Enable the existing source to continue.`,
        );
        return;
      }
      setError(
        "Core reports a registry-source identity conflict. The source list was refreshed and the add command was not retried.",
      );
      return;
    }
    await handleMutationFailure(caught);
  }

  async function toggleSource(source: PluginRegistrySource) {
    const operations = props.operations;
    if (operations === undefined || busy()) return;
    controller?.abort();
    controller = new AbortController();
    setBusy(true);
    setError(undefined);
    setStatus(undefined);
    try {
      await operations.updatePluginRegistry({
        sourceId: source.sourceId,
        expectedRevision: source.revision,
        displayName: source.displayName,
        enabled: !source.enabled,
        priority: source.priority,
        signal: controller.signal,
      });
      setStatus(`${source.displayName} was ${source.enabled ? "disabled" : "enabled"}.`);
      await refreshSources({ preserveNotice: true });
    } catch (caught) {
      await handleMutationFailure(caught, source.sourceId);
    } finally {
      setBusy(false);
    }
  }

  function beginSourceEdit(source: PluginRegistrySource): void {
    setEditSourceId(source.sourceId);
    setEditDisplayName(source.displayName);
    setEditPriority(String(source.priority));
    setEditEnabled(source.enabled);
    if (props.context === "system") {
      setSystemSourceId(source.sourceId);
      setSystemDialog("edit");
    }
    setError(undefined);
    setStatus(undefined);
  }

  function cancelSourceEdit(): void {
    setEditSourceId(undefined);
    setEditDisplayName("");
    setEditPriority("");
    setEditEnabled(false);
  }

  async function saveSourceEdit(source: PluginRegistrySource) {
    const operations = props.operations;
    const displayName = editDisplayName().trim();
    const priority = Number(editPriority());
    if (operations === undefined || busy() || editSourceId() !== source.sourceId) {
      return;
    }
    if (
      !displayName ||
      new TextEncoder().encode(displayName).byteLength > 128
    ) {
      setError("Registry display name must be 1 to 128 UTF-8 bytes.");
      return;
    }
    if (!Number.isInteger(priority) || priority < 0 || priority > 1_000) {
      setError("Registry priority must be an integer from 0 to 1000.");
      return;
    }
    controller?.abort();
    controller = new AbortController();
    setBusy(true);
    setError(undefined);
    setStatus(undefined);
    try {
      await operations.updatePluginRegistry({
        sourceId: source.sourceId,
        expectedRevision: source.revision,
        displayName,
        enabled: editEnabled(),
        priority,
        signal: controller.signal,
      });
      cancelSourceEdit();
      if (props.context === "system") closeSystemDialog();
      setStatus(`${displayName} was saved at a new Core revision.`);
      await refreshSources({ preserveNotice: true });
    } catch (caught) {
      await handleMutationFailure(caught, source.sourceId);
    } finally {
      setBusy(false);
    }
  }

  async function removeSource(source: PluginRegistrySource) {
    const operations = props.operations;
    if (deleteConfirmation() !== source.sourceId) {
      setDeleteConfirmation(source.sourceId);
      setError(undefined);
      setStatus("Select Confirm removal to remove this registry source.");
      return;
    }
    if (operations === undefined || busy()) return;
    controller?.abort();
    controller = new AbortController();
    setBusy(true);
    setDeleteConfirmation(undefined);
    setError(undefined);
    setStatus(undefined);
    try {
      await operations.deletePluginRegistry({
        sourceId: source.sourceId,
        expectedRevision: source.revision,
        signal: controller.signal,
      });
      setCatalog(undefined);
      setCatalogSourceId(undefined);
      if (props.context === "system") closeSystemDialog();
      setStatus(`${source.displayName} was removed.`);
      await refreshSources({ preserveNotice: true });
    } catch (caught) {
      await handleMutationFailure(caught, source.sourceId);
    } finally {
      setBusy(false);
    }
  }

  async function browseSource(source: PluginRegistrySource) {
    const operations = props.operations;
    if (operations === undefined || busy()) return;
    controller?.abort();
    controller = new AbortController();
    setBusy(true);
    setCatalog(undefined);
    setCatalogSourceId(source.sourceId);
    setError(undefined);
    setStatus(undefined);
    try {
      setCatalog(
        await operations.listPluginRegistryCatalog({
          sourceId: source.sourceId,
          page: 1,
          pageSize: 24,
          query: query(),
          signal: controller.signal,
        }),
      );
    } catch (caught) {
      setError(registryMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  function openSystemDialog(
    dialog: SystemRegistryDialog,
    source?: PluginRegistrySource,
  ): void {
    setError(undefined);
    setStatus(undefined);
    if (dialog === "add") setChecked(undefined);
    setSystemSourceId(source?.sourceId);
    setSystemDialog(dialog);
    if (dialog === "delete" && source !== undefined) {
      setDeleteConfirmation(source.sourceId);
    }
  }

  function closeSystemDialog(): void {
    if (systemDialog() === "add") setChecked(undefined);
    setSystemDialog(undefined);
    setSystemSourceId(undefined);
    setDeleteConfirmation(undefined);
    if (editSourceId() !== undefined) cancelSourceEdit();
  }

  function openSystemCatalog(source: PluginRegistrySource): void {
    openSystemDialog("catalog", source);
    void browseSource(source);
  }

  async function handleMutationFailure(caught: unknown, sourceId?: string) {
    if (caught instanceof ApiClientError && caught.status === 409) {
      await refreshSources({ preserveNotice: true });
      setError(
        "Core has a newer registry-source revision. The source list was refreshed and the command was not retried.",
      );
      closeDialogForMissingSource(sourceId);
      return;
    }
    let inspected: PluginRegistrySource | undefined;
    if (sourceId !== undefined && props.operations !== undefined) {
      try {
        inspected = await props.operations.inspectPluginRegistry({ sourceId });
      } catch {
        // The bounded active-source list below remains the common reconciliation
        // fallback when exact tombstone inspection is unavailable.
      }
    }
    await refreshSources({ preserveNotice: true });
    const inspection =
      inspected === undefined
        ? ""
        : ` Core inspection reports ${inspected.status} at revision ${inspected.revision}.`;
    setError(
      `${registryMessage(caught)} The outcome may be unknown.${inspection} Core state was refetched and the command was not retried.`,
    );
    closeDialogForMissingSource(sourceId);
  }

  function closeDialogForMissingSource(sourceId?: string): void {
    if (
      props.context === "system" &&
      sourceId !== undefined &&
      systemSourceId() === sourceId &&
      !sources().some((source) => source.sourceId === sourceId)
    ) {
      closeSystemDialog();
    }
  }

  if (props.context === "system") {
    return (
      <section
        class="registry-agenda"
        aria-label="Plugin registries"
        aria-busy={busy()}
      >
        <div class="registry-agenda-toolbar">
          <div class="registry-agenda-toolbar__primary">
            <div class="registry-agenda-summary" aria-label={`${sources().length} registry sources`}>
              <span>Registry sources</span>
              <strong>{sources().length}</strong>
            </div>
            <UiTooltip label="Add an official or private registry. Core performs no network request until you explicitly check the source.">
              {(descriptionId) => (
                <button
                  class="system-action"
                  type="button"
                  aria-describedby={descriptionId}
                  disabled={props.operations === undefined || busy()}
                  onClick={() => openSystemDialog("add")}
                >
                  Add registry
                </button>
              )}
            </UiTooltip>
          </div>
          <div class="registry-agenda-toolbar__actions">
            <UiTooltip
              label={listing()?.acquisitionUnavailableReason ??
                "Core validates registry identity before saving a source. Catalog browsing never implies plugin acquisition or installation."}
            >
              {(descriptionId) => (
                <button
                  class="registry-icon-action"
                  type="button"
                  aria-label="About plugin registries"
                  aria-describedby={descriptionId}
                >
                  <InfoIcon />
                </button>
              )}
            </UiTooltip>
            <UiTooltip label="Reload registry sources from Core">
              {(descriptionId) => (
                <button
                  class="registry-icon-action"
                  type="button"
                  aria-label="Refresh registry sources"
                  aria-describedby={descriptionId}
                  disabled={props.operations === undefined || busy()}
                  onClick={() => void refreshSources()}
                >
                  <RefreshIcon />
                </button>
              )}
            </UiTooltip>
          </div>
        </div>

        <Show when={props.operations === undefined}>
          <UiAlert severity="error" role="alert">
            Trusted command authority is required to manage registry sources.
          </UiAlert>
        </Show>
        <Show when={systemDialog() === undefined && error()}>
          {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
        </Show>
        <Show when={systemDialog() === undefined && status()}>
          {(text) => <UiAlert severity="success" role="status">{text()}</UiAlert>}
        </Show>

        <div class="registry-inventory">
          <Show when={loadingSources()}>
            <UiLoadingIndicator
              class="registry-inventory__empty"
              label="Loading registry sources from Core…"
              variant="linear"
            />
          </Show>
          <Show
            when={sources().length > 0}
            fallback={
              <Show when={!loadingSources()}>
                <div class="registry-inventory__empty">
                  <strong>No registry sources</strong>
                  <span>Add and verify a source to browse its plugin catalog.</span>
                </div>
              </Show>
            }
          >
            <div
              class="system-inventory__scroll registry-inventory__scroll"
              aria-label="Configured registry sources"
              tabIndex={0}
            >
              <table class="system-inventory__table registry-inventory__table">
                <caption class="system-visually-hidden">
                  Configured registry sources
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Registry</th>
                    <th scope="col">Endpoint</th>
                    <th scope="col">Priority</th>
                    <th scope="col">Status</th>
                    <th scope="col" class="registry-inventory__actions-heading">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  <For each={sources()}>
                    {(source) => (
                      <tr data-registry-source-id={source.sourceId}>
                        <td>
                          <div class="registry-inventory__identity">
                            <RegistryIcon />
                            <div>
                              <strong title={source.displayName}>{source.displayName}</strong>
                              <code title={source.registryId}>{source.registryId}</code>
                            </div>
                          </div>
                        </td>
                        <td>
                          <code class="registry-inventory__endpoint" title={source.baseUrl}>
                            {source.baseUrl}
                          </code>
                        </td>
                        <td>{source.priority}</td>
                        <td>
                          <span class={`registry-state ${source.enabled ? "is-enabled" : ""}`}>
                            {source.enabled ? "Enabled" : "Disabled"}
                          </span>
                        </td>
                        <td>
                          <div class="registry-inventory__row-actions">
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy()}
                              onClick={() => openSystemDialog("details", source)}
                            >
                              Details
                            </button>
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy()}
                              onClick={() => beginSourceEdit(source)}
                            >
                              Edit
                            </button>
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy()}
                              onClick={() => void toggleSource(source)}
                            >
                              {source.enabled ? "Disable" : "Enable"}
                            </button>
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busy() || !source.enabled}
                              onClick={() => openSystemCatalog(source)}
                            >
                              Browse
                            </button>
                            <button
                              class="system-action system-action--quiet system-action--danger"
                              type="button"
                              disabled={busy()}
                              onClick={() => openSystemDialog("delete", source)}
                            >
                              Delete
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
        </div>

        <Show when={systemDialog() === "add"}>
          <RegistrySubdialog
            title="Add plugin registry"
            description="Choose a Core-recommended source or enter a private registry, then verify its exact identity before saving it."
            onClose={closeSystemDialog}
          >
            <fieldset class="registry-choice" disabled={busy() || props.operations === undefined}>
              <legend>Registry source</legend>
              <label>
                <input
                  type="radio"
                  name="registry-kind-system-dialog"
                  value="recommended"
                  checked={selection() === "recommended"}
                  onChange={() => chooseSelection("recommended")}
                />
                <span>
                  <strong>{listing()?.recommended.displayName ?? "Official Branespace Registry"}</strong>
                  <Show
                    when={recommendedUrl()}
                    fallback={<small>Waiting for Core's recommendation…</small>}
                  >
                    {(url) => <code>{url()}</code>}
                  </Show>
                </span>
              </label>
              <label>
                <input
                  type="radio"
                  name="registry-kind-system-dialog"
                  value="custom"
                  checked={selection() === "custom"}
                  onChange={() => chooseSelection("custom")}
                />
                <span>
                  <strong>Custom registry</strong>
                  <small>Corporate LAN, private network, or another compatible source</small>
                </span>
              </label>
            </fieldset>

            <Show when={selection() === "custom"}>
              <div class="registry-custom-fields">
                <label>
                  <span>Custom registry base URL</span>
                  <input
                    type="url"
                    placeholder="https://registry.company.example"
                    value={customUrl()}
                    disabled={busy()}
                    onInput={(event) => editCustomUrl(event.currentTarget.value)}
                  />
                </label>
                <label class="registry-checkbox">
                  <input
                    type="checkbox"
                    checked={allowInsecureHttp()}
                    disabled={busy()}
                    onChange={(event) => editInsecure(event.currentTarget.checked)}
                  />
                  Allow insecure HTTP for this private or local registry
                </label>
              </div>
            </Show>

            <Show when={error()}>
              {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
            </Show>
            <Show when={checking()}>
              <UiLoadingIndicator
                class="registry-catalog__loading"
                label="Checking registry identity with Core…"
                variant="linear"
              />
            </Show>
            <Show when={checked()}>
              {(candidate) => (
                <div class="registry-proof" aria-label="Checked registry identity">
                  <h4>{candidate().probe.registryName}</h4>
                  <dl>
                    <div><dt>Registry ID</dt><dd><code>{candidate().probe.registryId}</code></dd></div>
                    <div><dt>Identity digest</dt><dd><code>{candidate().probe.identityDigest}</code></dd></div>
                    <div><dt>Validated endpoint</dt><dd><code>{candidate().probe.baseUrl}</code></dd></div>
                    <div><dt>Catalog API</dt><dd><code>{candidate().probe.apiBaseUrl}</code></dd></div>
                    <div><dt>Protocol</dt><dd>{candidate().probe.protocolVersion}</dd></div>
                    <div><dt>Anonymous catalog</dt><dd>{candidate().probe.anonymousAccess ? "yes" : "no"}</dd></div>
                  </dl>
                  <UiAlert severity="warning">
                    {candidate().kind === "official"
                      ? "Core has no out-of-band release pin for this registry. Confirmation trusts this exact presented identity for metadata browsing only."
                      : "Confirmation pins this custom registry's exact presented identity for metadata browsing only. This is trust on first use."}
                  </UiAlert>
                </div>
              )}
            </Show>

            <div class="registry-subdialog__actions">
              <button
                class="system-action system-action--quiet"
                type="button"
                disabled={busy()}
                onClick={closeSystemDialog}
              >
                Cancel
              </button>
              <Show
                when={checked()}
                fallback={
                  <button
                    class="system-action"
                    type="button"
                    disabled={props.operations === undefined || busy() || !candidateUrl()}
                    onClick={() => void checkRegistry()}
                  >
                    Check registry
                  </button>
                }
              >
                {(candidate) => (
                  <button
                    class="system-action"
                    type="button"
                    disabled={
                      busy() ||
                      !candidate().probe.anonymousAccess ||
                      checkedSource()?.enabled === true
                    }
                    onClick={() => void confirmRegistry()}
                  >
                    {checkedSource() === undefined
                      ? "Confirm and add"
                      : checkedSource()?.enabled
                        ? "Already added and enabled"
                        : "Enable existing registry"}
                  </button>
                )}
              </Show>
            </div>
          </RegistrySubdialog>
        </Show>

        <Show when={systemDialog() === "details" && systemSource()}>
          {(source) => (
            <RegistrySubdialog
              title={source().displayName}
              description="Core-owned registry source details."
              onClose={closeSystemDialog}
            >
              <dl class="registry-details-grid">
                <div><dt>Registry ID</dt><dd><code>{source().registryId}</code></dd></div>
                <div><dt>Kind</dt><dd>{source().kind}</dd></div>
                <div><dt>Endpoint</dt><dd><code>{source().baseUrl}</code></dd></div>
                <div><dt>Catalog API</dt><dd><code>{source().apiBaseUrl}</code></dd></div>
                <div><dt>Protocol</dt><dd>{source().protocolVersion}</dd></div>
                <div><dt>Identity digest</dt><dd><code>{source().identityDigest}</code></dd></div>
                <div><dt>Anonymous catalog</dt><dd>{source().anonymousAccess ? "Allowed" : "Authentication required"}</dd></div>
                <div><dt>Priority</dt><dd>{source().priority}</dd></div>
                <div><dt>Revision</dt><dd><code>{source().revision}</code></dd></div>
                <div><dt>Status</dt><dd>{source().enabled ? "Enabled" : "Disabled"}</dd></div>
                <div><dt>Acquisition</dt><dd>{source().acquisitionUnavailableReason}</dd></div>
              </dl>
              <Show when={source().trustedKeys.length > 0}>
                <div class="registry-details-keys">
                  <strong>Presented key fingerprints</strong>
                  <For each={source().trustedKeys}>
                    {(key) => (
                      <code>{key.keyId} · {key.algorithm} · {key.fingerprint}</code>
                    )}
                  </For>
                </div>
              </Show>
              <div class="registry-subdialog__actions">
                <button class="system-action" type="button" onClick={closeSystemDialog}>Close</button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>

        <Show when={systemDialog() === "edit" && systemSource()}>
          {(source) => (
            <RegistrySubdialog
              title="Edit registry source"
              description={`Update ${source().displayName} at its current Core revision.`}
              onClose={closeSystemDialog}
            >
              <div class="registry-source-edit" aria-label={`Edit ${source().displayName}`}>
                <label>
                  <span>Display name</span>
                  <input
                    aria-label="Registry display name"
                    value={editDisplayName()}
                    disabled={busy()}
                    onInput={(event) => setEditDisplayName(event.currentTarget.value)}
                  />
                </label>
                <label>
                  <span>Priority</span>
                  <input
                    aria-label="Registry priority"
                    type="number"
                    min="0"
                    max="1000"
                    step="1"
                    value={editPriority()}
                    disabled={busy()}
                    onInput={(event) => setEditPriority(event.currentTarget.value)}
                  />
                </label>
                <label class="registry-checkbox registry-source-edit__wide">
                  <input
                    aria-label="Registry enabled"
                    type="checkbox"
                    checked={editEnabled()}
                    disabled={busy()}
                    onChange={(event) => setEditEnabled(event.currentTarget.checked)}
                  />
                  Enabled for catalog browsing
                </label>
              </div>
              <Show when={error()}>
                {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
              </Show>
              <div class="registry-subdialog__actions">
                <button class="system-action system-action--quiet" type="button" disabled={busy()} onClick={closeSystemDialog}>Cancel</button>
                <button class="system-action" type="button" disabled={busy()} onClick={() => void saveSourceEdit(source())}>Save changes</button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>

        <Show when={systemDialog() === "delete" && systemSource()}>
          {(source) => (
            <RegistrySubdialog
              title="Delete registry source?"
              description="This removes the source from active catalog selection. It does not erase previously installed plugins."
              danger
              onClose={closeSystemDialog}
            >
              <div class="registry-delete-summary">
                <RegistryIcon />
                <div><strong>{source().displayName}</strong><code>{source().baseUrl}</code></div>
              </div>
              <Show when={error()}>
                {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
              </Show>
              <div class="registry-subdialog__actions">
                <button class="system-action system-action--quiet" type="button" disabled={busy()} onClick={closeSystemDialog}>Cancel</button>
                <button class="system-action system-action--danger" type="button" disabled={busy()} onClick={() => void removeSource(source())}>Delete registry</button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>

        <Show when={systemDialog() === "catalog" && systemSource()}>
          {(source) => (
            <RegistrySubdialog
              title={`${source().displayName} catalog`}
              description="Descriptive registry metadata only; browsing does not acquire or install plugins."
              wide
              onClose={closeSystemDialog}
            >
              <div class="registry-catalog-search">
                <label>
                  <span>Search catalog</span>
                  <input value={query()} onInput={(event) => setQuery(event.currentTarget.value)} />
                </label>
                <button class="system-action" type="button" disabled={busy()} onClick={() => void browseSource(source())}>Search</button>
              </div>
              <Show when={error()}>
                {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
              </Show>
              <Show when={busy() && catalog() === undefined}>
                <UiLoadingIndicator
                  class="registry-catalog__loading"
                  label="Loading catalog from Core…"
                  variant="linear"
                />
              </Show>
              <Show when={catalog()}>
                {(page) => (
                  <section class="registry-catalog" aria-label="Registry catalog results">
                    <div class="registry-catalog__summary">
                      <strong>{page().total} plugins</strong>
                      <span>Page {page().page} of {page().totalPages}</span>
                    </div>
                    <div class="registry-catalog__grid">
                      <For each={page().items}>
                        {(plugin) => (
                          <article>
                            <header><h4>{plugin.displayName}</h4><span>{plugin.releaseChannel}</span></header>
                            <code>{plugin.pluginId}</code>
                            <p>{plugin.summary}</p>
                            <p>Acquisition unavailable in this release.</p>
                            <p class="registry-categories">{plugin.categories.join(" · ")}</p>
                            <details class="registry-source-details">
                              <summary>Registry metadata</summary>
                              <dl>
                                <div><dt>Version</dt><dd>{plugin.currentVersion}</dd></div>
                                <div><dt>Publisher claim</dt><dd>{plugin.publisherName} · {plugin.publisherVerification}</dd></div>
                                <div><dt>Trust-mode claim</dt><dd>{plugin.trustMode}</dd></div>
                                <div><dt>Verification claim</dt><dd>{plugin.verification}</dd></div>
                              </dl>
                            </details>
                          </article>
                        )}
                      </For>
                    </div>
                  </section>
                )}
              </Show>
              <div class="registry-subdialog__actions">
                <button class="system-action" type="button" onClick={closeSystemDialog}>Close</button>
              </div>
            </RegistrySubdialog>
          )}
        </Show>
      </section>
    );
  }

  return (
    <section
      class={`registry-manager registry-manager--${props.context}`}
      aria-labelledby={`registry-manager-title-${props.context}`}
      aria-busy={busy()}
    >
      <div class="registry-manager__heading">
        <div>
          <p class="system-eyebrow">
            {props.context === "onboarding" ? "Step 1" : "Discovery sources"}
          </p>
          <h3 id={`registry-manager-title-${props.context}`}>
            {props.context === "onboarding"
              ? "Choose a plugin registry"
              : "Plugin registries"}
          </h3>
          <p>
            Core checks registry identity and trust metadata before saving a
            source. No registry is contacted until you select Check registry.
          </p>
        </div>
        <button
          class="system-action system-action--quiet"
          type="button"
          disabled={props.operations === undefined || busy()}
          onClick={() => void refreshSources()}
        >
          Refresh sources
        </button>
      </div>

      <Show when={props.operations === undefined}>
        <UiAlert severity="error" role="alert">
          Trusted command authority is required to manage registry sources.
        </UiAlert>
      </Show>

      <Show when={loadingSources()}>
        <UiLoadingIndicator
          class="registry-catalog__loading"
          label="Loading registry sources from Core…"
          variant="linear"
        />
      </Show>

      <fieldset class="registry-choice" disabled={busy() || props.operations === undefined}>
        <legend>Registry source</legend>
        <label>
          <input
            type="radio"
            name={`registry-kind-${props.context}`}
            value="recommended"
            checked={selection() === "recommended"}
            onChange={() => chooseSelection("recommended")}
          />
          <span>
            <strong>{listing()?.recommended.displayName ?? "Official Branespace Registry"}</strong>
            <Show
              when={recommendedUrl()}
              fallback={<small>Waiting for Core's local recommendation…</small>}
            >
              {(url) => <code>{url()}</code>}
            </Show>
          </span>
        </label>
        <label>
          <input
            type="radio"
            name={`registry-kind-${props.context}`}
            value="custom"
            checked={selection() === "custom"}
            onChange={() => chooseSelection("custom")}
          />
          <span>
            <strong>Custom registry</strong>
            <small>Corporate LAN, private network, or another compatible source</small>
          </span>
        </label>
      </fieldset>

      <Show when={selection() === "custom"}>
        <div class="registry-custom-fields">
          <label>
            <span>Custom registry base URL</span>
            <input
              type="url"
              placeholder="https://registry.company.example"
              value={customUrl()}
              disabled={busy()}
              onInput={(event) => editCustomUrl(event.currentTarget.value)}
            />
          </label>
          <label class="registry-checkbox">
            <input
              type="checkbox"
              checked={allowInsecureHttp()}
              disabled={busy()}
              onChange={(event) => editInsecure(event.currentTarget.checked)}
            />
            Allow insecure HTTP for this private or local registry
          </label>
        </div>
      </Show>

      <div class="registry-manager__actions">
        <button
          class="system-action"
          type="button"
          disabled={props.operations === undefined || busy() || !candidateUrl()}
          onClick={() => void checkRegistry()}
        >
          Check registry
        </button>
        <Show when={props.context === "onboarding" && !localOnly()}>
          <button
            class="system-action system-action--quiet"
            type="button"
            disabled={checking() || (busy() && listing() !== undefined)}
            onClick={continueWithLocalSources}
          >
            Continue with local plugin sources only
          </button>
        </Show>
      </div>

      <Show when={checking()}>
        <UiLoadingIndicator
          class="registry-catalog__loading"
          label="Checking registry identity with Core…"
          variant="linear"
        />
      </Show>

      <Show when={checked()}>
        {(candidate) => (
          <div class="registry-proof" aria-label="Checked registry identity">
            <h4>{candidate().probe.registryName}</h4>
            <dl>
              <div><dt>Registry ID</dt><dd><code>{candidate().probe.registryId}</code></dd></div>
              <div><dt>Identity digest</dt><dd><code>{candidate().probe.identityDigest}</code></dd></div>
              <div><dt>Core-validated endpoint</dt><dd><code>{candidate().probe.baseUrl}</code></dd></div>
              <div><dt>Core-validated catalog API</dt><dd><code>{candidate().probe.apiBaseUrl}</code></dd></div>
              <div><dt>Protocol</dt><dd>{candidate().probe.protocolVersion}</dd></div>
              <div><dt>Anonymous catalog</dt><dd>{candidate().probe.anonymousAccess ? "yes" : "no"}</dd></div>
            </dl>
            <h5>Presented key fingerprints</h5>
            <Show
              when={candidate().probe.trustedKeys.length > 0}
              fallback={<p>No registry keys were presented.</p>}
            >
              <ul class="registry-keys">
                <For each={candidate().probe.trustedKeys}>
                  {(key) => (
                    <li>
                      <span>{key.keyId} · {key.algorithm} · {key.status}</span>
                      <code>{key.fingerprint}</code>
                    </li>
                  )}
                </For>
              </ul>
            </Show>
            <UiAlert severity="warning">
              {candidate().probe.acquisitionUnavailableReason}
            </UiAlert>
            <Show
              when={candidate().kind === "official"}
              fallback={
                <UiAlert severity="warning">
                  Confirming pins this custom registry's exact presented identity
                  for metadata browsing only. This is trust on first use; it is
                  not publisher, release, or package authentication.
                </UiAlert>
              }
            >
              <UiAlert severity="warning">
                Core has no out-of-band release pin for this official registry.
                Confirmation trusts the exact presented identity for metadata
                browsing only; it is not publisher, release, or package
                authentication.
              </UiAlert>
            </Show>
            <button
              class="system-action"
              type="button"
              disabled={
                busy() ||
                !candidate().probe.anonymousAccess ||
                checkedSource()?.enabled === true
              }
              onClick={() => void confirmRegistry()}
            >
              {checkedSource() === undefined
                ? "Confirm and add registry"
                : checkedSource()?.enabled
                  ? "Registry already added and enabled"
                  : "Enable existing registry"}
            </button>
          </div>
        )}
      </Show>

      <Show when={error()}>
        {(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}
      </Show>
      <Show when={status()}>
        {(text) => <UiAlert severity="success" role="status">{text()}</UiAlert>}
      </Show>
      <Show when={listing()?.acquisitionAvailable === false}>
        <UiAlert severity="info">
          {listing()?.acquisitionUnavailableReason ??
            "Registry catalogs are available for browsing; acquisition remains disabled."}
        </UiAlert>
      </Show>

      <div class="registry-source-list">
        <For each={sources()}>
          {(source) => (
            <article class="registry-source-card">
              <header>
                <div class="registry-source-card__identity">
                  <RegistryIcon />
                  <div><h4>{source.displayName}</h4><code>{source.registryId}</code></div>
                </div>
                <div class="registry-source-card__tools">
                  <span class={`registry-state ${source.enabled ? "is-enabled" : ""}`}>
                    {source.enabled ? "Enabled" : "Disabled"}
                  </span>
                  <UiPopoverMenu
                    class="registry-card-menu"
                    panelClass="registry-card-menu__panel"
                    label={`Actions and details for ${source.displayName}`}
                    tooltip="Registry actions and details"
                  >
                    {(dismiss) => (
                      <>
                        <p class="entity-card-menu__heading">Registry details</p>
                        <dl>
                          <div><dt>Source</dt><dd><code>{source.baseUrl}</code></dd></div>
                          <div><dt>Identity</dt><dd><code>{source.identityDigest}</code></dd></div>
                          <div><dt>Priority</dt><dd>{source.priority}</dd></div>
                          <div><dt>Revision</dt><dd><code>{source.revision}</code></dd></div>
                          <div><dt>Acquisition</dt><dd>{source.acquisitionUnavailableReason}</dd></div>
                        </dl>
                        <div class="entity-card-menu__divider" />
                        <p class="entity-card-menu__heading">Actions</p>
                        <button
                          role="menuitem"
                          type="button"
                          disabled={busy() || editSourceId() === source.sourceId}
                          onClick={() => {
                            dismiss();
                            beginSourceEdit(source);
                          }}
                        >
                          Edit source
                        </button>
                        <button
                          role="menuitem"
                          type="button"
                          disabled={busy()}
                          onClick={() => {
                            dismiss();
                            void toggleSource(source);
                          }}
                        >
                          {source.enabled ? "Disable" : "Enable"}
                        </button>
                        <button
                          role="menuitem"
                          type="button"
                          disabled={busy() || !source.enabled}
                          onClick={() => {
                            dismiss();
                            void browseSource(source);
                          }}
                        >
                          Browse catalog
                        </button>
                        <button
                          role="menuitem"
                          type="button"
                          disabled={busy()}
                          onClick={() => {
                            dismiss();
                            void removeSource(source);
                          }}
                        >
                          {deleteConfirmation() === source.sourceId
                            ? "Confirm removal"
                            : "Remove"}
                        </button>
                      </>
                    )}
                  </UiPopoverMenu>
                </div>
              </header>
              <div class="registry-source-card__primary">
                <code>{source.baseUrl}</code>
                <span>Priority {source.priority}</span>
              </div>
              <Show when={editSourceId() === source.sourceId}>
                <div class="registry-source-edit" aria-label={`Edit ${source.displayName}`}>
                  <label>
                    <span>Display name</span>
                    <input
                      aria-label="Registry display name"
                      value={editDisplayName()}
                      disabled={busy()}
                      onInput={(event) => setEditDisplayName(event.currentTarget.value)}
                    />
                  </label>
                  <label class="registry-checkbox">
                    <input
                      aria-label="Registry enabled"
                      type="checkbox"
                      checked={editEnabled()}
                      disabled={busy()}
                      onChange={(event) => setEditEnabled(event.currentTarget.checked)}
                    />
                    Enabled for catalog browsing
                  </label>
                  <label>
                    <span>Priority</span>
                    <input
                      aria-label="Registry priority"
                      type="number"
                      min="0"
                      max="1000"
                      step="1"
                      value={editPriority()}
                      disabled={busy()}
                      onInput={(event) => setEditPriority(event.currentTarget.value)}
                    />
                  </label>
                  <div class="registry-source-edit__actions">
                    <button class="system-action" type="button" disabled={busy()} onClick={() => void saveSourceEdit(source)}>
                      Save source revision
                    </button>
                    <button class="system-action system-action--quiet" type="button" disabled={busy()} onClick={cancelSourceEdit}>
                      Cancel edit
                    </button>
                  </div>
                </div>
              </Show>
            </article>
          )}
        </For>
      </div>

      <Show when={catalogSourceId() !== undefined}>
        <div class="registry-catalog-search">
          <label><span>Catalog search</span><input value={query()} onInput={(event) => setQuery(event.currentTarget.value)} /></label>
          <button
            class="system-action system-action--quiet"
            type="button"
            disabled={busy()}
            onClick={() => {
              const source = sources().find((item) => item.sourceId === catalogSourceId());
              if (source !== undefined) void browseSource(source);
            }}
          >
            Search
          </button>
        </div>
      </Show>
      <Show when={catalog()}>
        {(page) => (
          <section class="registry-catalog" aria-label="Registry catalog results">
            <div class="registry-catalog__summary">
              <strong>{page().total} plugins</strong>
              <span>Page {page().page} of {page().totalPages}</span>
            </div>
            <div class="registry-catalog__grid">
              <For each={page().items}>
                {(plugin) => (
                  <article>
                    <header><h4>{plugin.displayName}</h4><span>{plugin.releaseChannel}</span></header>
                    <code>{plugin.pluginId}</code>
                    <p>{plugin.summary}</p>
                    <p>Acquisition unavailable in this release.</p>
                    <p class="registry-categories">{plugin.categories.join(" · ")}</p>
                    <details class="registry-source-details">
                      <summary>Registry metadata</summary>
                      <dl>
                        <div><dt>Version</dt><dd>{plugin.currentVersion}</dd></div>
                        <div><dt>Registry publisher claim</dt><dd>{plugin.publisherName} · {plugin.publisherVerification}</dd></div>
                        <div><dt>Registry trust-mode claim</dt><dd>{plugin.trustMode}</dd></div>
                        <div><dt>Registry verification claim</dt><dd>{plugin.verification}</dd></div>
                      </dl>
                    </details>
                  </article>
                )}
              </For>
            </div>
            <UiAlert severity="warning">
              Catalog results are descriptive metadata only. This Shell does
              not offer acquisition or installation from a registry yet.
            </UiAlert>
          </section>
        )}
      </Show>
    </section>
  );
}

function exactConfiguredSource(
  sources: readonly PluginRegistrySource[],
  candidate: CheckedRegistry,
): PluginRegistrySource | undefined {
  return sources.find(
    (source) =>
      source.registryId === candidate.probe.registryId &&
      source.identityDigest === candidate.probe.identityDigest,
  );
}

function registryMessage(caught: unknown): string {
  if (caught instanceof Error) return caught.message;
  return "The plugin registry operation could not continue.";
}

function nextPriority(sources: readonly PluginRegistrySource[]): number {
  if (sources.length === 0) return 0;
  const used = new Set(sources.map((source) => source.priority));
  const afterLast = Math.max(...used) + 10;
  if (afterLast <= 1_000) return afterLast;
  for (let candidate = 0; candidate <= 1_000; candidate += 1) {
    if (!used.has(candidate)) return candidate;
  }
  throw new Error("No registry priority slot is available.");
}

function RegistryIcon() {
  return (
    <span class="registry-source-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24">
        <ellipse cx="12" cy="6" rx="7" ry="3" />
        <path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6" />
      </svg>
    </span>
  );
}

interface RegistrySubdialogProps {
  readonly title: string;
  readonly description: string;
  readonly danger?: boolean;
  readonly wide?: boolean;
  readonly onClose: () => void;
  readonly children: JSX.Element;
}

function RegistrySubdialog(props: RegistrySubdialogProps) {
  const titleId = `registry-subdialog-title-${createUniqueId()}`;
  const descriptionId = `registry-subdialog-description-${createUniqueId()}`;
  const restoreTarget =
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : undefined;
  let dialog: HTMLDialogElement | undefined;
  let closeButton: HTMLButtonElement | undefined;
  let closed = false;

  const restoreFocus = () => {
    queueMicrotask(() => {
      if (restoreTarget?.isConnected) restoreTarget.focus();
    });
  };

  const finishClose = () => {
    if (closed) return;
    closed = true;
    props.onClose();
    restoreFocus();
  };

  const requestClose = () => {
    if (dialog?.open && typeof dialog.close === "function") {
      dialog.close();
      return;
    }
    finishClose();
  };

  onMount(() => {
    if (dialog !== undefined && !dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    }
    queueMicrotask(() => closeButton?.focus());
  });
  onCleanup(restoreFocus);

  return (
    <dialog
      class="registry-subdialog-layer"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      ref={(element) => {
        dialog = element;
      }}
      onCancel={(event) => {
        event.preventDefault();
        event.stopPropagation();
        requestClose();
      }}
      onClose={finishClose}
      onClick={(event) => {
        if (event.target === event.currentTarget) requestClose();
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          requestClose();
          return;
        }
        if (event.key === "Tab") trapDialogFocus(event, event.currentTarget);
      }}
    >
      <section
        class="registry-subdialog"
        classList={{
          "registry-subdialog--danger": props.danger === true,
          "registry-subdialog--wide": props.wide === true,
        }}
        tabIndex={-1}
      >
        <header class="registry-subdialog__header">
          <div>
            <h4 id={titleId}>{props.title}</h4>
            <p id={descriptionId}>{props.description}</p>
          </div>
          <button
            class="registry-subdialog__close"
            type="button"
            aria-label={`Close ${props.title}`}
            ref={(element) => {
              closeButton = element;
            }}
            onClick={requestClose}
          >
            ×
          </button>
        </header>
        <div class="registry-subdialog__content">{props.children}</div>
      </section>
    </dialog>
  );
}

function trapDialogFocus(
  event: KeyboardEvent,
  dialog: HTMLElement,
): void {
  const focusable = Array.from(
    dialog.querySelectorAll<HTMLElement>(
      'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [href], [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => !element.hidden && element.getAttribute("aria-hidden") !== "true");
  const first = focusable[0];
  const last = focusable.at(-1);
  if (first === undefined || last === undefined) return;
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
    return;
  }
  if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

function InfoIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <circle cx="10" cy="10" r="7" />
      <path d="M10 9v4M10 6.5h.01" />
    </svg>
  );
}

function RefreshIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M15.1 7.3A5.8 5.8 0 1 0 15.5 12M15.1 3.8v3.7h-3.7" />
    </svg>
  );
}
