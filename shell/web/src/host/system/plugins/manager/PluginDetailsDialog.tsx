import { Accordion, Badge, Button, DialogWindow, Icon } from "@brane-uikit";
import { For, Match, Show, Switch, createEffect, createMemo, createSignal, on, onCleanup, type JSX } from "solid-js";

import type { PluginLifecycleOperation } from "../../../../contracts/plugins/pluginLifecycle";
import type {
  PluginRegistryCatalogItem,
  PluginRegistrySource,
} from "../../../../contracts/plugins/pluginRegistry";
import type {
  PluginInventory,
  PluginLifecycleProjection,
  PluginPreviewOperations,
} from "../../../../contracts/plugins/pluginSystem";
import { UiAlert, UiKeyValueTable, UiLoadingIndicator } from "../../../ui/UiPrimitives";
import {
  PENDING_VERIFICATION,
  PluginIcon,
  type PluginLifecycleNotice,
  PluginLifecycleStatus,
  lifecycleOperationLabel,
  pluginActivationLabel,
  pluginActivationRepair,
  pluginCardStatus,
  pluginLifecycleActions,
  pluginLifecycleOperationAvailable,
  pluginLifecycleSummary,
  pluginLifecycleTrack,
  pluginStatusChip,
  SystemError,
} from "./pluginLifecyclePresentation";

import { PluginUpdateFindingDetails, type PluginUpdateFinding } from "./PluginUpdateCheckPanel";
import { pluginVersionLabel } from "./pluginReleasePresentation";
import { pluginRuntimeReconciliationVerified } from "./pluginRuntimeReconciliation";

export interface PluginCatalogDetail {
  readonly item: PluginRegistryCatalogItem;
  readonly source: PluginRegistrySource;
}

/** What an activated plugin adds, from catalogs Settings already reads; skills follow its activated release. */
export interface PluginContributions {
  readonly settings: boolean;
  readonly connectionTypes: readonly string[];
  readonly contracts: number;
  readonly skills: readonly string[] | "unavailable" | undefined;
}

interface PluginDetailsDialogProps {
  readonly plugin: PluginLifecycleProjection;
  readonly inventory?: PluginInventory;
  readonly previewOperations?: PluginPreviewOperations;
  readonly updateFinding?: PluginUpdateFinding;
  readonly onReviewRegistry?: () => void;
  readonly catalogDetail?: PluginCatalogDetail;
  readonly catalogLoading: boolean;
  readonly catalogError?: string;
  readonly authorityAvailable: boolean;
  readonly loading: boolean;
  readonly inventoryError?: string;
  readonly busyPluginId?: string;
  readonly onRetryRuntimeVerification?: () => void;
  readonly lifecycleError?: string;
  readonly lifecycleStatus?: PluginLifecycleNotice;
  readonly activationConfirmation?: string;
  readonly contributions?: PluginContributions;
  readonly onOpenModuleSettings?: () => void;
  readonly onOpenConnections?: () => void;
  readonly onOpenContracts?: () => void;
  readonly onOpenSkills?: () => void;
  /** Steps to the neighbouring plugin in the list's order; absent at either end or while busy. */
  readonly onPrevious?: () => void;
  readonly onNext?: () => void;
  /** Read out after stepping, since the window's content changes without moving focus. */
  readonly announcement?: string;
  readonly onAction: (
    plugin: PluginLifecycleProjection,
    operation: PluginLifecycleOperation,
  ) => void;
  readonly onClose: () => void;
  /** Runs once the window has closed and released focus; the owner decides where focus goes. */
  readonly onClosed?: () => void;
}

