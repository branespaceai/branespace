import {
  For,
  Show,
  createEffect,
  createSignal,
  onCleanup,
} from "solid-js";

import {
  DomainRecordAuthorityMutationError,
  type DomainRecordAuthority,
  type DomainRecordAuthorityDisclosureCode,
  type DomainRecordAuthorityMode,
  type DomainRecordAuthorityOperations,
} from "../contracts/domainRecordAuthorities";
import { UiAlert, UiLoadingIndicator } from "./UiPrimitives";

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
  const [consents, setConsents] = createSignal<Readonly<Record<string, boolean>>>(
    {},
  );
  let querySequence = 0;
  let queryController: AbortController | undefined;
  let mutationController: AbortController | undefined;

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
      setConsents({});
      return;
    }
    void refresh(operations);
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
      setStatus(completedMessage);
    } catch (caught) {
      const mutationError =
        caught instanceof DomainRecordAuthorityMutationError
          ? caught
          : new DomainRecordAuthorityMutationError(
              "outcome_unknown",
              "The data-authority selection outcome is unknown. Refresh before deciding whether to try again.",
            );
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

  return (
    <section
      class="domain-authority-manager"
      aria-labelledby="domain-authority-manager-title"
      aria-busy={loading() || busyKey() !== undefined}
    >
      <header class="domain-authority-manager__header">
        <div>
          <h3 id="domain-authority-manager-title">Data authority</h3>
          <p>
            Choose where each module's declared application records are
            canonical. Local records remain the default.
          </p>
        </div>
        <button
          class="system-action system-action--quiet"
          type="button"
          disabled={
            !props.authorityAvailable ||
            props.operations === undefined ||
            loading() ||
            busyKey() !== undefined
          }
          onClick={() => void refresh()}
        >
          Refresh
        </button>
      </header>

      <Show when={!props.authorityAvailable || props.operations === undefined}>
        <UiAlert severity="warning" title="Trusted command authority unavailable">
          Open Branespace from a fresh trusted launch URL before changing data
          authority.
        </UiAlert>
      </Show>
      <Show when={error()}>
        {(message) => (
          <UiAlert severity="error" title="Data authority unavailable">
            {message()}
          </UiAlert>
        )}
      </Show>
      <Show when={status()}>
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
              No activated module declares an alternate record authority.
            </p>
          </Show>
        }
      >
        <div class="domain-authority-manager__list">
          <For each={authorities()}>
            {(authority) => (
              <article
                class="domain-authority-card"
                aria-labelledby={`domain-authority-${authority.pluginId}`}
              >
                <header class="domain-authority-card__header">
                  <div>
                    <p class="domain-authority-card__eyebrow">Module</p>
                    <h4 id={`domain-authority-${authority.pluginId}`}>
                      {authority.pluginId}
                    </h4>
                    <p>Release {authority.pluginVersion}</p>
                  </div>
                  <span class="domain-authority-card__current">
                    {selectedModeLabel(authority)}
                  </span>
                </header>

                <details class="domain-authority-card__scope">
                  <summary>
                    {authority.recordTypeIds.length} governed record
                    {authority.recordTypeIds.length === 1 ? " type" : " types"}
                  </summary>
                  <ul>
                    <For each={authority.recordTypeIds}>
                      {(recordTypeId) => <li><code>{recordTypeId}</code></li>}
                    </For>
                  </ul>
                </details>

                <div class="domain-authority-card__modes">
                  <For each={authority.modes}>
                    {(mode) => (
                      <section
                        class="domain-authority-mode"
                        classList={{
                          "domain-authority-mode--selected": mode.selected,
                        }}
                        data-kind={mode.kind}
                      >
                        <header>
                          <div>
                            <h5>{modeLabel(mode)}</h5>
                            <code>{mode.modeId}</code>
                          </div>
                          <Show when={mode.selected}>
                            <span class="domain-authority-mode__selected">
                              Current
                            </span>
                          </Show>
                        </header>

                        <Show
                          when={mode.kind === "core_local"}
                          fallback={
                            <ExternalModeControls
                              authority={authority}
                              mode={mode}
                              busy={busyKey() !== undefined}
                              checked={
                                consents()[
                                  authorityModeKey(
                                    authority.pluginId,
                                    mode.modeId,
                                  )
                                ] === true
                              }
                              onChecked={(checked) => {
                                const key = authorityModeKey(
                                  authority.pluginId,
                                  mode.modeId,
                                );
                                setConsents((current) => ({
                                  ...current,
                                  [key]: checked,
                                }));
                              }}
                              onSelect={() =>
                                void selectExternal(authority, mode)
                              }
                              onOpenConnections={props.onOpenConnections}
                              onOpenModuleSettings={() =>
                                props.onOpenModuleSettings(authority.pluginId)
                              }
                            />
                          }
                        >
                          <p class="domain-authority-mode__summary">
                            Canonical records stay in this local Branespace home.
                          </p>
                          <Show when={!mode.selected}>
                            <button
                              class="system-action system-action--quiet"
                              type="button"
                              disabled={busyKey() !== undefined}
                              onClick={() => void selectLocal(authority)}
                            >
                              Use local records
                            </button>
                          </Show>
                        </Show>
                      </section>
                    )}
                  </For>
                </div>
              </article>
            )}
          </For>
        </div>
      </Show>
    </section>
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
  return mode?.kind === "external_provider" ? "Remote records" : "Local records";
}

function modeLabel(mode: DomainRecordAuthorityMode): string {
  return mode.kind === "external_provider" ? "Remote records" : "Local records";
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
    runtime_unavailable: "Restart Core so the exact activated runtime is available.",
    release_mismatch: "The installed module release does not match the active runtime.",
  };
  return messages[code] ?? `${humanizeCode(code)} is not ready.`;
}

function humanizeCode(code: string): string {
  const words = code.replaceAll(/[._-]+/g, " ");
  return `${words.slice(0, 1).toUpperCase()}${words.slice(1)}`;
}
