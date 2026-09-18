import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  createUniqueId,
  onCleanup,
  onMount,
} from "solid-js";

import type {
  PluginLifecycleOperation,
} from "../../../contracts/plugins/pluginLifecycle";
import type {
  PluginInventory,
  PluginLifecycleProjection,
} from "../../../contracts/plugins/pluginSystem";
import type {
  PluginRegistryCatalogItem,
  PluginRegistryOperations,
  PluginRegistrySource,
} from "../../../contracts/plugins/pluginRegistry";
import {
  UiAlert,
  UiLoadingIndicator,
  UiPopoverMenu,
  UiTooltip,
} from "../../ui/UiPrimitives";
import {
  differingLocalSourceReleaseLabel,
  hasLocalPluginReleaseDifference,
  primaryPluginReleaseLabel,
} from "./pluginReleasePresentation";
import {
  checkInstalledPluginRegistryReleases,
  type PluginUpdateCheckResult,
} from "./pluginUpdateCheck";
import {
  PluginUpdateCheckPanel,
  pluginUpdateFindings,
} from "./PluginUpdateCheckPanel";

const PLUGIN_PAGE_SIZE = 48;
type PluginCatalogView = "all" | "installed" | "available";

interface SystemPluginsPanelProps {
  detailsRequest?: { readonly id: number; readonly pluginId: string };
  authorityAvailable: boolean;
  inventory: PluginInventory | undefined;
  error: string | undefined;
  loading: boolean;
  busyPluginId: string | undefined;
  lifecycleError: string | undefined;
  lifecycleStatus: string | undefined;
  runtimeVerificationRetryAvailable: boolean;
  lifecycleFeedbackPluginId: string | undefined;
  activationConfirmation: string | undefined;
  registryOperations?: PluginRegistryOperations;
  onAction(
    plugin: PluginLifecycleProjection,
    operation: PluginLifecycleOperation,
  ): void;
  onDismissLifecycleFeedback(pluginId: string): void;
  onRetryRuntimeVerification(): void;
}

interface PluginCatalogDetail {
  readonly item: PluginRegistryCatalogItem;
  readonly source: PluginRegistrySource;
}

