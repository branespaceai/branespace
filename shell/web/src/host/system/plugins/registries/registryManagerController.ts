import {
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  onMount,
} from "solid-js";
import type { PluginInventory, PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import { ApiClientError } from "../../../../bridge/transport/apiClient";
import type {
  PluginRegistryCatalogPage,
  PluginRegistryCatalogItem,
  PluginRegistryKind,
  PluginRegistryList,
  PluginRegistryOperations,
  PluginRegistryProbe,
  PluginRegistrySource,
  PluginStarterReplacement,
} from "../../../../contracts/plugins/pluginRegistry";

export interface RegistryManagerProps {
  operations: PluginRegistryOperations | undefined;
  context: "onboarding" | "system";
  onEnabledStateChange?(hasEnabledSource: boolean): void;
  onLocalOnlyChange?(useLocalSourcesOnly: boolean): void;
  onContinueActionChange?(action: RegistryContinueAction | undefined): void;
  inventory?: PluginInventory;
  onInstalled?(pluginId: string): void;
  onSourceChanged?(previous: PluginRegistrySource, next: PluginRegistrySource): void;
  onReady?(plugin: PluginLifecycleProjection): void;
}

export interface RegistryContinueAction {
  readonly busy: boolean;
  readonly label: string;
  advance(): Promise<boolean>;
}

interface CheckedRegistry {
  readonly kind: PluginRegistryKind;
  readonly requestedBaseUrl: string;
  readonly allowInsecureHttp: boolean;
  readonly probe: PluginRegistryProbe;
}

type RegistrySelection = "recommended" | "custom";

type RegistryDialog =
  | "add"
  | "catalog"
  | "delete"
  | "details"
  | "edit";

export function createRegistryManagerController(props: RegistryManagerProps) {
  const [listing, setListing] = createSignal<PluginRegistryList>();
  const [selection, setSelection] = createSignal<RegistrySelection>("recommended");
  const [customUrl, setCustomUrl] = createSignal("");
  const [allowInsecureHttp, setAllowInsecureHttp] = createSignal(false);
  const [checked, setChecked] = createSignal<CheckedRegistry>();
  const [installed, setInstalled] = createSignal<{ pluginId: string; version: string; runtimeReconciliation: string; generation?: string }>();
  const [catalog, setCatalog] = createSignal<PluginRegistryCatalogPage>();
  const [catalogLoading, setCatalogLoading] = createSignal(false);
  const [catalogError, setCatalogError] = createSignal<string>();
  const [query, setQuery] = createSignal("");
  const [catalogQuery, setCatalogQuery] = createSignal("");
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
  const [dialogKind, setDialogKind] = createSignal<RegistryDialog>();
  const [dialogSourceId, setDialogSourceId] = createSignal<string>();
  const [confirmedRevision, setConfirmedRevision] = createSignal<string>();
  const [packageRoot, setPackageRoot] = createSignal<{ sourceId: string; sourceRevision: string; rootSha256: string }>();
  let controller: AbortController | undefined;
  let catalogController: AbortController | undefined;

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

  const dialogSource = createMemo(() =>
    sources().find((source) => source.sourceId === dialogSourceId()),
  );

  const checkedSource = createMemo(() => {
    const candidate = checked();
    return candidate === undefined
      ? undefined
      : exactConfiguredSource(sources(), candidate);
  });

  const selectedSourceReady = createMemo(() => {
    if (localOnly() || error() !== undefined) return false;
    if (checked() !== undefined) return checkedSource()?.enabled === true;
    return sources().some((source) =>
      source.enabled && source.baseUrl === candidateUrl().replace(/\/+$/, ""),
    );
  });

  createEffect(() => props.onEnabledStateChange?.(
    props.context === "onboarding"
      ? selectedSourceReady()
      : sources().some((source) => source.enabled),
  ));
  createEffect(() => props.onLocalOnlyChange?.(localOnly()));
  createEffect(() => props.onContinueActionChange?.({
    busy: busy(),
    label: checking() ? "Checking registry…"
      : loadingSources() ? "Loading registry…"
      : busy() ? "Saving registry…"
      : !localOnly() && !selectedSourceReady() && checked()?.probe.anonymousAccess
        ? "Confirm registry & continue" : "Next: Inference",
    advance: advanceOnboarding,
  }));

  onMount(() => void refreshSources());

  onCleanup(() => {
    controller?.abort();
    catalogController?.abort();
    props.onContinueActionChange?.(undefined);
  });

  function applyListing(next: PluginRegistryList): void {
    setListing(next);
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
      setListing(undefined);
      setError(registryMessage(caught));
      props.onEnabledStateChange?.(false);
    } finally {
      setLoadingSources(false);
      setBusy(false);
    }
  }

  function chooseSelection(next: RegistrySelection): void {
    setLocalOnly(false);
    setSelection(next);
    setChecked(undefined);
    setError(undefined);
    setStatus(undefined);
  }

  function editCustomUrl(value: string): void {
    setLocalOnly(false);
    setCustomUrl(value);
    setChecked(undefined);
    setError(undefined);
    setStatus(undefined);
  }

  function editInsecure(allowed: boolean): void {
    setLocalOnly(false);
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
  }

  async function advanceOnboarding(): Promise<boolean> {
    if (busy()) return false;
    if (localOnly() || selectedSourceReady()) return true;
    if (checked()?.probe.anonymousAccess) await confirmRegistry();
    else await checkRegistry();
    return selectedSourceReady();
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
        setError(undefined);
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
      if (props.context === "system") closeDialog();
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
      setDialogSourceId(source.sourceId);
      setDialogKind("edit");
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
      if (props.context === "system") closeDialog();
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
      if (props.context === "system") closeDialog();
      setStatus(`${source.displayName} was removed.`);
      await refreshSources({ preserveNotice: true });
    } catch (caught) {
      await handleMutationFailure(caught, source.sourceId);
    } finally {
      setBusy(false);
    }
  }

  async function browseSource(source: PluginRegistrySource, page = 1, search = query().trim()) {
    const operations = props.operations;
    if (operations === undefined || busy()) return;
    catalogController?.abort();
    const request = new AbortController();
    catalogController = request;
    setCatalogLoading(true);
    if (search !== catalogQuery() || catalog()?.sourceId !== source.sourceId) setCatalog(undefined);
    setCatalogQuery(search);
    setCatalogError(undefined);
    try {
      const result = await operations.listPluginRegistryCatalog({
        sourceId: source.sourceId,
        page,
        pageSize: 24,
        query: search,
        signal: request.signal,
      });
      if (!request.signal.aborted && catalogController === request) setCatalog(result);
    } catch (caught) {
      if (!request.signal.aborted && catalogController === request) setCatalogError(registryMessage(caught));
    } finally {
      if (catalogController === request) setCatalogLoading(false);
    }
  }

  function openDialog(
    dialog: RegistryDialog,
    source?: PluginRegistrySource,
  ): void {
    setError(undefined);
    setStatus(undefined);
    if (dialog === "add") setChecked(undefined);
    setDialogSourceId(source?.sourceId);
    setDialogKind(dialog);
    if (dialog === "delete" && source !== undefined) {
      setDeleteConfirmation(source.sourceId);
    }
  }

  function closeDialog(): void {
    if (dialogKind() === "add") setChecked(undefined);
    if (dialogKind() === "edit") cancelSourceEdit();
    if (dialogKind() === "catalog") {
      setInstalled(undefined);
      catalogController?.abort();
      catalogController = undefined;
      setCatalogLoading(false);
      setCatalog(undefined);
      setCatalogError(undefined);
    }
    setDialogKind(undefined);
    setDialogSourceId(undefined);
    setDeleteConfirmation(undefined);
    setPackageRoot(undefined);
  }

  function openCatalog(source: PluginRegistrySource, initialQuery = ""): void {
    setPackageRoot(undefined);
    setQuery(initialQuery);
    setCatalog(undefined);
    openDialog("catalog", source);
    void browseSource(source);
  }

  async function checkPackageRoot(source: PluginRegistrySource) {
    const operation = props.operations?.probeRegistryAcquisition;
    if (!operation || busy()) return;
    setBusy(true); setError(undefined); setStatus(undefined); setPackageRoot(undefined);
    try {
      setPackageRoot(await operation({ sourceId: source.sourceId, expectedRevision: source.revision }));
    } catch (caught) { setError(registryMessage(caught)); }
    finally { setBusy(false); }
  }

  async function trustPackageRoot(source: PluginRegistrySource) {
    const operation = props.operations?.trustRegistryAcquisition;
    const root = packageRoot();
    if (!operation || !root || busy() || root.sourceId !== source.sourceId || root.sourceRevision !== source.revision) return;
    setBusy(true); setError(undefined); setStatus(undefined);
    try {
      const confirmed = await operation({ sourceId: source.sourceId, expectedRevision: source.revision, expectedRootSha256: root.rootSha256 });
      setConfirmedRevision(confirmed.sourceRevision);
      setPackageRoot(undefined);
      await refreshSources({ preserveNotice: true });
      const trusted = sources().find(row => row.sourceId === source.sourceId && row.identityDigest === source.identityDigest
        && row.revision === confirmed.sourceRevision && row.enabled && row.acquisitionAvailable);
      if (trusted) props.onSourceChanged?.(source, trusted);
      setStatus("Package signing root confirmed. You can now install releases from this registry.");
    } catch (caught) { await handleMutationFailure(caught, source.sourceId); }
    finally { setBusy(false); }
  }

  const canInstall = () => !installed() && (!props.onReady || !!props.inventory?.runtimeStarted);

  // The registry receipt survives a reconnect. Only fresh Core inventory can supply lifecycle controls.
  createEffect(() => {
    const receipt = installed();
    if (!receipt || !props.onReady || busy() || !props.operations) return;
    const inventory = props.inventory;
    if (!inventory?.runtimeStarted || inventory.lifecycleError) return;
    const { pluginId, version, runtimeReconciliation, generation } = receipt;
    if (runtimeReconciliation === "managed_reconnect") {
      if (!generation || generation === inventory.runtimeGenerationId) return;
    } else if (runtimeReconciliation !== "not_required") return;
    const plugin = inventory.entries.find(entry => entry.pluginId === pluginId);
    if (!plugin?.installed || !plugin.sourceDiscovered || plugin.lifecycleVersion !== version || plugin.sourceVersion !== version) return;
    if (dialogKind() === "catalog") closeDialog();
    props.onReady(plugin);
  });

  async function installCatalogPlugin(source: PluginRegistrySource, plugin: PluginRegistryCatalogItem, replaceStarter?: PluginStarterReplacement) {
    const operation = props.operations?.acquireRegistryPlugin;
    if (!operation || busy() || !source.acquisitionAvailable || !canInstall()) return;
    const generation = props.inventory?.runtimeGenerationId;
    setBusy(true); setError(undefined); setStatus(undefined);
    try {
      const result = await operation({ sourceId: source.sourceId, expectedRevision: source.revision,
        pluginId: plugin.pluginId, version: plugin.currentVersion, ...(replaceStarter && { replaceStarter }) });
      if (props.onReady) setInstalled({ ...result, generation });
      // The install receipt advances the source before Core reconnects. Keep later edits independent.
      const updated = { ...source, revision: result.sourceRevision };
      setListing(current => current && {
        ...current,
        sources: current.sources.map(row => row.sourceId === source.sourceId && row.revision === source.revision
          ? updated : row),
      });
      props.onSourceChanged?.(source, updated);
      props.onInstalled?.(result.pluginId);
      setStatus(result.runtimeReconciliation === "manual_development_restart"
        ? `${plugin.displayName} is installed. Restart Core, then enable and activate it in Plugins.`
        : result.runtimeReconciliation === "not_required"
          ? `${plugin.displayName} is installed. You can enable it in Plugins.`
          : `${plugin.displayName} is installed. Core is reconnecting; enable and activate it in Plugins when ready.`);
      if (result.runtimeReconciliation === "not_required") await refreshSources({ preserveNotice: true });
    } catch (caught) {
      if (caught instanceof ApiClientError && caught.status === 422) {
        setError(replaceStarter
          ? "Core rejected this replacement. Refresh Plugins and review the bundled release and its official registry update."
          : "Core rejected this installation. Check the installed plugin’s source and the selected registry release.");
      } else await handleMutationFailure(caught, source.sourceId);
    } finally { setBusy(false); }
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
      dialogSourceId() === sourceId &&
      !sources().some((source) => source.sourceId === sourceId)
    ) {
      closeDialog();
    }
  }

  return {
    confirmedRevision,
    packageRoot,
    checkPackageRoot,
    trustPackageRoot,
    installCatalogPlugin,
    canInstall,
    dismissInstallation: () => setInstalled(undefined),
    listing,
    selection,
    customUrl,
    allowInsecureHttp,
    checked,
    catalog,
    catalogLoading,
    catalogError,
    query,
    catalogQuery,
    setQuery,
    busy,
    loadingSources,
    checking,
    localOnly,
    error,
    status,
    deleteConfirmation,
    editSourceId,
    editDisplayName,
    setEditDisplayName,
    editPriority,
    setEditPriority,
    editEnabled,
    setEditEnabled,
    dialogKind,
    recommendedUrl,
    candidateUrl,
    sources,
    dialogSource,
    checkedSource,
    refreshSources,
    chooseSelection,
    editCustomUrl,
    editInsecure,
    continueWithLocalSources,
    checkRegistry,
    confirmRegistry,
    toggleSource,
    beginSourceEdit,
    cancelSourceEdit,
    saveSourceEdit,
    removeSource,
    browseSource,
    openDialog,
    closeDialog,
    openCatalog,
  };
}

export type RegistryManagerController = ReturnType<typeof createRegistryManagerController>;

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
