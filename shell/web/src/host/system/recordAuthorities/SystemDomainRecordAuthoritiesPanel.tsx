import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
} from "solid-js";

import {
  DomainRecordAuthorityMutationError,
  type DomainRecordAuthority,
  type DomainRecordAuthorityDisclosureCode,
  type DomainRecordAuthorityMode,
  type DomainRecordAuthorityOperations,
} from "../../../contracts/records/domainRecordAuthorities";
import { SystemAgendaDialog } from "../../ui/SystemAgendaDialog";
import { UiAlert, UiLoadingIndicator, UiTooltip } from "../../ui/UiPrimitives";

const QUERY_DEADLINE_MS = 8_000;
const MUTATION_DEADLINE_MS = 12_000;
const DISCLOSURES: Readonly<
  Record<
    DomainRecordAuthorityDisclosureCode,
    { readonly title: string; readonly detail: string }
  >
> = Object.freeze({
  remote_canonical_ownership: {
    title: "Remote canonical ownership",
    detail:
      "In remote mode, the configured external service is the only canonical store for these records.",
  },
  user_owned_remote_egress: {
    title: "Record data leaves this device",
    detail:
      "Record content is sent to the user-configured remote service when this mode is active.",
  },
  remote_record_mutation: {
    title: "Remote records can change",
    detail:
      "Creates, full replacements, and logical deletes mutate the remote dataset.",
  },
  no_synchronization: {
    title: "No synchronization or fallback",
    detail:
      "Branespace does not mirror, merge, synchronize, or silently fall back to local records.",
  },
  dataset_switch: {
    title: "Switching changes the visible dataset",
    detail:
      "Changing modes copies or deletes nothing. Returning to a mode reveals the records already owned there.",
  },
});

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
  const [consents, setConsents] = createSignal<Readonly<Record<string, boolean>>>(
    {},
  );
  let querySequence = 0;
  let queryController: AbortController | undefined;
  let mutationController: AbortController | undefined;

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
    if (operations === undefined) {
      querySequence += 1;
      queryController?.abort();
      queryController = undefined;
      mutationController?.abort();
      mutationController = undefined;
      setAuthorities([]);
      setLoading(false);
      setBusyKey(undefined);
      setFeedbackPluginId(undefined);
      setConsents({});
      setSelectedPluginId(undefined);
      return;
    }
    void refresh(operations);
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
  });

  async function refresh(
    operations = props.operations,
    preserveFeedback = false,
  ): Promise<void> {
    if (operations === undefined) return;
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
          "Core could not inspect data authority. No authority selection is available until the current projection can be read.",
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
      busyKey() !== undefined ||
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
    if (operations === undefined || busyKey() !== undefined) return;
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
      setAuthorities((current) =>
        current.map((authority) =>
          authority.pluginId === updated.pluginId ? updated : authority,
        ),
      );
      setConsents({});
      setFeedbackPluginId(pluginId);
      setStatus(completedMessage);
    } catch (caught) {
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
      if (mutationController === controller) mutationController = undefined;
      setBusyKey(undefined);
    }
  }

  function openAuthorityDialog(pluginId: string): void {
    setSelectedPluginId(pluginId);
  }

  function closeAuthorityDialog(): void {
    setConsents({});
    setSelectedPluginId(undefined);
  }

  return (
    <section
      class="domain-authority-manager system-agenda"
      aria-labelledby="domain-authority-manager-title"
      aria-busy={loading() || busyKey() !== undefined}
    >
      <div class="system-agenda__toolbar">
        <div class="system-agenda__toolbar-primary">
          <div
            class="system-agenda__summary"
            aria-label={`${authorities().length} module data locations`}
          >
            <span id="domain-authority-manager-title">Module data locations</span>
            <strong>{authorities().length}</strong>
          </div>
        </div>
        <div class="system-agenda__toolbar-actions">
          <UiTooltip label="Reload module data locations from Core">
            {(descriptionId) => (
              <button
                class="system-agenda__icon-action"
                type="button"
                aria-label="Refresh data authority"
                aria-describedby={descriptionId}
                disabled={
                  !props.authorityAvailable ||
                  props.operations === undefined ||
                  loading() ||
                  busyKey() !== undefined
                }
                onClick={() => void refresh()}
              >
                <RefreshIcon />
              </button>
            )}
          </UiTooltip>
        </div>
      </div>
      <p class="system-agenda__help">
        Data authority decides which copy of a module's records is the official
        one. Local keeps it on this device; remote uses a connected service and
        does not synchronize a second copy.
      </p>

      <Show when={!props.authorityAvailable || props.operations === undefined}>
        <UiAlert severity="warning" title="Trusted command authority unavailable">
          Open Branespace from a fresh trusted launch URL before changing data
          authority.
        </UiAlert>
      </Show>
      <Show
        when={selectedAuthorityOwnsFeedback() ? undefined : error()}
      >
        {(message) => (
          <UiAlert severity="error" title="Data authority unavailable">
            {message()}
          </UiAlert>
        )}
      </Show>
      <Show
        when={selectedAuthorityOwnsFeedback() ? undefined : status()}
      >
        {(message) => (
          <UiAlert severity="success" role="status">
            {message()}
          </UiAlert>
        )}
      </Show>
      <Show when={loading()}>
        <UiLoadingIndicator
          class="domain-authority-manager__loading"
          label="Reading current data authority…"
          variant="linear"
        />
      </Show>

      <Show
        when={!loading() && authorities().length > 0}
        fallback={
          <Show
            when={
              !loading() &&
              error() === undefined &&
              props.operations !== undefined
            }
          >
            <p class="domain-authority-manager__empty">
              No activated module offers another place to keep its records.
            </p>
          </Show>
        }
      >
        <div
          class="system-inventory__scroll domain-authority-inventory__scroll"
          aria-label="Module data locations"
          tabIndex={0}
        >
          <table class="system-inventory__table domain-authority-inventory__table">
            <caption class="system-visually-hidden">
              Modules with configurable record locations
            </caption>
            <thead>
              <tr>
                <th scope="col">Module</th>
                <th scope="col">Records</th>
                <th scope="col">Current location</th>
                <th scope="col">Remote option</th>
                <th class="domain-authority-inventory__actions-heading" scope="col">
                  Actions
                </th>
              </tr>
            </thead>
            <tbody>
              <For each={authorities()}>
                {(authority) => (
                  <tr data-authority-plugin-id={authority.pluginId}>
                    <td>
                      <strong class="domain-authority-inventory__module">
                        {resolvedModuleName(
                          props.moduleName?.(authority.pluginId),
                          authority.pluginId,
                        ) ?? authority.pluginId}
                      </strong>
                      <span class="domain-authority-inventory__secondary">
                        <Show
                          when={resolvedModuleName(
                            props.moduleName?.(authority.pluginId),
                            authority.pluginId,
                          )}
                        >
                          {authority.pluginId} ·{" "}
                        </Show>
                        Release {authority.pluginVersion}
                      </span>
                    </td>
                    <td>
                      {authority.recordTypeIds.length} record
                      {authority.recordTypeIds.length === 1 ? " type" : " types"}
                    </td>
                    <td>
                      <span class="domain-authority-card__current">
                        {selectedModeLabel(authority)}
                      </span>
                    </td>
                    <td>
                      <span
                        class="domain-authority-inventory__readiness"
                        data-state={remoteReadiness(authority)}
                      >
                        {remoteReadinessLabel(authority)}
                      </span>
                    </td>
                    <td>
                      <div class="domain-authority-inventory__row-actions">
                        <button
                          class="system-action system-action--quiet"
                          type="button"
                          onClick={() => openAuthorityDialog(authority.pluginId)}
                        >
                          Manage location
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

      <Show when={selectedAuthority()}>
        {(authority) => {
          const moduleName = () =>
            resolvedModuleName(
              props.moduleName?.(authority().pluginId),
              authority().pluginId,
            );
          return (
            <SystemAgendaDialog
              title={
                moduleName() === undefined
                  ? "Manage data location"
                  : `${moduleName()} data location`
              }
              description={`${authority().pluginId} · release ${authority().pluginVersion}`}
              closeLabel="Close data location details"
              closeDisabled={busyKey() !== undefined}
              onClose={closeAuthorityDialog}
            >
              <Show
                when={
                  feedbackPluginId() === authority().pluginId
                    ? error()
                    : undefined
                }
              >
                {(message) => (
                  <UiAlert severity="error" title="Data authority unavailable">
                    {message()}
                  </UiAlert>
                )}
              </Show>
              <Show
                when={
                  feedbackPluginId() === authority().pluginId
                    ? status()
                    : undefined
                }
              >
                {(message) => (
                  <UiAlert severity="success" role="status">
                    {message()}
                  </UiAlert>
                )}
              </Show>
              <AuthorityDetails
                authority={authority()}
                busy={busyKey() !== undefined}
                consents={consents()}
                onChecked={(mode, checked) => {
                  const key = authorityModeKey(
                    authority().pluginId,
                    mode.modeId,
                  );
                  setConsents((current) => ({ ...current, [key]: checked }));
                }}
                onSelectExternal={(mode) =>
                  void selectExternal(authority(), mode)
                }
                onSelectLocal={() => void selectLocal(authority())}
                onOpenConnections={() => {
                  closeAuthorityDialog();
                  props.onOpenConnections();
                }}
                onOpenModuleSettings={() => {
                  const pluginId = authority().pluginId;
                  closeAuthorityDialog();
                  props.onOpenModuleSettings(pluginId);
                }}
              />
            </SystemAgendaDialog>
          );
        }}
      </Show>
    </section>
  );
}

function AuthorityDetails(props: {
  readonly authority: DomainRecordAuthority;
  readonly busy: boolean;
  readonly consents: Readonly<Record<string, boolean>>;
  readonly onChecked: (mode: DomainRecordAuthorityMode, checked: boolean) => void;
  readonly onSelectExternal: (mode: DomainRecordAuthorityMode) => void;
  readonly onSelectLocal: () => void;
  readonly onOpenConnections: () => void;
  readonly onOpenModuleSettings: () => void;
}) {
  return (
    <div class="domain-authority-details">
      <details class="domain-authority-card__scope">
        <summary>
          {props.authority.recordTypeIds.length} governed record
          {props.authority.recordTypeIds.length === 1 ? " type" : " types"}
        </summary>
        <ul>
          <For each={props.authority.recordTypeIds}>
            {(recordTypeId) => <li><code>{recordTypeId}</code></li>}
          </For>
        </ul>
      </details>

      <div class="domain-authority-card__modes">
        <For each={props.authority.modes}>
          {(mode) => (
            <section
              class="domain-authority-mode"
              classList={{ "domain-authority-mode--selected": mode.selected }}
              data-kind={mode.kind}
            >
              <header>
                <div>
                  <h5>{modeLabel(mode)}</h5>
                  <code>{mode.modeId}</code>
                </div>
                <Show when={mode.selected}>
                  <span class="domain-authority-mode__selected">Current</span>
                </Show>
              </header>

              <AuthorityModeControls
                authority={props.authority}
                mode={mode}
                busy={props.busy}
                checked={
                  props.consents[
                    authorityModeKey(props.authority.pluginId, mode.modeId)
                  ] === true
                }
                onChecked={(checked) => props.onChecked(mode, checked)}
                onSelectExternal={() => props.onSelectExternal(mode)}
                onSelectLocal={props.onSelectLocal}
                onOpenConnections={props.onOpenConnections}
                onOpenModuleSettings={props.onOpenModuleSettings}
              />
            </section>
          )}
        </For>
      </div>
    </div>
  );
}

function AuthorityModeControls(props: {
  readonly authority: DomainRecordAuthority;
  readonly mode: DomainRecordAuthorityMode;
  readonly busy: boolean;
  readonly checked: boolean;
  readonly onChecked: (checked: boolean) => void;
  readonly onSelectExternal: () => void;
  readonly onSelectLocal: () => void;
  readonly onOpenConnections: () => void;
  readonly onOpenModuleSettings: () => void;
}) {
  switch (props.mode.kind) {
    case "core_local":
      return (
        <>
          <p class="domain-authority-mode__summary">
            The official records stay in this local Branespace home.
          </p>
          <Show when={!props.mode.selected}>
            <button
              class="system-action system-action--quiet"
              type="button"
              disabled={props.busy}
              onClick={props.onSelectLocal}
            >
              Use local records
            </button>
          </Show>
        </>
      );
    case "plugin_local_provider":
      return <PluginLocalModeStatus mode={props.mode} />;
    case "external_provider":
      return (
        <ExternalModeControls
          authority={props.authority}
          mode={props.mode}
          busy={props.busy}
          checked={props.checked}
          onChecked={props.onChecked}
          onSelect={props.onSelectExternal}
          onOpenConnections={props.onOpenConnections}
          onOpenModuleSettings={props.onOpenModuleSettings}
        />
      );
    default:
      return unreachableAuthorityModeKind(props.mode.kind);
  }
}

function PluginLocalModeStatus(props: {
  readonly mode: DomainRecordAuthorityMode;
}) {
  return (
    <>
      <p class="domain-authority-mode__summary">
        This same-host, connectionless mode keeps one separate canonical
        dataset in the module's private local database. It grants no network or
        remote-disclosure authority.
      </p>
      <p class="domain-authority-mode__summary" role="status">
        {props.mode.ready
          ? "This exact plugin-local mode is ready on this host."
          : "This exact plugin-local mode is not ready on this host."}
      </p>
      <Show when={props.mode.blockerCodes.length > 0}>
        <div class="domain-authority-blockers">
          <strong>Before this mode can be used</strong>
          <ul>
            <For each={props.mode.blockerCodes}>
              {(code) => <li>{pluginLocalBlockerMessage(code)}</li>}
            </For>
          </ul>
        </div>
      </Show>
    </>
  );
}

function ExternalModeControls(props: {
  readonly authority: DomainRecordAuthority;
  readonly mode: DomainRecordAuthorityMode;
  readonly busy: boolean;
  readonly checked: boolean;
  readonly onChecked: (checked: boolean) => void;
  readonly onSelect: () => void;
  readonly onOpenConnections: () => void;
  readonly onOpenModuleSettings: () => void;
}) {
  const selectable = () => canAuthorizeExternal(props.mode);
  return (
    <>
      <p class="domain-authority-mode__summary">
        This remote mode owns one separate canonical dataset.
      </p>
      <ul class="domain-authority-disclosures" aria-label="Remote mode effects">
        <For each={props.authority.disclosureCodes}>
          {(code) => (
            <li>
              <strong>{DISCLOSURES[code].title}</strong>
              <span>{DISCLOSURES[code].detail}</span>
            </li>
          )}
        </For>
      </ul>
      <Show when={props.mode.blockerCodes.length > 0}>
        <div class="domain-authority-blockers" role="status">
          <strong>Before this mode can be used</strong>
          <ul>
            <For each={props.mode.blockerCodes}>
              {(code) => <li>{blockerMessage(code)}</li>}
            </For>
          </ul>
          <Show
            when={props.mode.blockerCodes.some((code) =>
              CONNECTION_BLOCKER_CODES.has(code)
            )}
          >
            <div class="domain-authority-blockers__actions">
              <button
                class="system-action system-action--quiet"
                type="button"
                onClick={props.onOpenConnections}
              >
                Open connections
              </button>
            </div>
          </Show>
          <Show when={props.mode.blockerCodes.includes("settings_required")}>
            <div class="domain-authority-blockers__actions">
              <button
                class="system-action system-action--quiet"
                type="button"
                onClick={props.onOpenModuleSettings}
              >
                Open module settings
              </button>
            </div>
          </Show>
        </div>
      </Show>
      <Show when={!props.mode.selected || !props.mode.ready}>
        <label class="domain-authority-consent">
          <input
            type="checkbox"
            checked={props.checked}
            disabled={!selectable() || props.busy}
            onChange={(event) => props.onChecked(event.currentTarget.checked)}
          />
          <span>
            I authorize this exact release, connection binding, record set, and
            closed remote-operation scope.
          </span>
        </label>
        <button
          class="system-action"
          type="button"
          disabled={!selectable() || !props.checked || props.busy}
          onClick={props.onSelect}
        >
          {props.mode.selected
            ? "Authorize exact remote scope"
            : "Use remote records"}
        </button>
      </Show>
    </>
  );
}

const CONNECTION_BLOCKER_CODES = new Set([
  "connection_required",
  "connection_unavailable",
  "credential_required",
]);

function canAuthorizeExternal(mode: DomainRecordAuthorityMode): boolean {
  return (
    mode.kind === "external_provider" &&
    (mode.ready ||
      mode.blockerCodes.every((code) => code === "authorization_required"))
  );
}

function selectedModeLabel(authority: DomainRecordAuthority): string {
  const mode = authority.modes.find(
    (candidate) => candidate.modeId === authority.selectedModeId,
  );
  if (mode?.kind === "external_provider") return "Remote records";
  if (mode?.kind === "plugin_local_provider") return "Plugin-local records";
  return "Local records";
}

function remoteReadiness(
  authority: DomainRecordAuthority,
): "available" | "setup-required" | "unavailable" {
  const remoteModes = authority.modes.filter(
    (mode) => mode.kind === "external_provider",
  );
  if (remoteModes.length === 0) return "unavailable";
  return remoteModes.some((mode) => mode.ready) ? "available" : "setup-required";
}

function remoteReadinessLabel(authority: DomainRecordAuthority): string {
  const readiness = remoteReadiness(authority);
  if (readiness === "available") return "Available";
  if (readiness === "setup-required") return "Setup needed";
  return "Not offered";
}

function resolvedModuleName(
  candidate: string | undefined,
  pluginId: string,
): string | undefined {
  const normalized = candidate?.trim();
  return normalized && normalized !== pluginId ? normalized : undefined;
}

function modeLabel(mode: DomainRecordAuthorityMode): string {
  switch (mode.kind) {
    case "core_local":
      return "Local records";
    case "plugin_local_provider":
      return "Plugin-local records";
    case "external_provider":
      return "Remote records";
    default:
      return unreachableAuthorityModeKind(mode.kind);
  }
}

function authorityModeKey(pluginId: string, modeId: string): string {
  return `${pluginId}\0${modeId}`;
}

function blockerMessage(code: string): string {
  const messages: Readonly<Record<string, string>> = {
    settings_required: "Save this module's settings first.",
    authorization_required: "Authorize the exact current remote scope below.",
    connection_required: "Configure a usable default connection first.",
    connection_unavailable: "The configured default connection is unavailable.",
    credential_required: "Configure every required connection credential first.",
    runtime_unavailable:
      "Restart Branespace so the exact activated runtime is available.",
    release_mismatch:
      "The installed module release does not match the active runtime.",
  };
  return messages[code] ?? `${humanizeCode(code)} is not ready.`;
}

function pluginLocalBlockerMessage(code: string): string {
  const messages: Readonly<Record<string, string>> = {
    settings_required: "Save this module's settings first.",
    runtime_unavailable: "The exact plugin-local runtime is unavailable.",
    release_mismatch: "The installed module release does not match the active runtime.",
  };
  return messages[code] ?? `${humanizeCode(code)} is not ready.`;
}

function unreachableAuthorityModeKind(value: never): never {
  throw new TypeError(
    `Unsupported domain-record authority kind: ${String(value)}`,
  );
}

function humanizeCode(code: string): string {
  const words = code.replaceAll(/[._-]+/g, " ");
  return `${words.slice(0, 1).toUpperCase()}${words.slice(1)}`;
}

function RefreshIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M15.1 7.3A5.8 5.8 0 1 0 15.5 12M15.1 3.8v3.7h-3.7" />
    </svg>
  );
}