export function SystemPluginsPanel(props: SystemPluginsPanelProps) {
  const [query, setQuery] = createSignal("");
  const [selectedView, setSelectedView] =
    createSignal<PluginCatalogView>();
  const [visibleLimit, setVisibleLimit] = createSignal(PLUGIN_PAGE_SIZE);
  const [selectedPluginId, setSelectedPluginId] = createSignal<string>();
  const [catalogDetail, setCatalogDetail] =
    createSignal<PluginCatalogDetail>();
  const [catalogDetailLoading, setCatalogDetailLoading] = createSignal(false);
  const [catalogDetailError, setCatalogDetailError] = createSignal<string>();
  const [updateCheck, setUpdateCheck] = createSignal<PluginUpdateCheckResult>();
  const [updateCheckLoading, setUpdateCheckLoading] = createSignal(false);
  const [updateCheckError, setUpdateCheckError] = createSignal<string>();
  const entries = createMemo(() => props.inventory?.entries ?? []);
  const selectedPlugin = createMemo(() =>
    entries().find((plugin) => plugin.pluginId === selectedPluginId()),
  );
  const selectedPluginOwnsLifecycleFeedback = createMemo(
    () =>
      props.lifecycleFeedbackPluginId !== undefined &&
      selectedPlugin()?.pluginId === props.lifecycleFeedbackPluginId,
  );
  const installedCount = createMemo(
    () => entries().filter((plugin) => plugin.installed === true).length,
  );
  const availableCount = createMemo(
    () =>
      entries().filter(
        (plugin) =>
          plugin.sourceDiscovered && plugin.installed === false,
      ).length,
  );
  const activeView = createMemo<PluginCatalogView>(
    () =>
      selectedView() ??
      (installedCount() > 0
        ? "installed"
        : availableCount() > 0
          ? "available"
          : "all"),
  );
  const viewPlugins = createMemo(() => {
    if (activeView() === "all") return entries();
    return entries().filter((plugin) =>
      activeView() === "installed"
        ? plugin.installed === true
        : plugin.sourceDiscovered && plugin.installed === false,
    );
  });
  const filteredPlugins = createMemo(() => {
    const normalized = query().trim().toLocaleLowerCase();
    if (normalized.length === 0) return viewPlugins();
    return viewPlugins().filter((plugin) =>
      [
        plugin.name,
        plugin.pluginId,
        plugin.version,
        plugin.lifecycleState,
        plugin.preflightState,
        plugin.runtimeState,
        pluginSummary(plugin),
      ]
        .filter((value): value is string => typeof value === "string")
        .some((value) => value.toLocaleLowerCase().includes(normalized)),
    );
  });
  const visiblePlugins = createMemo(() =>
    filteredPlugins().slice(0, visibleLimit()),
  );
  const updateFindings = createMemo(() =>
    pluginUpdateFindings(entries(), updateCheck()),
  );
  let detailController: AbortController | undefined;
  let detailSequence = 0;
  let detailFocusOrigin: HTMLElement | undefined;
  let updateController: AbortController | undefined;
  let updateSequence = 0;
  let checkedInventoryIdentity: string | undefined;
  let previousDetailsRequest: number | undefined;

  createEffect(() => {
    const request = props.detailsRequest;
    if (request === undefined || request.id === previousDetailsRequest) return;
    const plugin = entries().find((entry) => entry.pluginId === request.pluginId);
    if (plugin === undefined) return;
    previousDetailsRequest = request.id;
    openPluginDetails(plugin, document.activeElement instanceof HTMLElement ? document.activeElement : document.body);
  });

  onCleanup(() => {
    detailController?.abort();
    updateController?.abort();
  });

  createEffect(() => {
    if (
      selectedPluginId() !== undefined &&
      selectedPlugin() === undefined
    ) {
      closePluginDetails();
    }
  });

  createEffect(() => {
    const identity = installedInventoryIdentity(entries());
    if (
      checkedInventoryIdentity !== undefined &&
      checkedInventoryIdentity !== identity
    ) {
      updateController?.abort();
      updateController = undefined;
      updateSequence += 1;
      checkedInventoryIdentity = undefined;
      setUpdateCheck(undefined);
      setUpdateCheckLoading(false);
      setUpdateCheckError(undefined);
    }
  });

  function selectView(view: PluginCatalogView): void {
    setSelectedView(view);
    setVisibleLimit(PLUGIN_PAGE_SIZE);
  }

  function openPluginDetails(
    plugin: PluginLifecycleProjection,
    focusOrigin: HTMLElement,
  ): void {
    props.onDismissLifecycleFeedback(plugin.pluginId);
    detailFocusOrigin = focusOrigin;
    setSelectedPluginId(plugin.pluginId);
    void loadCatalogDetail(plugin.pluginId);
  }

  function closePluginDetails(): void {
    const pluginId = selectedPluginId();
    detailController?.abort();
    detailController = undefined;
    detailSequence += 1;
    setSelectedPluginId(undefined);
    setCatalogDetail(undefined);
    setCatalogDetailLoading(false);
    setCatalogDetailError(undefined);
    if (pluginId !== undefined) {
      props.onDismissLifecycleFeedback(pluginId);
    }
    const focusOrigin = detailFocusOrigin;
    detailFocusOrigin = undefined;
    queueMicrotask(() => {
      if (focusOrigin?.isConnected) focusOrigin.focus();
    });
  }

  async function loadCatalogDetail(pluginId: string): Promise<void> {
    detailController?.abort();
    detailController = undefined;
    const sequence = ++detailSequence;
    setCatalogDetail(undefined);
    setCatalogDetailError(undefined);
    const operations = props.registryOperations;
    if (operations === undefined) {
      setCatalogDetailLoading(false);
      return;
    }

    const controller = new AbortController();
    detailController = controller;
    setCatalogDetailLoading(true);
    let sourceFailed = false;
    try {
      const listing = await operations.listPluginRegistries({
        signal: controller.signal,
      });
      const sources = [...listing.sources]
        .filter(
          (source) => source.status === "active" && source.enabled === true,
        )
        .sort(
          (left, right) =>
            left.priority - right.priority ||
            left.sourceId.localeCompare(right.sourceId),
        );
      for (const source of sources) {
        try {
          const catalog = await operations.listPluginRegistryCatalog({
            sourceId: source.sourceId,
            page: 1,
            pageSize: 50,
            query: pluginId,
            signal: controller.signal,
          });
          const item = catalog.items.find(
            (candidate) => candidate.pluginId === pluginId,
          );
          if (item !== undefined) {
            if (sequence === detailSequence && !controller.signal.aborted) {
              setCatalogDetail({ item, source });
            }
            return;
          }
        } catch {
          if (controller.signal.aborted) return;
          sourceFailed = true;
        }
      }
      if (sourceFailed && sequence === detailSequence) {
        setCatalogDetailError(
          "Extended catalog information is temporarily unavailable. Core lifecycle information remains current.",
        );
      }
    } catch {
      if (!controller.signal.aborted && sequence === detailSequence) {
        setCatalogDetailError(
          "Extended catalog information is temporarily unavailable. Core lifecycle information remains current.",
        );
      }
    } finally {
      if (sequence === detailSequence) {
        setCatalogDetailLoading(false);
        if (detailController === controller) detailController = undefined;
      }
    }
  }

  async function checkForUpdates(): Promise<void> {
    const operations = props.registryOperations;
    if (
      operations === undefined ||
      updateCheckLoading() ||
      installedCount() === 0
    ) {
      return;
    }
    updateController?.abort();
    const controller = new AbortController();
    updateController = controller;
    const sequence = ++updateSequence;
    checkedInventoryIdentity = installedInventoryIdentity(entries());
    setUpdateCheck(undefined);
    setUpdateCheckError(undefined);
    setUpdateCheckLoading(true);
    try {
      const result = await checkInstalledPluginRegistryReleases({
        operations,
        plugins: entries(),
        signal: controller.signal,
      });
      if (sequence === updateSequence && !controller.signal.aborted) {
        setUpdateCheck(result);
      }
    } catch {
      if (sequence === updateSequence && !controller.signal.aborted) {
        checkedInventoryIdentity = undefined;
        setUpdateCheckError(
          "The registry update check is unavailable. No plugin files were downloaded and no lifecycle state changed.",
        );
      }
    } finally {
      if (sequence === updateSequence) {
        setUpdateCheckLoading(false);
        if (updateController === controller) updateController = undefined;
      }
    }
  }

  return (
    <>
      <Show when={!props.authorityAvailable}>
        <SystemError message="Command authority is unavailable. Plugin lifecycle controls remain disabled until the Shell is launched from Core." />
      </Show>
      <Show
        when={
          selectedPluginOwnsLifecycleFeedback()
            ? undefined
            : props.lifecycleError
        }
      >
        {(message) => <SystemError message={message()} />}
      </Show>
      <Show when={props.runtimeVerificationRetryAvailable}>
        <button
          class="system-action system-action--quiet"
          type="button"
          disabled={props.busyPluginId !== undefined}
          onClick={props.onRetryRuntimeVerification}
        >
          Retry runtime verification
        </button>
      </Show>
      <Show
        when={
          selectedPluginOwnsLifecycleFeedback()
            ? undefined
            : props.lifecycleStatus
        }
      >
        {(message) => (
          <UiAlert severity="success" role="status">
            {message()}
          </UiAlert>
        )}
      </Show>
      <Show when={props.error}>
        {(message) => <SystemError message={message()} />}
      </Show>
      <Show when={props.inventory?.lifecycleError}>
        {(message) => (
          <SystemError message={`Lifecycle projection: ${message()}`} />
        )}
      </Show>
      <Show when={props.inventory?.activationError}>
        {(message) => (
          <SystemError message={`Activation projection: ${message()}`} />
        )}
      </Show>
      <Show
        when={
          props.inventory !== undefined &&
          (props.inventory.sourceErrorCount > 0 ||
            props.inventory.sourceConflictCount > 0)
        }
      >
        <UiAlert severity="warning">
          Core reports {props.inventory?.sourceErrorCount ?? 0} source errors
          and {props.inventory?.sourceConflictCount ?? 0} source conflicts.
          Paths remain in Core diagnostics and are not copied into this view.
        </UiAlert>
      </Show>
      <Show when={props.inventory?.runtimeStarted === false}>
        <UiAlert severity="warning">
          The process-local plugin runtime has not started.
        </UiAlert>
      </Show>
      <Show when={props.loading}>
        <UiLoadingIndicator
          class="system-empty"
          label="Reading Core plugin projections…"
        />
      </Show>
      <Show
        when={(props.inventory?.entries.length ?? 0) > 0}
        fallback={
          <Show when={!props.loading && props.error === undefined}>
            <p class="system-empty">No plugin projections are available.</p>
          </Show>
        }
      >
        <div class="plugin-agenda-toolbar">
          <div
            class="plugin-filter-group"
            role="tablist"
            aria-label="Plugin catalog"
          >
            <button
              class="plugin-filter"
              type="button"
              role="tab"
              aria-selected={activeView() === "all"}
              aria-controls="plugin-catalog-results"
              onClick={() => selectView("all")}
            >
              All <span>{entries().length}</span>
            </button>
            <button
              class="plugin-filter"
              type="button"
              role="tab"
              aria-selected={activeView() === "installed"}
              aria-controls="plugin-catalog-results"
              onClick={() => selectView("installed")}
            >
              Installed <span>{installedCount()}</span>
            </button>
            <button
              class="plugin-filter"
              type="button"
              role="tab"
              aria-selected={activeView() === "available"}
              aria-controls="plugin-catalog-results"
              onClick={() => selectView("available")}
            >
              Available <span>{availableCount()}</span>
            </button>
          </div>
          <div class="system-search plugin-search" role="search">
            <label class="system-search__field">
              <span class="sr-only">
                Search {activeView()} plugins
              </span>
              <svg viewBox="0 0 20 20" aria-hidden="true">
                <circle cx="8.5" cy="8.5" r="5.5" />
                <path d="m12.7 12.7 4 4" />
              </svg>
              <input
                type="search"
                placeholder={`Search ${activeView()} plugins`}
                value={query()}
                onInput={(event) => {
                  setQuery(event.currentTarget.value);
                  setVisibleLimit(PLUGIN_PAGE_SIZE);
                }}
              />
            </label>
            <span class="system-search__count" aria-live="polite">
              {filteredPlugins().length === viewPlugins().length
                ? `${filteredPlugins().length} plugins`
                : `${filteredPlugins().length} of ${viewPlugins().length}`}
            </span>
          </div>
          <UiTooltip label={pluginUpdateCheckTooltip(props, installedCount())}>
            {(descriptionId) => (
              <button
                class="system-action system-action--quiet plugin-update-check__button"
                type="button"
                aria-describedby={descriptionId}
                disabled={
                  props.registryOperations === undefined ||
                  installedCount() === 0 ||
                  updateCheckLoading()
                }
                onClick={() => void checkForUpdates()}
              >
                {updateCheckLoading() ? "Checking…" : "Check for updates"}
              </button>
            )}
          </UiTooltip>
          <UiTooltip label="Installed shows plugins with a Branespace lifecycle record. Available shows plugins not currently installed from Branespace's configured source inventory. Source presence is distinct from installation, activation, and process-local runtime load. Activation stages the exact release. Installed Branespace reconnects automatically after a changed enable, disable, activation, or replacement command; source development runs may ask you to restart the development server.">
            {(descriptionId) => (
              <button
                class="system-icon-action plugin-help"
                type="button"
                aria-label="About plugin lifecycle"
                aria-describedby={descriptionId}
              >
                <InfoIcon />
              </button>
            )}
          </UiTooltip>
        </div>
        <Show when={updateCheckLoading()}>
          <UiLoadingIndicator
            class="plugin-update-check__loading"
            label="Checking enabled registries for installed plugin releases…"
          />
        </Show>
        <Show when={updateCheckError()}>
          {(message) => <SystemError message={message()} />}
        </Show>
        <Show when={updateCheck()} keyed>
          {(result) => (
            <PluginUpdateCheckPanel
              result={result}
              findings={updateFindings()}
              onReview={(plugin, origin) =>
                openPluginDetails(plugin, origin)
              }
            />
          )}
        </Show>
        <Show
          when={filteredPlugins().length > 0}
          fallback={
            <p class="system-empty">
              {query().trim().length > 0
                ? `No ${activeView()} plugins match “${query().trim()}”.`
                : `No ${activeView()} plugins are available.`}
            </p>
          }
        >
          <div
            id="plugin-catalog-results"
            class="plugin-grid"
            role="tabpanel"
            aria-label={`${activeView()} plugins`}
          >
            <For each={visiblePlugins()}>
              {(plugin) => {
                const summaryId = `plugin-summary-${domId(plugin.pluginId)}`;
                let detailsButton: HTMLButtonElement | undefined;
                return (
                <article class="plugin-card">
                  <header class="plugin-card__header">
                    <div class="plugin-card__identity">
                      <PluginIcon pluginId={plugin.pluginId} />
                      <div>
                        <h4>
                          <button
                            class="plugin-card__open"
                            type="button"
                            aria-label={`Open details for ${plugin.name}`}
                            aria-haspopup="dialog"
                            aria-describedby={summaryId}
                            ref={(element) => {
                              detailsButton = element;
                            }}
                            onClick={(event) =>
                              openPluginDetails(plugin, event.currentTarget)
                            }
                          >
                            {plugin.name}
                          </button>
                        </h4>
                        <code>{plugin.pluginId}</code>
                      </div>
                    </div>
                    <div class="plugin-card__tools">
                      <span class="plugin-card__releases">
                        <span class="plugin-version">
                          {primaryPluginReleaseLabel(plugin)}
                        </span>
                        <Show when={differingLocalSourceReleaseLabel(plugin)}>
                          {(label) => (
                            <span class="plugin-version plugin-version--difference">
                              {label()}
                            </span>
                          )}
                        </Show>
                      </span>
                      <UiPopoverMenu
                        class="plugin-card-menu"
                        panelClass="plugin-card-menu__panel"
                        label={`Actions and details for ${plugin.name}`}
                        tooltip="Plugin actions and details"
                      >
                        {(dismiss) => (
                          <>
                            <button
                              role="menuitem"
                              type="button"
                              onClick={(event) => {
                                dismiss();
                                openPluginDetails(
                                  plugin,
                                  detailsButton ?? event.currentTarget,
                                );
                              }}
                            >
                              Open details
                            </button>
                            <Show
                              when={pluginLifecycleActions(plugin).length > 0}
                            >
                              <div class="entity-card-menu__divider" />
                              <p class="entity-card-menu__heading">
                                Lifecycle Actions
                              </p>
                              <For each={pluginLifecycleActions(plugin)}>
                                {(operation) => (
                                  <button
                                    role="menuitem"
                                    type="button"
                                    disabled={
                                      !props.authorityAvailable ||
                                      props.loading ||
                                      props.busyPluginId !== undefined ||
                                      !pluginLifecycleOperationAvailable(
                                        plugin,
                                        operation,
                                      )
                                    }
                                    onClick={() => {
                                      dismiss();
                                      props.onAction(plugin, operation);
                                    }}
                                  >
                                    {props.busyPluginId === plugin.pluginId
                                      ? "Working…"
                                      : operation === "activate" &&
                                          props.activationConfirmation ===
                                            plugin.pluginId
                                        ? "Confirm activation"
                                        : lifecycleOperationLabel(
                                            operation,
                                            plugin,
                                          )}
                                  </button>
                                )}
                              </For>
                              <Show
                                when={
                                  plugin.preflightState !== "eligible" &&
                                  pluginLifecycleActions(plugin).includes(
                                    "activate",
                                  )
                                }
                              >
                                <p class="plugin-menu-note">
                                  Resolve Core preflight blockers before
                                  activation.
                                </p>
                              </Show>
                            </Show>
                          </>
                        )}
                      </UiPopoverMenu>
                    </div>
                  </header>
                  <div class="plugin-card__summary-tooltip">
                    <p id={summaryId} class="plugin-card__summary">
                      {pluginSummary(plugin)}
                    </p>
                  </div>
                  <Show
                    when={
                      props.activationConfirmation === plugin.pluginId &&
                      selectedPluginId() !== plugin.pluginId
                    }
                  >
                    <UiAlert severity="warning" role="status">
                      Activation may stage artifacts and run plugin migrations.
                      Open the plugin menu and select Confirm activation to
                      proceed; disconnecting is not rollback.
                    </UiAlert>
                  </Show>
                </article>
                );
              }}
            </For>
          </div>
          <Show when={visiblePlugins().length < filteredPlugins().length}>
            <div class="plugin-load-more">
              <button
                class="system-action system-action--quiet"
                type="button"
                onClick={() =>
                  setVisibleLimit((current) => current + PLUGIN_PAGE_SIZE)
                }
              >
                Show{" "}
                {Math.min(
                  PLUGIN_PAGE_SIZE,
                  filteredPlugins().length - visiblePlugins().length,
                )}{" "}
                more
              </button>
            </div>
          </Show>
        </Show>
      </Show>
      <Show when={selectedPlugin()}>
        {(plugin) => (
          <PluginDetailsDialog
            plugin={plugin()}
            catalogDetail={catalogDetail()}
            catalogLoading={catalogDetailLoading()}
            catalogError={catalogDetailError()}
            authorityAvailable={props.authorityAvailable}
            loading={props.loading}
            busyPluginId={props.busyPluginId}
            lifecycleError={
              props.lifecycleFeedbackPluginId === plugin().pluginId
                ? props.lifecycleError
                : undefined
            }
            lifecycleStatus={
              props.lifecycleFeedbackPluginId === plugin().pluginId
                ? props.lifecycleStatus
                : undefined
            }
            activationConfirmation={props.activationConfirmation}
            onAction={props.onAction}
            onClose={closePluginDetails}
          />
        )}
      </Show>
    </>
  );
}

