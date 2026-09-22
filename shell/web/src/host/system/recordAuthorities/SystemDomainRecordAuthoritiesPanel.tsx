import { DialogWindow, TextField } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup, untrack } from "solid-js";
import {
  DomainRecordAuthorityMutationError,
  type DomainRecordAuthority,
  type DomainRecordAuthorityMode,
  type DomainRecordAuthorityOperations,
} from "../../../contracts/records/domainRecordAuthorities";
import { UiAlert } from "../../ui/UiPrimitives";
import { AuthorityDetails } from "./AuthorityDetails";
import { AuthorityIconAction, AuthorityReadiness } from "./AuthorityControls";
import { authorityModeKey, canAuthorizeExternal, resolvedModuleName, selectedModeLabel } from "./authorityPresentation";

const QUERY_DEADLINE_MS = 8_000;
const MUTATION_DEADLINE_MS = 12_000;

interface SystemDomainRecordAuthoritiesPanelProps {
  readonly authorityAvailable: boolean;
  readonly operations: DomainRecordAuthorityOperations | undefined;
  readonly refreshRevision: number;
  readonly moduleName?: (pluginId: string) => string | undefined;
  readonly onOpenConnections: () => void;
  readonly onOpenModuleSettings: (pluginId: string) => void;
}

export function SystemDomainRecordAuthoritiesPanel(
  props: SystemDomainRecordAuthoritiesPanelProps,
) {
  const [authorities, setAuthorities] = createSignal<
    readonly DomainRecordAuthority[]
  >([]);
  const [loading, setLoading] = createSignal(false);
  const [busyKey, setBusyKey] = createSignal<string>();
  const [error, setError] = createSignal<string>();
  const [status, setStatus] = createSignal<string>();
  const [feedbackPluginId, setFeedbackPluginId] = createSignal<string>();
  const [selectedPluginId, setSelectedPluginId] = createSignal<string>();
  const [query, setQuery] = createSignal("");
  const [consents, setConsents] = createSignal<Readonly<Record<string, boolean>>>(
    {},
  );
  let querySequence = 0;
  let queryController: AbortController | undefined;
  let mutationController: AbortController | undefined;
  const canManage = () => props.authorityAvailable && props.operations !== undefined;
  const locked = () => !canManage() || loading() || busyKey() !== undefined;
  const moduleLabel = (pluginId: string) => resolvedModuleName(props.moduleName?.(pluginId), pluginId) ?? pluginId;
  const visible = createMemo(() => {
    const filter = query().trim().toLowerCase();
    return authorities().filter(authority => `${moduleLabel(authority.pluginId)} ${authority.pluginId} ${authority.recordTypeIds.join(" ")}`.toLowerCase().includes(filter));
  });

  const selectedAuthority = createMemo(() => {
    const pluginId = selectedPluginId();
    return pluginId === undefined
      ? undefined
      : authorities().find((authority) => authority.pluginId === pluginId);
  });
  const selectedAuthorityOwnsFeedback = createMemo(
    () =>
      feedbackPluginId() !== undefined &&
      selectedAuthority()?.pluginId === feedbackPluginId(),
  );

  createEffect(() => {
    props.refreshRevision;
    const operations = props.operations;
    if (!props.authorityAvailable || operations === undefined) {
      querySequence += 1;
      queryController?.abort();
      queryController = undefined;
      mutationController?.abort();
      mutationController = undefined;
      setAuthorities([]);
      setLoading(false);
      setBusyKey(undefined);
      setConsents({});
      setFeedbackPluginId(undefined);
      setSelectedPluginId(undefined);
      setError(undefined);
      setStatus(undefined);
      return;
    }
    untrack(() => void refresh(operations));
  });

  createEffect(() => {
    const pluginId = selectedPluginId();
    if (
      pluginId !== undefined &&
      !authorities().some((authority) => authority.pluginId === pluginId)
    ) {
      setSelectedPluginId(undefined);
    }
  });

  onCleanup(() => {
    querySequence += 1;
    queryController?.abort();
    mutationController?.abort();
    mutationController = undefined;
  });

  async function refresh(
    operations = props.operations,
    preserveFeedback = false,
  ): Promise<void> {
    if (operations === undefined || !props.authorityAvailable) return;
    const sequence = querySequence + 1;
    querySequence = sequence;
    queryController?.abort();
    const controller = new AbortController();
    queryController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    setLoading(true);
    if (!preserveFeedback) {
      setFeedbackPluginId(undefined);
      setError(undefined);
      setStatus(undefined);
    }
    try {
      const projection = await operations.listDomainRecordAuthorities({
        signal: controller.signal,
      });
      if (sequence !== querySequence) return;
      setAuthorities(projection.authorities);
      setConsents({});
    } catch {
      if (sequence !== querySequence) return;
      setAuthorities([]);
      if (!preserveFeedback) {
        setError(
          "Branespace could not load module data locations. Check that it is running, then refresh before changing a location.",
        );
      }
    } finally {
      window.clearTimeout(timeout);
      if (queryController === controller) queryController = undefined;
      if (sequence === querySequence) setLoading(false);
    }
  }

  async function selectExternal(
    authority: DomainRecordAuthority,
    mode: DomainRecordAuthorityMode,
  ): Promise<void> {
    const operations = props.operations;
    const key = authorityModeKey(authority.pluginId, mode.modeId);
    if (
      operations === undefined ||
      locked() ||
      consents()[key] !== true ||
      !canAuthorizeExternal(mode)
    ) {
      return;
    }
    await mutate(
      key,
      authority.pluginId,
      () =>
        operations.selectExternalDomainRecordAuthority({
          pluginId: authority.pluginId,
          expectedSettingsRevision: authority.settingsRevision,
          modeId: mode.modeId,
          authorizeExactScope: true,
          signal: mutationController?.signal,
        }),
      "Remote records are now authoritative for this module.",
    );
  }

  async function selectLocal(authority: DomainRecordAuthority): Promise<void> {
    const operations = props.operations;
    if (operations === undefined || locked()) return;
    await mutate(
      authorityModeKey(authority.pluginId, "core_local"),
      authority.pluginId,
      () =>
        operations.selectLocalDomainRecordAuthority({
          pluginId: authority.pluginId,
          expectedSettingsRevision: authority.settingsRevision,
          signal: mutationController?.signal,
        }),
      "Local records are now authoritative for this module.",
    );
  }

  async function mutate(
    key: string,
    pluginId: string,
    command: () => Promise<DomainRecordAuthority>,
    completedMessage: string,
  ): Promise<void> {
    const operations = props.operations;
    if (operations === undefined) return;
    mutationController?.abort();
    const controller = new AbortController();
    mutationController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      MUTATION_DEADLINE_MS,
    );
    setBusyKey(key);
    setFeedbackPluginId(undefined);
    setError(undefined);
    setStatus(undefined);
    try {
      const updated = await command();
      if (mutationController !== controller) return;
      setAuthorities((current) =>
        current.map((authority) =>
          authority.pluginId === updated.pluginId ? updated : authority,
        ),
      );
      setConsents({});
      setFeedbackPluginId(pluginId);
      setStatus(completedMessage);
    } catch (caught) {
      if (mutationController !== controller) return;
      const mutationError =
        caught instanceof DomainRecordAuthorityMutationError
          ? caught
          : new DomainRecordAuthorityMutationError(
              "outcome_unknown",
              "The data-authority selection outcome is unknown. Refresh before deciding whether to try again.",
            );
      setFeedbackPluginId(pluginId);
      setError(mutationError.message);
      if (
        mutationError.outcome === "conflict" ||
        mutationError.outcome === "outcome_unknown"
      ) {
        await refresh(operations, true);
      }
    } finally {
      window.clearTimeout(timeout);
      if (mutationController === controller) {
        mutationController = undefined;
        setBusyKey(undefined);
      }
    }
  }

  function openAuthorityDialog(pluginId: string): void {
    setSelectedPluginId(pluginId);
  }

  function closeAuthorityDialog(): void {
    setConsents({});
    setSelectedPluginId(undefined);
  }

  return <section class="domain-authority-manager system-agenda" aria-label="Module data locations">
    <div class="system-agenda__toolbar">
      <TextField class="br-field domain-authority-manager__search" value={query()} onChange={setQuery}>
        <TextField.Input class="br-input" type="search" aria-label="Search module data locations" placeholder="Find a module…" />
      </TextField>
      <div class="system-agenda__toolbar-actions">
        <AuthorityIconAction label="About data authority" icon="info"
          tooltip="Data authority decides which copy of a module's records is the official one. Local keeps it on this device; remote uses a connected service. Switching locations does not copy, delete or synchronize records. Manage a module's location to review its options and any required consent." />
        <AuthorityIconAction label="Refresh data authority" icon="reset" tooltip="Reload module data locations and readiness"
          busy={loading()} disabled={!canManage() || loading() || busyKey() !== undefined} onClick={() => void refresh()} />
      </div>
    </div>
    <Show when={!canManage()}>
      <UiAlert severity="warning" title="Browser access unavailable">Reconnect this browser to Branespace before managing data locations.</UiAlert>
    </Show>
    <Show when={selectedAuthorityOwnsFeedback() ? undefined : error()}>{message =>
      <UiAlert severity="error" title="Data location needs attention">{message()}</UiAlert>
    }</Show>
    <Show when={selectedAuthorityOwnsFeedback() ? undefined : status()}>{message =>
      <UiAlert severity="success" role="status">{message()}</UiAlert>
    }</Show>
    <Show when={visible().length > 0} fallback={<Show when={!loading() && !error() && canManage()}>
      <p class="system-empty">{query().trim() ? "No modules match your search." : "No activated module exposes data-location settings."}</p>
    </Show>}>
      <div class="system-inventory__scroll" tabIndex={0}>
        <table class="system-inventory__table domain-authority-inventory__table" aria-label="Module data locations" aria-busy={loading()}>
          <thead><tr>
            <th scope="col">Module</th><th scope="col">Record types</th><th scope="col">Current location</th>
            <th scope="col">Status</th><th scope="col" class="domain-authority-inventory__actions-heading">Actions</th>
          </tr></thead>
          <tbody><For each={visible()}>{authority => <tr data-authority-plugin-id={authority.pluginId}>
            <td><span class="domain-authority-inventory__module">{moduleLabel(authority.pluginId)}</span></td>
            <td>{authority.recordTypeIds.length}</td>
            <td>{selectedModeLabel(authority)}</td>
            <td><AuthorityReadiness mode={authority.modes.find(mode => mode.modeId === authority.selectedModeId)} /></td>
            <td><div class="domain-authority-inventory__row-actions">
              <AuthorityIconAction label="Manage location" icon="edit" primary disabled={busyKey() !== undefined || !canManage()}
                tooltip={`Manage ${moduleLabel(authority.pluginId)} data location`} onClick={() => openAuthorityDialog(authority.pluginId)} />
            </div></td>
          </tr>}</For></tbody>
        </table>
      </div>
    </Show>
    <Show when={canManage() && !error() && (!loading() || authorities().length > 0)}>
      <p class="domain-authority-manager__count">Module data locations: <strong>{visible().length}</strong>
        <Show when={visible().length !== authorities().length}> of {authorities().length}</Show>
      </p>
    </Show>
    <Show when={selectedAuthority()}>{authority =>
      <DialogWindow class="system-agenda-dialog-layer" title={`${moduleLabel(authority().pluginId)} data location`}
        size="medium" closeLabel="Close data location details" closeDisabled={busyKey() !== undefined}
        onClose={closeAuthorityDialog} bodyClass="domain-authority-dialog__body"
        footer={selectedAuthorityOwnsFeedback() && (error() || status()) ? <>
          <Show when={selectedAuthorityOwnsFeedback() && error()}>{message =>
            <UiAlert severity="error" title="Data location needs attention">{message()}</UiAlert>
          }</Show>
          <Show when={selectedAuthorityOwnsFeedback() && status()}>{message =>
            <UiAlert severity="success" role="status">{message()}</UiAlert>
          }</Show>
        </> : undefined}>
        <AuthorityDetails authority={authority()} moduleName={moduleLabel(authority().pluginId)}
          disabled={locked()} busy={busyKey() !== undefined} consents={consents()}
          onChecked={(mode, checked) => setConsents(current => ({ ...current, [authorityModeKey(authority().pluginId, mode.modeId)]: checked }))}
          onSelectExternal={mode => selectExternal(authority(), mode)} onSelectLocal={() => selectLocal(authority())}
          onOpenConnections={() => { closeAuthorityDialog(); props.onOpenConnections(); }}
          onOpenModuleSettings={() => { const id = authority().pluginId; closeAuthorityDialog(); props.onOpenModuleSettings(id); }} />
      </DialogWindow>
    }</Show>
  </section>;
}
