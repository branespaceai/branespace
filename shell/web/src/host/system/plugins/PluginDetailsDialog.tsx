import { Accordion, Button, DialogWindow, Icon } from "@brane-uikit";
import { For, Match, Show, Switch, createEffect, createMemo, createSignal, on, onCleanup } from "solid-js";

import type { PluginLifecycleOperation } from "../../../contracts/plugins/pluginLifecycle";
import type {
  PluginRegistryCatalogItem,
  PluginRegistrySource,
} from "../../../contracts/plugins/pluginRegistry";
import type {
  PluginInventory,
  PluginLifecycleProjection,
  PluginPreviewOperations,
} from "../../../contracts/plugins/pluginSystem";
import { UiAlert, UiKeyValueTable, UiLoadingIndicator } from "../../ui/UiPrimitives";
import {
  PluginIcon,
  PluginActivationBadge,
  lifecycleOperationLabel,
  pluginLifecycleActions,
  pluginLifecycleOperationAvailable,
  pluginSummary, pluginLifecycleSummary,
  SystemError,
} from "./pluginLifecyclePresentation";

import { PluginUpdateFindingDetails, type PluginUpdateFinding } from "./PluginUpdateCheckPanel";
import { pluginActivationRepair } from "./pluginLifecyclePresentation";
import { primaryPluginReleaseLabel } from "./pluginReleasePresentation";

export interface PluginCatalogDetail {
  readonly item: PluginRegistryCatalogItem;
  readonly source: PluginRegistrySource;
}

interface PluginDetailsDialogProps {
  readonly plugin: PluginLifecycleProjection;
  readonly inventory?: PluginInventory;
  readonly previewOperations?: PluginPreviewOperations;
  readonly updateFinding?: PluginUpdateFinding;
  readonly catalogDetail?: PluginCatalogDetail;
  readonly catalogLoading: boolean;
  readonly catalogError?: string;
  readonly authorityAvailable: boolean;
  readonly loading: boolean;
  readonly inventoryError?: string;
  readonly busyPluginId?: string;
  readonly lifecycleError?: string;
  readonly lifecycleStatus?: string;
  readonly activationConfirmation?: string;
  readonly onAction: (
    plugin: PluginLifecycleProjection,
    operation: PluginLifecycleOperation,
  ) => void;
  readonly onClose: () => void;
}