export function PluginDetailsDialog(props: PluginDetailsDialogProps) {
  const actions = createMemo(() => props.onRetryRuntimeVerification ? [] : pluginLifecycleActions(props.plugin));
  const variant = (operation: PluginLifecycleOperation) =>
    operation === "uninstall" ? "danger-quiet" : operation === "disable" ? "quiet" : "primary";
  const actionButton = (operation: PluginLifecycleOperation) => (
    <Button variant={variant(operation)}
      disabled={
        !props.authorityAvailable ||
        props.loading ||
        props.inventoryError !== undefined ||
        props.busyPluginId !== undefined ||
        !pluginLifecycleOperationAvailable(props.plugin, operation)
      }
      onClick={() => props.onAction(props.plugin, operation)}
    >
      {props.busyPluginId === props.plugin.pluginId
        ? "Working…"
        : operation === "activate" && props.activationConfirmation === props.plugin.pluginId
          ? (props.plugin.activated ? "Confirm reload" : "Confirm activation")
          : lifecycleOperationLabel(operation, props.plugin)}
    </Button>
  );
  const requestClose = () => props.onClose();
  const preview = createPluginPreview(() => props.plugin, () => props.previewOperations);
  return (
    <DialogWindow class="plugin-detail-dialog" bodyClass="plugin-detail-dialog__page" size="large" title={props.plugin.name}
      titleAccessory={<PluginStatusChip plugin={props.plugin} inventory={props.inventory} pending={!!props.onRetryRuntimeVerification} />}
      description={pluginVersionLabel(props.plugin, false)}
      headerActions={<>
        <Show when={props.onReviewRegistry}>{review =>
          <Button class="plugin-detail-dialog__review" variant="secondary" onClick={() => review()()}>
            Review registry release
          </Button>
        }</Show>
        <div class="plugin-detail-dialog__stepper">
          {/* aria-disabled keeps focus on the button when stepping reaches either end. */}
          <Button variant="quiet" type="button" class="br-icon-button" aria-label="Previous plugin"
            aria-disabled={props.onPrevious === undefined ? "true" : undefined}
            onClick={() => props.onPrevious?.()}><Icon name="left" /></Button>
          <Button variant="quiet" type="button" class="br-icon-button" aria-label="Next plugin"
            aria-disabled={props.onNext === undefined ? "true" : undefined}
            onClick={() => props.onNext?.()}><Icon name="right" /></Button>
        </div>
      </>}
      closeLabel="Close plugin details" onClose={requestClose} onCloseAutoFocus={props.onClosed}
      footer={<div class="plugin-detail-dialog__footer">
        <span>{props.plugin.sourceOnly ? "Source definitions do not need activation." : "Lifecycle actions are validated and applied by Core."}</span>
        <div>
          <For each={actions().filter(operation => variant(operation) !== "primary")}>{actionButton}</For>
          <Button variant="secondary" onClick={requestClose}>Close</Button>
          <Show when={props.onRetryRuntimeVerification}>{retry =>
            <Button variant="primary" disabled={props.busyPluginId !== undefined} onClick={() => retry()()}>
              Retry runtime verification
            </Button>
          }</Show>
          <For each={actions().filter(operation => variant(operation) === "primary")}>{actionButton}</For>
        </div>
      </div>}>
        <p class="br-sr-only" role="status">{props.announcement ?? ""}</p>
        <div class="plugin-detail-dialog__feedback">
          <Show when={props.inventoryError}>
            {(message) => <SystemError message={message()} />}
          </Show>
          <Show when={props.lifecycleError}>
            {(message) => <SystemError message={message()} />}
          </Show>
          <Show when={props.lifecycleStatus}>
            {(notice) => <PluginLifecycleStatus notice={notice()} />}
          </Show>
          <Show
            when={!props.plugin.sourceOnly && props.activationConfirmation === props.plugin.pluginId}
          >
            <UiAlert severity="warning" role="status">
              {props.plugin.activated
                ? "Confirm reload to request this exact activated release. Active work must finish before Core can reload."
                : "Activation may prepare the database and briefly reconnect Branespace. Select Confirm activation to proceed; disconnecting does not undo changes."}
            </UiAlert>
          </Show>
        </div>

        <Show when={props.updateFinding}>{(finding) => <PluginUpdateFindingDetails finding={finding()} />}</Show>
        <PluginDetailContent name={props.plugin.name} pluginId={props.plugin.pluginId}
          plugin={props.plugin} inventory={props.inventory} catalogDetail={props.catalogDetail}
          verificationPending={!!props.onRetryRuntimeVerification}
          catalogLoading={props.catalogLoading} catalogError={props.catalogError}
          preview={preview.state()} previewAlt={props.plugin.preview?.alt} onPreviewFailed={preview.failed}
          contributions={props.contributions} onOpenModuleSettings={props.onOpenModuleSettings}
          onOpenConnections={props.onOpenConnections} onOpenContracts={props.onOpenContracts}
          onOpenSkills={props.onOpenSkills} />
    </DialogWindow>
  );
}