export function PluginIcon(props: { pluginId: string }) {
  const kind = () => {
    if (props.pluginId.includes(".provider.")) return "provider";
    if (props.pluginId.includes(".core.")) return "core";
    if (props.pluginId.includes(".system.")) return "system";
    return "plugin";
  };
  return (
    <span class="plugin-icon" data-kind={kind()} aria-hidden="true">
      <svg viewBox="0 0 24 24">
        <Show
          when={kind() === "provider"}
          fallback={
            <Show
              when={kind() === "core"}
              fallback={
                <Show
                  when={kind() === "system"}
                  fallback={
                    <path d="M8 8.5V6a2 2 0 0 1 4 0v2.5h2.5a2 2 0 1 1 0 4H12V15a2 2 0 1 1-4 0v-2.5H5.5a2 2 0 1 1 0-4H8Z" />
                  }
                >
                  <>
                    <circle cx="12" cy="12" r="3.2" />
                    <path d="M12 3.5v2M12 18.5v2M3.5 12h2M18.5 12h2M6 6l1.4 1.4M16.6 16.6 18 18M18 6l-1.4 1.4M7.4 16.6 6 18" />
                  </>
                </Show>
              }
            >
              <>
                <path d="m12 3 7 4v8l-7 4-7-4V7l7-4Z" />
                <path d="m5 7 7 4 7-4M12 11v8" />
              </>
            </Show>
          }
        >
          <>
            <path d="M7.2 17.5h9.6a3.7 3.7 0 0 0 .5-7.4A5.5 5.5 0 0 0 6.8 8.7a4.5 4.5 0 0 0 .4 8.8Z" />
            <path d="M9 14h6" />
          </>
        </Show>
      </svg>
    </span>
  );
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

function PluginDetailsDialog(props: PluginDetailsDialogProps) {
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

function domId(value: string): string {
  return value.replace(/[^a-zA-Z0-9_-]/g, "-");
}

function installedInventoryIdentity(
  plugins: readonly PluginLifecycleProjection[],
): string {
  return plugins
    .filter((plugin) => plugin.installed === true)
    .map(
      (plugin) =>
        `${plugin.pluginId}\u0000${plugin.lifecycleVersion ?? ""}\u0000${plugin.lifecycleState ?? ""}\u0000${plugin.sourceVersion ?? ""}\u0000${plugin.sourceManifestDigest ?? ""}`,
    )
    .sort()
    .join("\u0001");
}

function pluginUpdateCheckTooltip(
  props: SystemPluginsPanelProps,
  installedPluginCount: number,
): string {
  if (props.registryOperations === undefined) {
    return "Registry authority is unavailable until the Shell is launched from Core.";
  }
  if (installedPluginCount === 0) {
    return "Install a plugin before checking registries for release differences.";
  }
  return "Ask Core to explicitly contact each enabled registry about installed plugin IDs. This does not run automatically, download packages, or change plugin state.";
}

function pluginSummary(plugin: PluginLifecycleProjection): string {
  if (hasLocalPluginReleaseDifference(plugin)) {
    return `Local source release ${plugin.sourceVersion} differs from installed release ${plugin.lifecycleVersion}. Review the exact replacement before applying it.`;
  }
  if (!plugin.sourceDiscovered && plugin.installed === true) {
    return "Installed release present; its configured source is unavailable.";
  }
  if (plugin.runtimeLoaded) {
    return "Installed, activated, and loaded in this Core process.";
  }
  if (plugin.activated) {
    return "Activated; Branespace must reconnect before the runtime is available.";
  }
  if (plugin.enabled === true) {
    return plugin.preflightState === "eligible"
      ? "Installed and enabled; eligible for activation."
      : "Installed and enabled; activation is blocked by Core preflight.";
  }
  if (plugin.installed === true) {
    return "Installed but disabled.";
  }
  if (plugin.sourceDiscovered) {
    return "Available from a configured plugin source; not installed.";
  }
  return "Not installed; no configured source is currently available.";
}

function booleanLabel(value: boolean | null): string {
  if (value === null) return "Unknown";
  return value ? "Yes" : "No";
}

function pluginLifecycleActions(
  plugin: PluginLifecycleProjection,
): readonly PluginLifecycleOperation[] {
  if (plugin.sourceDiscovered && plugin.installed === false) return ["install"];
  if (plugin.installed !== true) return [];
  if (hasLocalPluginReleaseDifference(plugin)) {
    return ["install"];
  }
  if (plugin.enabled === false) return ["enable"];
  if (plugin.enabled === true) {
    return plugin.activated ? ["disable"] : ["activate", "disable"];
  }
  return [];
}

function pluginLifecycleOperationAvailable(
  plugin: PluginLifecycleProjection,
  operation: PluginLifecycleOperation,
): boolean {
  return operation !== "activate" || plugin.preflightState === "eligible";
}

export function lifecycleOperationLabel(
  operation: PluginLifecycleOperation,
  plugin: PluginLifecycleProjection,
): string {
  if (
    operation === "install" &&
    hasLocalPluginReleaseDifference(plugin)
  ) {
    return "Replace release";
  }
  return operation[0]?.toUpperCase() + operation.slice(1);
}

function SystemError(props: { message: string }) {
  return (
    <UiAlert severity="error" role="alert">
      {props.message}
    </UiAlert>
  );
}

function InfoIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <circle cx="10" cy="10" r="7" />
      <path d="M10 9v4M10 6.5h.01" />
    </svg>
  );
}