export function PluginDetailsDialog(props: PluginDetailsDialogProps) {
  const actions = () => pluginLifecycleActions(props.plugin);
  const requestClose = () => props.onClose();
  const preview = createPluginPreview(() => props.plugin, () => props.previewOperations);
  return (
    <DialogWindow class="plugin-detail-dialog" size="large" title={props.plugin.name}
      description={`${primaryPluginReleaseLabel(props.plugin)} · ${props.plugin.pluginId}`}
      closeLabel="Close plugin details" onClose={requestClose}
      footer={<div class="plugin-detail-dialog__footer">
          <span>{props.plugin.sourceOnly ? "Source definitions do not need activation." : "Lifecycle actions are validated and applied by Core."}</span>
          <div>
            <For each={actions()}>
              {(operation) => (
                <Button variant={operation === "install" ? "primary" : "quiet"}
                  class={`system-action${operation === "disable" ? " system-action--quiet" : ""}`}
                  type="button"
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
                    : operation === "activate" &&
                        props.activationConfirmation === props.plugin.pluginId
                      ? (props.plugin.activated ? "Confirm reload" : "Confirm activation")
                      : lifecycleOperationLabel(operation, props.plugin)}
                </Button>
              )}
            </For>
            <Button variant="quiet"
              class="system-action system-action--quiet"
              type="button"
              onClick={requestClose}
            >
              Close
            </Button>
          </div>
        </div>}>
        <div class="plugin-detail-dialog__feedback">
          <Show when={props.inventoryError}>
            {(message) => <SystemError message={message()} />}
          </Show>
          <Show when={props.lifecycleError}>
            {(message) => <SystemError message={message()} />}
          </Show>
          <Show when={props.lifecycleStatus}>
            {(message) => (
              <UiAlert severity="success" role="status">
                {message()}
              </UiAlert>
            )}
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
          catalogLoading={props.catalogLoading} catalogError={props.catalogError}
          preview={preview.state()} previewAlt={props.plugin.preview?.alt} onPreviewFailed={preview.failed} />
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

function PluginArtwork(props: {
  name: string;
  pluginId: string;
  alt?: string;
  state?: PluginPreviewState;
  onFailed?: (key: string) => void;
}) {
  return <Switch fallback={
    <div class="plugin-detail-dialog__artwork" role="img" aria-label={`No preview image for ${props.name}`}>
      <PluginIcon pluginId={props.pluginId} /><span>No preview image</span>
    </div>}>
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

export function RegistryPluginDetailsDialog(props: { detail: PluginCatalogDetail; onClose: () => void;
  onInstall?: () => void; busy?: boolean; error?: string; status?: string }) {
  return <DialogWindow class="plugin-detail-dialog" size="large" title={props.detail.item.displayName}
    description={`v${props.detail.item.currentVersion} · ${props.detail.item.pluginId}`}
    closeLabel="Close plugin details" onClose={props.onClose}
    footer={<div class="plugin-detail-dialog__footer">
      <span>{props.detail.source.acquisitionAvailable ? "Installation keeps activation and permissions under your control."
        : props.detail.source.acquisitionUnavailableReason}</span>
      <Show when={props.onInstall}><Button variant="primary" disabled={props.busy || !props.detail.source.acquisitionAvailable}
        onClick={props.onInstall}>{props.busy ? "Installing…" : "Install"}</Button></Show>
      <Button variant="secondary" disabled={props.busy} onClick={props.onClose}>Close</Button>
    </div>}>
    <Show when={props.error}>{(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}</Show>
    <Show when={props.status}>{(text) => <UiAlert severity="success" role="status">{text()}</UiAlert>}</Show>
    <PluginDetailContent name={props.detail.item.displayName} pluginId={props.detail.item.pluginId}
      catalogDetail={props.detail} />
  </DialogWindow>;
}

function PluginDetailContent(props: {
  name: string;
  pluginId: string;
  plugin?: PluginLifecycleProjection;
  inventory?: PluginInventory;
  catalogDetail?: PluginCatalogDetail;
  catalogLoading?: boolean;
  catalogError?: string;
  preview?: PluginPreviewState;
  previewAlt?: string;
  onPreviewFailed?: (key: string) => void;
}) {
  return <div class="plugin-detail-dialog__body">
    <PluginArtwork name={props.name} pluginId={props.pluginId} alt={props.previewAlt}
      state={props.preview} onFailed={props.onPreviewFailed} />
    <section aria-label="About">
      <h4>About</h4>
      <p class="plugin-detail-dialog__description">
        {props.plugin?.description ?? props.catalogDetail?.item.summary ?? (props.plugin ? pluginSummary(props.plugin, props.inventory) : "")}
      </p>
      <Show when={props.catalogLoading}><UiLoadingIndicator class="plugin-detail-dialog__loading" label="Loading publisher information from Core…" /></Show>
      <Show when={props.catalogError}>{(message) => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    </section>
    <Show when={props.plugin}>{(plugin) => <>
      <section aria-label="Core plugin status">
        <h4>Core lifecycle</h4>
        <p>{pluginLifecycleSummary(plugin(), props.inventory)}</p>
        <UiKeyValueTable label="Core plugin status" compact>
          <tr><th scope="row">Source</th><td>{booleanLabel(plugin().sourceDiscovered)}</td></tr>
          <tr><th scope="row">Installed</th><td>{booleanLabel(plugin().installed)}</td></tr>
          <tr><th scope="row">Enabled</th><td>{booleanLabel(plugin().enabled)}</td></tr>
          <tr><th scope="row">Activation</th><td><PluginActivationBadge plugin={plugin()} inventory={props.inventory}
            fallback={plugin().sourceOnly ? "Not required" : "Not installed"} /></td></tr>
          <tr><th scope="row">Runtime</th><td>{plugin().sourceOnly ? "Not required" : plugin().runtimeLoaded ? "Loaded" : "Not loaded"}</td></tr>
          <tr><th scope="row">Activation check</th><td>{plugin().sourceOnly ? "Not required" : plugin().preflightState === "eligible" ? "Ready" : plugin().preflightState === "blocked" ? "Needs attention" : "Not checked"}</td></tr>
        </UiKeyValueTable>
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
    </>}</Show>
    <Accordion class="br-accordion" multiple collapsible defaultValue={["registry"]}>
      <Show when={props.catalogDetail}>{(detail) =>
        <Accordion.Item class="br-accordion__item" value="registry">
          <Accordion.Header class="br-accordion__heading">
            <Accordion.Trigger class="br-accordion__trigger">Registry metadata<Icon name="plus" /></Accordion.Trigger>
          </Accordion.Header>
          <Accordion.Content class="br-accordion__content">
            <UiKeyValueTable label="Registry metadata" compact>
              <tr><th scope="row">Publisher</th><td>{detail().item.publisherName}</td></tr>
              <tr><th scope="row">Publisher claim</th><td>{detail().item.publisherVerification}</td></tr>
              <tr><th scope="row">Registry</th><td>{detail().source.displayName}</td></tr>
              <tr><th scope="row">Release</th><td>{detail().item.currentVersion} · {detail().item.releaseChannel}</td></tr>
              <tr><th scope="row">Trust claim</th><td>{detail().item.trustMode}</td></tr>
              <tr><th scope="row">Verification claim</th><td>{detail().item.verification}</td></tr>
              <Show when={detail().item.categories.length > 0}>
                <tr><th scope="row">Categories</th><td>{detail().item.categories.join(" · ")}</td></tr>
              </Show>
            </UiKeyValueTable>
          </Accordion.Content>
        </Accordion.Item>
      }</Show>
      <Show when={props.plugin}>{(plugin) =>
        <Accordion.Item class="br-accordion__item" value="technical">
          <Accordion.Header class="br-accordion__heading">
            <Accordion.Trigger class="br-accordion__trigger">Technical details<Icon name="plus" /></Accordion.Trigger>
          </Accordion.Header>
          <Accordion.Content class="br-accordion__content">
            <UiKeyValueTable label="Technical details" compact>
              <tr><th scope="row">Plugin ID</th><td><code>{plugin().pluginId}</code></td></tr>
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

function booleanLabel(value: boolean | null): string {
  if (value === null) return "Unknown";
  return value ? "Yes" : "No";
}