type PluginPreviewState =
  | { readonly status: "loading"; readonly key: string }
  | { readonly status: "ready"; readonly key: string; readonly src: string }
  | { readonly status: "failed"; readonly key: string };

/** One read per open dialog and declaration; close, unmount or a new key aborts and drops it. */
function createPluginPreview(
  plugin: () => PluginLifecycleProjection,
  operations: () => PluginPreviewOperations | undefined,
) {
  const [state, setState] = createSignal<PluginPreviewState>();
  const key = createMemo(() => {
    const descriptor = plugin().preview;
    return descriptor && operations() ? `${plugin().pluginId}\n${descriptor.descriptorDigest}` : undefined;
  });
  let controller: AbortController | undefined;
  const stop = () => {
    controller?.abort();
    controller = undefined;
    setState(undefined);
  };
  createEffect(on(key, (current) => {
    stop();
    const descriptor = plugin().preview;
    const reader = operations();
    if (current === undefined || !descriptor || !reader) return;
    const active = (controller = new AbortController());
    setState({ status: "loading", key: current });
    readPreviewDataUrl(reader, { pluginId: plugin().pluginId, descriptorDigest: descriptor.descriptorDigest }, active.signal)
      .then((src) => { if (controller === active) setState({ status: "ready", key: current, src }); })
      .catch(() => { if (controller === active) setState({ status: "failed", key: current }); });
  }));
  onCleanup(stop);
  return {
    state,
    failed(failedKey: string) {
      const current = state();
      if (current?.status === "ready" && current.key === failedKey) setState({ status: "failed", key: failedKey });
    },
  };
}

async function readPreviewDataUrl(
  operations: PluginPreviewOperations,
  request: { readonly pluginId: string; readonly descriptorDigest: string },
  signal: AbortSignal,
): Promise<string> {
  const blob = await operations.readPluginPreview(request, { signal });
  if (signal.aborted) throw new Error("Plugin preview read was cancelled.");
  // A data: URL fits the host CSP's img-src and leaves no object URL to revoke.
  const url = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    const abort = () => reader.abort();
    signal.addEventListener("abort", abort, { once: true });
    reader.onloadend = () => {
      signal.removeEventListener("abort", abort);
      if (typeof reader.result === "string") resolve(reader.result);
      else reject(new Error("Plugin preview is unavailable."));
    };
    reader.readAsDataURL(blob);
  });
  if (!/^data:image\/(?:png|jpeg|webp);base64,/.test(url)) throw new Error("Plugin preview is unavailable.");
  return url;
}

function readyPreview(state: PluginPreviewState | undefined) {
  return state?.status === "ready" ? state : undefined;
}

/** A declared preview, while it loads and once it reads; nothing when no preview is declared or it fails. */
function PluginArtwork(props: {
  name: string;
  pluginId: string;
  alt?: string;
  state?: PluginPreviewState;
  onFailed?: (key: string) => void;
}) {
  return <Switch>
    <Match when={props.state?.status === "loading"}>
      <div class="plugin-detail-dialog__artwork plugin-detail-dialog__artwork--preview" role="img"
        aria-busy="true" aria-label={`Loading preview image for ${props.name}`}>
        <PluginIcon pluginId={props.pluginId} />
      </div>
    </Match>
    <Match when={readyPreview(props.state)} keyed>{(ready) =>
      <div class="plugin-detail-dialog__artwork plugin-detail-dialog__artwork--preview">
        <img src={ready.src} alt={props.alt ?? ""} decoding="async" draggable={false}
          onError={() => props.onFailed?.(ready.key)} />
      </div>
    }</Match>
  </Switch>;
}

/** The header chip: what the card's status line says, or what a quiet card means. */
function PluginStatusChip(props: { plugin: PluginLifecycleProjection; inventory?: PluginInventory; pending?: boolean }) {
  const chip = () => props.pending ? PENDING_VERIFICATION : pluginStatusChip(props.plugin, props.inventory);
  return <Badge class="br-badge plugin-status-chip" data-tone={chip().tone}
    data-group={props.pending ? PENDING_VERIFICATION.group : pluginCardStatus(props.plugin, props.inventory)?.group} aria-label={`Status: ${chip().label}`}>{chip().label}</Badge>;
}

