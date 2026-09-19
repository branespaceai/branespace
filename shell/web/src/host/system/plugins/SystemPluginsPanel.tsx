import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
} from "solid-js";

import { type PluginCatalogDetail, PluginDetailsDialog } from "./PluginDetailsDialog";
import {
  InfoIcon,
  PluginIcon,
  SystemError,
  lifecycleOperationLabel,
  pluginLifecycleActions,
  pluginLifecycleOperationAvailable,
  pluginSummary,
} from "./pluginLifecyclePresentation";
import type { PluginLifecycleOperation } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginRegistryOperations } from "../../../contracts/plugins/pluginRegistry";
import type {
  PluginInventory,
  PluginLifecycleProjection,
} from "../../../contracts/plugins/pluginSystem";
import { UiAlert, UiLoadingIndicator, UiPopoverMenu, UiTooltip } from "../../ui/UiPrimitives";
import {
  differingLocalSourceReleaseLabel,
  primaryPluginReleaseLabel,
} from "./pluginReleasePresentation";
import {
  checkInstalledPluginRegistryReleases,
  type PluginUpdateCheckResult,
} from "./pluginUpdateCheck";
import { PluginUpdateCheckPanel, pluginUpdateFindings } from "./PluginUpdateCheckPanel";

export { PluginIcon, lifecycleOperationLabel } from "./pluginLifecyclePresentation";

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
