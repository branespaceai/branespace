import { createUniqueId, For, onMount, Show } from "solid-js";

import type { PluginLifecycleOperation } from "../../../contracts/plugins/pluginLifecycle";
import type {
  PluginRegistryCatalogItem,
  PluginRegistrySource,
} from "../../../contracts/plugins/pluginRegistry";
import type { PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { UiAlert, UiLoadingIndicator, UiTooltip } from "../../ui/UiPrimitives";
import {
  InfoIcon,
  lifecycleOperationLabel,
  PluginIcon,
  pluginLifecycleActions,
  pluginLifecycleOperationAvailable,
  pluginSummary,
  SystemError,
} from "./pluginLifecyclePresentation";

export interface PluginCatalogDetail {
  readonly item: PluginRegistryCatalogItem;
  readonly source: PluginRegistrySource;
}

interface PluginDetailsDialogProps {
  readonly plugin: PluginLifecycleProjection;
  readonly catalogDetail?: PluginCatalogDetail;
  readonly catalogLoading: boolean;
  readonly catalogError?: string;
  readonly authorityAvailable: boolean;
  readonly loading: boolean;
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
  const titleId = `plugin-detail-title-${createUniqueId()}`;
  const descriptionId = `plugin-detail-description-${createUniqueId()}`;
  const actions = () => pluginLifecycleActions(props.plugin);
  let dialog: HTMLDialogElement | undefined;
  let closeButton: HTMLButtonElement | undefined;

  const requestClose = () => {
    if (dialog?.open && typeof dialog.close === "function") {
      dialog.close();
      return;
    }
    props.onClose();
  };

  onMount(() => {
    if (dialog !== undefined && !dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    }
    queueMicrotask(() => closeButton?.focus());
  });

  return (
    <dialog
      class="plugin-detail-dialog"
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
      onClose={() => props.onClose()}
      onClick={(event) => {
        if (event.target === event.currentTarget) requestClose();
      }}
      on:keydown={(event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        event.stopPropagation();
        requestClose();
      }}
    >
      <div class="plugin-detail-dialog__shell">
        <header class="plugin-detail-dialog__header">
          <PluginIcon pluginId={props.plugin.pluginId} />
          <div class="plugin-detail-dialog__identity">
            <div class="plugin-detail-dialog__title-row">
              <h3 id={titleId}>{props.plugin.name}</h3>
              <span class="plugin-detail-dialog__version">
                v{props.plugin.version}
              </span>
            </div>
            <code>{props.plugin.pluginId}</code>
          </div>
          <button
            class="system-icon-action plugin-detail-dialog__close"
            type="button"
            aria-label="Close plugin details"
            ref={(element) => {
              closeButton = element;
            }}
            onClick={requestClose}
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="m5 5 10 10M15 5 5 15" />
            </svg>
          </button>
        </header>

        <div class="plugin-detail-dialog__feedback">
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
            when={props.activationConfirmation === props.plugin.pluginId}
          >
            <UiAlert severity="warning" role="status">
              Activation may stage artifacts and run plugin migrations. Select
              Confirm activation to proceed; disconnecting is not rollback.
            </UiAlert>
          </Show>
        </div>

        <div class="plugin-detail-dialog__body">
          <div class="plugin-detail-dialog__content">
            <section aria-labelledby={`${titleId}-about`}>
              <h4 id={`${titleId}-about`}>About</h4>
              <p id={descriptionId} class="plugin-detail-dialog__description">
                {props.catalogDetail?.item.summary ?? pluginSummary(props.plugin)}
              </p>
              <Show when={props.catalogLoading}>
                <UiLoadingIndicator
                  class="plugin-detail-dialog__loading"
                  label="Loading publisher information from Core…"
                />
              </Show>
              <Show when={props.catalogError}>
                {(message) => <UiAlert severity="warning">{message()}</UiAlert>}
              </Show>
              <Show
                when={
                  !props.catalogLoading &&
                  props.catalogError === undefined &&
                  props.catalogDetail === undefined
                }
              >
                <p class="plugin-detail-dialog__empty">
                  No extended publisher content is available for this release.
                </p>
              </Show>
            </section>

            <Show when={props.catalogDetail} keyed>
              {(detail) => (
                <section
                  class="plugin-detail-dialog__registry"
                  aria-labelledby={`${titleId}-registry`}
                >
                  <div class="plugin-detail-dialog__section-heading">
                    <h4 id={`${titleId}-registry`}>Registry metadata</h4>
                    <span>Publisher supplied</span>
                  </div>
                  <dl class="plugin-detail-dialog__facts">
                    <div>
                      <dt>Publisher</dt>
                      <dd>{detail.item.publisherName}</dd>
                    </div>
                    <div><dt>Publisher claim</dt><dd>{detail.item.publisherVerification}</dd></div>
                    <div><dt>Registry</dt><dd>{detail.source.displayName}</dd></div>
                    <div>
                      <dt>Release</dt>
                      <dd>{detail.item.currentVersion} · {detail.item.releaseChannel}</dd>
                    </div>
                    <div><dt>Trust claim</dt><dd>{detail.item.trustMode}</dd></div>
                    <div><dt>Verification claim</dt><dd>{detail.item.verification}</dd></div>
                  </dl>
                  <Show when={detail.item.categories.length > 0}>
                    <ul class="plugin-detail-dialog__chips" aria-label="Categories">
                      <For each={detail.item.categories}>
                        {(category) => <li>{category}</li>}
                      </For>
                    </ul>
                  </Show>
                </section>
              )}
            </Show>

            <section
              class="plugin-detail-dialog__rich-content"
              aria-labelledby={`${titleId}-publisher-content`}
            >
              <div class="plugin-detail-dialog__section-heading">
                <h4 id={`${titleId}-publisher-content`}>Publisher content</h4>
                <UiTooltip label="Long descriptions, media galleries, links, dependencies, and version history must arrive through a validated Core projection. The Shell never injects registry HTML into its trusted document.">
                  {(tooltipId) => (
                    <button
                      class="system-icon-action plugin-detail-dialog__help"
                      type="button"
                      aria-label="About rich plugin content"
                      aria-describedby={tooltipId}
                    >
                      <InfoIcon />
                    </button>
                  )}
                </UiTooltip>
              </div>
              <p>
                Rich publisher media and links are not available from this Core
                projection yet. Lifecycle information remains authoritative.
              </p>
            </section>
          </div>

          <aside class="plugin-detail-dialog__sidebar" aria-label="Core plugin status">
            <section>
              <h4>Core lifecycle</h4>
              <dl class="plugin-detail-dialog__facts">
                <div><dt>Source</dt><dd>{booleanLabel(props.plugin.sourceDiscovered)}</dd></div>
                <div><dt>Installed</dt><dd>{booleanLabel(props.plugin.installed)}</dd></div>
                <div><dt>Enabled</dt><dd>{booleanLabel(props.plugin.enabled)}</dd></div>
                <div><dt>Activated</dt><dd>{booleanLabel(props.plugin.activated)}</dd></div>
                <div><dt>Runtime</dt><dd>{props.plugin.runtimeLoaded ? "Loaded" : "Not loaded"}</dd></div>
                <div><dt>Preflight</dt><dd>{props.plugin.preflightState ?? "not applicable"}</dd></div>
              </dl>
            </section>

            <Show when={props.plugin.preflightBlockers.length > 0}>
              <section>
                <h4>Preflight blockers</h4>
                <ul class="plugin-blockers">
                  <For each={props.plugin.preflightBlockers}>
                    {(blocker) => (
                      <li>
                        <strong>{blocker.code}</strong>
                        <span>{blocker.detail}</span>
                      </li>
                    )}
                  </For>
                </ul>
              </section>
            </Show>

            <details class="plugin-detail-dialog__technical">
              <summary>Technical details</summary>
              <dl class="plugin-detail-dialog__facts">
                <div><dt>Source release</dt><dd>{props.plugin.sourceVersion ?? "Unavailable"}</dd></div>
                <div><dt>Installed release</dt><dd>{props.plugin.lifecycleVersion ?? "Not installed"}</dd></div>
                <div><dt>Lifecycle state</dt><dd>{props.plugin.lifecycleState ?? "None"}</dd></div>
                <div><dt>Runtime result</dt><dd>{props.plugin.runtimeState ?? "Not loaded"}</dd></div>
              </dl>
              <Show when={props.plugin.runtimeDetail}>
                {(detail) => <p>{detail()}</p>}
              </Show>
              <Show when={props.plugin.sourceManifestDigest}>
                {(digest) => <code>{digest()}</code>}
              </Show>
            </details>
          </aside>
        </div>

        <footer class="plugin-detail-dialog__footer">
          <span>Lifecycle actions are validated and applied by Core.</span>
          <div>
            <For each={actions()}>
              {(operation) => (
                <button
                  class={`system-action${operation === "disable" ? " system-action--quiet" : ""}`}
                  type="button"
                  disabled={
                    !props.authorityAvailable ||
                    props.loading ||
                    props.busyPluginId !== undefined ||
                    !pluginLifecycleOperationAvailable(props.plugin, operation)
                  }
                  onClick={() => props.onAction(props.plugin, operation)}
                >
                  {props.busyPluginId === props.plugin.pluginId
                    ? "Working…"
                    : operation === "activate" &&
                        props.activationConfirmation === props.plugin.pluginId
                      ? "Confirm activation"
                      : lifecycleOperationLabel(operation, props.plugin)}
                </button>
              )}
            </For>
            <button
              class="system-action system-action--quiet"
              type="button"
              onClick={requestClose}
            >
              Close
            </button>
          </div>
        </footer>
      </div>
    </dialog>
  );
}

function booleanLabel(value: boolean | null): string {
  if (value === null) return "Unknown";
  return value ? "Yes" : "No";
}