export function RegistryPluginDetailsDialog(props: { detail: PluginCatalogDetail; onClose: () => void;
  starterVersion?: string; onInstall?: () => void; busy?: boolean; error?: string; status?: string; children?: JSX.Element }) {
  return <DialogWindow class="plugin-detail-dialog" size="large" title={props.detail.item.displayName}
    description={`v${props.detail.item.currentVersion} · ${props.detail.item.pluginId}`}
    closeLabel="Close plugin details" onClose={props.onClose}
    footer={<div class="plugin-detail-dialog__footer">
      <span>{props.starterVersion ? `Replace bundled v${props.starterVersion} with v${props.detail.item.currentVersion} from ${props.detail.source.displayName}. The new release starts inactive.`
        : props.detail.source.acquisitionAvailable ? "Installation keeps activation and permissions under your control."
        : props.detail.source.acquisitionUnavailableReason}</span>
      <div>
        <Button variant="secondary" disabled={props.busy} onClick={props.onClose}>Close</Button>
        <Show when={props.onInstall}><Button variant="primary" disabled={props.busy || !props.detail.source.acquisitionAvailable}
          onClick={props.onInstall}>{props.starterVersion ? (props.busy ? "Replacing…" : "Replace release") : (props.busy ? "Installing…" : "Install")}</Button></Show>
      </div>
    </div>}>
    <Show when={props.error}>{(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}</Show>
    <Show when={props.status}>{(text) => <UiAlert severity="success" role="status">{text()}</UiAlert>}</Show>
    {props.children}
    <PluginDetailContent name={props.detail.item.displayName} pluginId={props.detail.item.pluginId}
      catalogDetail={props.detail} />
  </DialogWindow>;
}

function PluginDetailContent(props: {
  name: string;
  pluginId: string;
  plugin?: PluginLifecycleProjection;
  verificationPending?: boolean;
  inventory?: PluginInventory;
  catalogDetail?: PluginCatalogDetail;
  catalogLoading?: boolean;
  catalogError?: string;
  preview?: PluginPreviewState;
  previewAlt?: string;
  onPreviewFailed?: (key: string) => void;
  contributions?: PluginContributions;
  onOpenModuleSettings?: () => void;
  onOpenConnections?: () => void;
  onOpenContracts?: () => void;
  onOpenSkills?: () => void;
}) {
  const about = () => props.plugin?.description ?? props.catalogDetail?.item.summary;
  return <div class="plugin-detail-dialog__body">
    <PluginArtwork name={props.name} pluginId={props.pluginId} alt={props.previewAlt}
      state={props.preview} onFailed={props.onPreviewFailed} />
    <Show when={about() || props.catalogLoading || props.catalogError}>
      <section aria-label="About">
        <Show when={about()}>{(text) => <>
          <h4>About</h4>
          <p class="plugin-detail-dialog__description">{text()}</p>
        </>}</Show>
        <Show when={props.catalogLoading}><UiLoadingIndicator class="plugin-detail-dialog__loading" label="Loading publisher information from Core…" /></Show>
        <Show when={props.catalogError}>{(message) => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
      </section>
    </Show>
    <Show when={props.plugin}>{(plugin) => <>
      <section aria-label="Core plugin status">
        <h4>{props.verificationPending ? "Last confirmed status" : "Status"}</h4>
        <Show when={pluginLifecycleTrack(plugin(), props.inventory)}>{(steps) =>
          <ol class="plugin-lifecycle-track" aria-label="Lifecycle">
            <For each={steps()}>{(step) =>
              <li class="plugin-lifecycle-track__step" data-state={step.state}>
                <span class="plugin-lifecycle-track__chip">
                  <Show when={step.state === "done"}><Icon name="check" /></Show>
                  {/* A mark beside the colour, so a problem or an unknown step reads without it. */}
                  <Show when={step.state === "problem" || step.state === "unknown"}>
                    <span class="plugin-lifecycle-track__mark" aria-hidden="true">{step.state === "problem" ? "!" : "?"}</span>
                  </Show>
                  <span class="plugin-lifecycle-track__label">{step.label}</span>
                </span>
                <span class="br-sr-only">{stepStateLabel(step.state)}</span>
              </li>
            }</For>
          </ol>
        }</Show>
        {/* A healthy plugin's track says it all; anything else keeps Core's explanation. */}
        <Show when={!props.verificationPending && (plugin().sourceOnly || pluginCardStatus(plugin(), props.inventory) !== undefined)}>
          <p class="plugin-detail-dialog__status-note">{pluginLifecycleSummary(plugin(), props.inventory)}</p>
        </Show>
      </section>
      <Show when={!plugin().sourceOnly && plugin().preflightBlockers.length > 0}>
        <UiAlert severity="warning" title="Activation needs attention">
          <For each={plugin().preflightBlockers}>{(blocker) => <div>
            <strong>{pluginActivationRepair(blocker.code).title}</strong>
            <p>{blocker.detail}</p>
            <p>{pluginActivationRepair(blocker.code).nextStep}</p>
          </div>}</For>
        </UiAlert>
      </Show>
      <Show when={props.contributions && contributionCount(props.contributions) > 0 ? props.contributions : undefined}>{(adds) =>
        <section aria-label="Adds to Branespace">
          <h4>Adds to Branespace</h4>
          <UiKeyValueTable label="Adds to Branespace" class="plugin-contributions" compact>
            <Show when={adds().settings}>
              <ContributionRow label="Settings" value="Module settings" action="Open settings" onAction={props.onOpenModuleSettings} />
            </Show>
            <Show when={adds().connectionTypes.length > 0}>
              <ContributionRow label="Connections" value={adds().connectionTypes.join(", ")}
                action="Open Connections" onAction={props.onOpenConnections} />
            </Show>
            <Show when={adds().contracts > 0}>
              <ContributionRow label="Contracts"
                value={adds().contracts === 1 ? "1 capability contract" : `${adds().contracts} capability contracts`}
                action="View in Profiles" onAction={props.onOpenContracts} />
            </Show>
            <Show when={adds().skills === "unavailable"}>
              <ContributionRow label="Skills" value="Skills could not be read." />
            </Show>
            <Show when={Array.isArray(adds().skills) && (adds().skills as readonly string[]).length > 0}>
              <ContributionRow label="Skills" value={(adds().skills as readonly string[]).map((name) => `$${name}`).join(", ")}
                action="Open Skills" onAction={props.onOpenSkills} />
            </Show>
          </UiKeyValueTable>
        </section>
      }</Show>
    </>}</Show>
    <Accordion class="br-accordion plugin-detail-dialog__accordions" multiple collapsible
      defaultValue={props.plugin === undefined ? ["registry"] : []}>
      <Show when={props.catalogDetail}>{(detail) =>
        <Accordion.Item class="br-accordion__item" value="registry">
          <Accordion.Header class="br-accordion__heading">
            <Accordion.Trigger class="br-accordion__trigger">Registry listing<Icon name="chevron" /></Accordion.Trigger>
          </Accordion.Header>
          <Accordion.Content class="br-accordion__content">
            <p class="plugin-detail-dialog__registry-note">
              Claims {detail().source.displayName} publishes under this plugin ID. Core does not check them against the installed files.
            </p>
            <UiKeyValueTable label="Registry listing" compact>
              <tr><th scope="row">Publisher</th><td>{detail().item.publisherName}</td></tr>
              <tr><th scope="row">Publisher claim</th><td>{claimLabel(detail().item.publisherVerification)}</td></tr>
              <tr><th scope="row">Release</th><td>{detail().item.currentVersion} · {claimLabel(detail().item.releaseChannel)}</td></tr>
              <tr><th scope="row">Trust claim</th><td>{claimLabel(detail().item.trustMode)}</td></tr>
              <tr><th scope="row">Verification claim</th><td>{claimLabel(detail().item.verification)}</td></tr>
              <Show when={detail().item.categories.length > 0}>
                <tr><th scope="row">Categories</th><td>{detail().item.categories.join(" · ")}</td></tr>
              </Show>
              <tr><th scope="row">Registry</th><td>{detail().source.displayName}</td></tr>
            </UiKeyValueTable>
          </Accordion.Content>
        </Accordion.Item>
      }</Show>
      <Show when={props.plugin}>{(plugin) =>
        <Accordion.Item class="br-accordion__item" value="technical">
          <Accordion.Header class="br-accordion__heading">
            <Accordion.Trigger class="br-accordion__trigger">Technical details<Icon name="chevron" /></Accordion.Trigger>
          </Accordion.Header>
          <Accordion.Content class="br-accordion__content">
            <UiKeyValueTable label="Technical details" compact>
              <tr><th scope="row">Plugin ID</th><td><code>{plugin().pluginId}</code></td></tr>
              <tr><th scope="row">Source</th><td>{booleanLabel(plugin().sourceDiscovered)}</td></tr>
              <tr><th scope="row">Installed</th><td>{booleanLabel(plugin().installed)}</td></tr>
              <tr><th scope="row">Enabled</th><td>{booleanLabel(plugin().enabled)}</td></tr>
              <tr><th scope="row">Activation</th><td>{plugin().sourceOnly ? "Not required"
                : pluginActivationLabel(plugin(), props.inventory) ?? "Not installed"}</td></tr>
              <tr><th scope="row">Runtime</th><td>{runtimeLabel(plugin(), props.inventory)}</td></tr>
              <tr><th scope="row">Activation check</th><td>{plugin().sourceOnly ? "Not required" : plugin().preflightState === "eligible" ? "Ready" : plugin().preflightState === "blocked" ? "Needs attention" : "Not checked"}</td></tr>
              <tr><th scope="row">Source release</th><td>{plugin().sourceVersion ?? "Unavailable"}</td></tr>
              <tr><th scope="row">Installed release</th><td>{plugin().lifecycleVersion ?? "Not installed"}</td></tr>
              <tr><th scope="row">Lifecycle state</th><td>{plugin().lifecycleState ?? "None"}</td></tr>
              <tr><th scope="row">Runtime result</th><td>{plugin().runtimeState ?? "Not loaded"}</td></tr>
              <Show when={plugin().runtimeDetail}>{(detail) => <tr><th scope="row">Runtime detail</th><td>{detail()}</td></tr>}</Show>
              <Show when={plugin().sourceManifestDigest}>{(digest) => <tr><th scope="row">Manifest digest</th><td><code>{digest()}</code></td></tr>}</Show>
            </UiKeyValueTable>
          </Accordion.Content>
        </Accordion.Item>
      }</Show>
    </Accordion>
  </div>;
}

function ContributionRow(props: { label: string; value: string; action?: string; onAction?: () => void }) {
  return <tr><th scope="row">{props.label}</th><td>
    <div class="plugin-contributions__value">
      <span>{props.value}</span>
      <Show when={props.action && props.onAction}>
        <Button variant="quiet" size="small" type="button" class="plugin-contributions__action"
          onClick={() => props.onAction?.()}>{props.action}</Button>
      </Show>
    </div>
  </td></tr>;
}

function contributionCount(adds: PluginContributions): number {
  return Number(adds.settings) + adds.connectionTypes.length + adds.contracts
    + (adds.skills === "unavailable" ? 1 : adds.skills?.length ?? 0);
}

/** A registry's own claim in plain words; claims stay untoned because Core verified none of them. */
function claimLabel(value: string): string {
  const words = value.replaceAll("-", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function stepStateLabel(state: "done" | "waiting" | "problem" | "unknown"): string {
  return state === "done" ? "(done)" : state === "problem" ? "(needs attention)" : state === "unknown" ? "(unknown)" : "(not yet)";
}

function runtimeLabel(plugin: PluginLifecycleProjection, inventory?: PluginInventory): string {
  if (plugin.sourceOnly) return "Not required";
  if (plugin.runtimeLoaded) return "Loaded";
  if (plugin.runtimeState === "skipped_no_runtime_entrypoint"
    && pluginRuntimeReconciliationVerified(inventory, plugin, "activate", undefined)) return "No runtime needed";
  return "Not loaded";
}

function booleanLabel(value: boolean | null): string {
  if (value === null) return "Unknown";
  return value ? "Yes" : "No";
}
