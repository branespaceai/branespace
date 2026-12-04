import { Badge, Button, DialogMenuTrigger, DialogWindow, DropdownMenu, Icon, SegmentedControl } from "@brane-uikit";
import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  on,
  onCleanup,
  untrack,
} from "solid-js";

import { type PluginCatalogDetail, type PluginContributions, PluginDetailsDialog } from "./PluginDetailsDialog";
import {
  InfoIcon,
  PluginCard,
  type PluginLifecycleNotice,
  PluginLifecycleStatus,
  PluginStatusLine,
  SystemError,
  comparePluginNames,
  lifecycleOperationLabel,
  pluginCardStatus,
  pluginLifecycleActions,
  pluginLifecycleOperationAvailable,
  pluginActivationLabel,
  pluginStatusChip,
} from "./pluginLifecyclePresentation";
import { moduleInventoryCurrent, moduleSettingsReady, schemaHasSettings } from "../../modules/DeclaredModuleHost";
import type { SkillOperations } from "../../../../contracts/agents/skills";
import type { PluginLifecycleOperation } from "../../../../contracts/plugins/pluginLifecycle";
import type { PluginRegistryOperations } from "../../../../contracts/plugins/pluginRegistry";
import type {
  ActivatedSettingsCatalog,
  ContractProfileCatalog,
  PluginInventory,
  PluginLifecycleProjection,
  PluginPreviewOperations,
} from "../../../../contracts/plugins/pluginSystem";
import { UiAlert, UiLoadingIndicator, UiTooltip } from "../../../ui/UiPrimitives";
import { pluginVersionLabel } from "./pluginReleasePresentation";
import {
  checkInstalledPluginRegistryReleases,
  compareRegistryRelease,
  type PluginUpdateCheckResult,
} from "./pluginUpdateCheck";
import { PluginUpdateCheckPanel, pluginUpdateBadgeLabel, pluginUpdateFindings } from "./PluginUpdateCheckPanel";
import { createPluginRegistryOffers, type PluginOffer } from "./pluginRegistryOffers";
import { RegistryOfferDetails } from "./RegistryOfferDetails";

export { PluginIcon, lifecycleOperationLabel } from "./pluginLifecyclePresentation";

/** The whole list renders at once; this bound only guards a very large plugin folder. */
const PLUGIN_PAGE_SIZE = 200;
type PluginCatalogView = "all" | "installed" | "available";

interface PluginGroup {
  readonly id: "release" | "attention" | "rest" | "shared";
  readonly label: string;
  readonly note?: string;
  readonly plugins: readonly PluginLifecycleProjection[];
}

/** A group's cards within the bound; its heading still counts the whole group. */
interface VisiblePluginGroup extends PluginGroup {
  readonly total: number;
}

const GROUP_ORDER: readonly PluginGroup["id"][] = ["release", "attention", "rest", "shared"];

interface SystemPluginsPanelProps {
  detailsRequest?: { readonly id: number; readonly pluginId: string };
  authorityAvailable: boolean;
  runtimeReconciliationPending?: boolean;
  inventory: PluginInventory | undefined;
  error: string | undefined;
  loading: boolean;
  busyPluginId: string | undefined;
  updateBatchRunning?: boolean;
  localUpdateCount?: number;
  onUpdateAll?: () => void;
  pendingUpdateSetup?: boolean;
  onResumeUpdateSetup?: () => void;
  onCheckAllSetup?: () => void;
  onReviewPluginUpdateSetup?: (pluginId: string) => void;
  lifecycleError: string | undefined;
  lifecycleStatus: PluginLifecycleNotice | undefined;
  runtimeVerificationRetryAvailable: boolean;
  lifecycleFeedbackPluginId: string | undefined;
  activationConfirmation: string | undefined;
  registryOperations?: PluginRegistryOperations;
  browseRequest?: number;
  onRegistryInstalled?: (pluginId: string) => void;
  active?: boolean;
  onManageRegistries?: () => void;
  previewOperations?: PluginPreviewOperations;
  /** What activated plugins add, for the details "Adds to Branespace" section. */
  settingsCatalog?: ActivatedSettingsCatalog;
  contractProfiles?: ContractProfileCatalog;
  skillOperations?: SkillOperations;
  onOpenModuleSettings?: (pluginId: string) => void;
  onOpenConnections?: () => void;
  onOpenContracts?: () => void;
  onOpenSkills?: () => void;
  onAction(
    plugin: PluginLifecycleProjection,
    operation: PluginLifecycleOperation,
  ): void;
  onDismissLifecycleFeedback(pluginId: string): void;
  onRetryRuntimeVerification(): void;
}

export function SystemPluginsPanel(props: SystemPluginsPanelProps) {
  const lifecycleControlsDisabled = () => !props.authorityAvailable || props.runtimeReconciliationPending === true;
  const [query, setQuery] = createSignal("");
  const [selectedView, setSelectedView] =
    createSignal<PluginCatalogView>();
  const [visibleLimit, setVisibleLimit] = createSignal(PLUGIN_PAGE_SIZE);
  const [uninstallTarget, setUninstallTarget] = createSignal<PluginLifecycleProjection>();
  const [selectedPluginId, setSelectedPluginId] = createSignal<string>();
  const [catalogDetail, setCatalogDetail] =
    createSignal<PluginCatalogDetail>();
  const [catalogDetailLoading, setCatalogDetailLoading] = createSignal(false);
  const [catalogDetailError, setCatalogDetailError] = createSignal<string>();
  const [updateCheck, setUpdateCheck] = createSignal<PluginUpdateCheckResult>();
  const [updateCheckLoading, setUpdateCheckLoading] = createSignal(false);
  const [updateCheckError, setUpdateCheckError] = createSignal<string>();
  const entries = createMemo(() => props.inventory?.entries ?? []);
  const registry = createPluginRegistryOffers(() => props.registryOperations);
  const [selectedOffer, setSelectedOffer] = createSignal<PluginOffer>();
  function reviewableOffer(plugin: PluginLifecycleProjection): PluginOffer | undefined {
    if (plugin.sourceOnly) return;
    const releases = registry.offers().get(plugin.pluginId)?.releases
      ?? updateFinding(plugin.pluginId)?.claims.map(({ source, item }) => ({ source, item }));
    return releases?.length ? { pluginId: plugin.pluginId, releases } : undefined;
  }
  function canAcquire(id: string, detail: PluginCatalogDetail): boolean {
    if (!knownInventory() || lifecycleControlsDisabled() || props.loading || props.busyPluginId || props.updateBatchRunning) return false;
    const plugin = localById().get(id);
    if (!plugin) return true;
    if (plugin.sourceOnly || plugin.installed === null) return false;
    return !plugin.installed || (!!plugin.lifecycleVersion && compareRegistryRelease(plugin.lifecycleVersion, detail.item.currentVersion) === "higher");
  }
  const knownInventory = () => props.inventory !== undefined && !props.error && !props.inventory.lifecycleError;
  const localById = createMemo(() => new Map(entries().map(plugin => [plugin.pluginId, plugin])));
  const registryRows = createMemo(() => [...registry.offers().values()].filter(offer => {
    const local = localById().get(offer.pluginId);
    return !local || (local.installed === false && !local.sourceDiscovered && !local.sourceOnly);
  }).sort((a, b) => a.releases[0].item.displayName.localeCompare(b.releases[0].item.displayName) || a.pluginId.localeCompare(b.pluginId)));
  const registryRowIds = createMemo(() => new Set(registryRows().map(row => row.pluginId)));
  const localRows = createMemo(() => entries().filter(plugin => !registryRowIds().has(plugin.pluginId)));
  const allCount = () => localRows().length + registryRows().length;
  const incompleteCatalog = () => registry.loading() || registry.listFailed() || registry.sources().some(row => row.failed || row.nextPage);
  let lastBrowse = 0;
  createEffect(on(() => [props.browseRequest, props.active] as const, ([requested, active]) => {
    if (active === false) {
      registry.clear();
      setSelectedOffer(undefined);
    } else if (requested && requested !== lastBrowse) {
      lastBrowse = requested;
      void registry.load();
    }
  }));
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
  // Shared contract packages need no installation, so Available lists only what can be installed.
  const installable = (plugin: PluginLifecycleProjection) =>
    plugin.sourceDiscovered && plugin.installed === false && !plugin.sourceOnly;
  const availableCount = createMemo(() => entries().filter(installable).length + (knownInventory() ? registryRows().length : 0));
  const activeView = createMemo<PluginCatalogView>(
    () =>
      selectedView() ??
      (props.browseRequest && props.registryOperations ? "all" : installedCount() > 0
        ? "installed"
        : availableCount() > 0
          ? "available"
          : "all"),
  );
  const viewPlugins = createMemo(() => {
    if (activeView() === "all") return localRows();
    return localRows().filter((plugin) =>
      activeView() === "installed" ? plugin.installed === true : installable(plugin),
    );
  });
  const normalizedQuery = createMemo(() => query().trim().toLocaleLowerCase());
  const viewOffers = createMemo(() => activeView() === "installed" || (activeView() === "available" && !knownInventory()) ? [] : registryRows());
  const matchesOffer = (offer: PluginOffer | undefined, query: string) => offer?.releases.some(({ item, source }) =>
    [item.displayName, item.pluginId, item.summary, item.currentVersion, source.displayName, ...item.categories]
      .some(value => value.toLocaleLowerCase().includes(query))) ?? false;
  const filteredOffers = createMemo(() => viewOffers().filter(offer => matchesOffer(offer, normalizedQuery())));
  const visibleOffers = () => filteredOffers().slice(0, Math.max(0, visibleLimit() - visiblePlugins().length));
  const matchCount = () => filteredPlugins().length + filteredOffers().length;
  const matchesQuery = (plugin: PluginLifecycleProjection, normalized: string) =>
    [
      plugin.name,
      plugin.pluginId,
      plugin.version,
      plugin.summary,
      plugin.description,
      pluginCardStatus(plugin, props.inventory)?.label,
      plugin.lifecycleState,
      plugin.preflightState,
      plugin.runtimeState,
      pluginActivationLabel(plugin, props.inventory),
    ]
      .filter((value): value is string => typeof value === "string")
      .some((value) => value.toLocaleLowerCase().includes(normalized));
  const filteredPlugins = createMemo(() => {
    const normalized = normalizedQuery();
    if (normalized.length === 0) return viewPlugins();
    return viewPlugins().filter(plugin => matchesQuery(plugin, normalized) || matchesOffer(registry.offers().get(plugin.pluginId), normalized));
  });
  /** Shared contract packages that match while Available leaves them out. */
  const hiddenSharedMatches = createMemo(() =>
    activeView() !== "available" || normalizedQuery().length === 0 ? 0
      : entries().filter((plugin) => plugin.sourceOnly && plugin.sourceDiscovered && plugin.installed === false
        && matchesQuery(plugin, normalizedQuery())).length,
  );
  /** Group order, then A to Z: the order cards render in and details step through. */
  const groupedPlugins = createMemo(() =>
    groupPlugins([...filteredPlugins()].sort(comparePluginNames), props.inventory));
  const visiblePlugins = createMemo(() =>
    groupedPlugins().flatMap((group) => group.plugins).slice(0, visibleLimit()));
  const visibleGroups = createMemo<readonly VisiblePluginGroup[]>(() => {
    let remaining = visibleLimit();
    return groupedPlugins().map((group) => {
      const shown = group.plugins.slice(0, Math.max(0, remaining));
      remaining -= shown.length;
      return { ...group, total: group.plugins.length, plugins: shown };
    }).filter((group) => group.plugins.length > 0);
  });
  /** Entries Core could not place as installed or not; Installed and Available cannot list them. */
  const unknownInstallCount = createMemo(() => entries().filter((plugin) => plugin.installed === null).length);
  const searchCount = () => `${matchCount()} of ${viewPlugins().length + viewOffers().length}`;
  /** An empty filter's message; it never states what Core could not report. */
  const emptyMessage = () => {
    const unknown = activeView() === "all" ? 0 : unknownInstallCount();
    const unreported = unknown === 0 ? undefined
      : `Core could not report whether ${unknown === 1 ? "1 plugin is" : `${unknown} plugins are`} installed. All lists ${unknown === 1 ? "it" : "them"}.`;
    if (normalizedQuery().length > 0) {
      return [`No ${activeView()} plugins match “${query().trim()}”.`, unreported].filter(Boolean).join(" ");
    }
    if (unreported !== undefined) return unreported;
    if (activeView() === "available" && registry.sources().length && !incompleteCatalog()) return "No more plugins are available from these sources.";
    if (activeView() !== "available") return `No ${activeView()} plugins yet.`;
    const unreadSources = (props.inventory?.sourceErrorCount ?? 0) + (props.inventory?.sourceConflictCount ?? 0);
    return unreadSources > 0 ? "Nothing else can be installed from the local sources Core could read."
      : "Everything your local sources offer is installed.";
  };
  const [pluginSkills, setPluginSkills] = createSignal<readonly string[] | "unavailable">();
  const contributions = createMemo<PluginContributions | undefined>(() => {
    const plugin = selectedPlugin();
    if (plugin === undefined || !plugin.activated) return undefined;
    const id = plugin.pluginId;
    const catalog = props.settingsCatalog;
    return {
      // Only where System > Modules can open them: a current inventory and a loaded plugin whose schema has fields.
      settings: catalog !== undefined && catalog.lifecycleError === null && catalog.activationError === null
        && moduleInventoryCurrent(props.inventory, props.error) && moduleSettingsReady(plugin)
        && catalog.schemas.some((schema) => schema.pluginId === id && schemaHasSettings(schema.schema)),
      connectionTypes: (props.settingsCatalog?.connectionTypes ?? [])
        .filter((type) => type.pluginId === id).map((type) => type.displayName),
      contracts: new Set((props.contractProfiles?.profiles ?? [])
        .filter((profile) => profile.stewardPluginId === id).map((profile) => profile.capabilityName)).size,
      skills: pluginSkills(),
    };
  });
  const neighbour = (offset: number) => {
    const list = visiblePlugins();
    const index = list.findIndex((plugin) => plugin.pluginId === selectedPluginId());
    return index < 0 ? undefined : list[index + offset];
  };
  const updateFindings = createMemo(() =>
    pluginUpdateFindings(entries(), updateCheck()),
  );
  const updateFinding = (pluginId: string) => updateFindings().find((finding) => finding.plugin.pluginId === pluginId);
  let detailController: AbortController | undefined;
  let skillsController: AbortController | undefined;
  let detailSequence = 0;
  let detailFocusOrigin: HTMLElement | undefined;
  let uninstallOrigin: HTMLElement | undefined;
  let toolbarElement: HTMLDivElement | undefined;
  let searchInput: HTMLInputElement | undefined;
  let catalogElement: HTMLElement | undefined;
  /** The plugin whose card or control opened details; stepping keeps it. */
  let detailOriginPluginId: string | undefined;
  const [menuOwner, setMenuOwner] = createSignal<HTMLElement>();
  const [optionsOpen, setOptionsOpen] = createSignal(false);
  const [stepAnnouncement, setStepAnnouncement] = createSignal("");
  /** What to do once the details window has closed and handed focus back. */
  let afterDetailsClosed: (() => void) | undefined;
  // The options menu portals into the Settings dialog, like card menus, so it stays in its focus scope.
  // Settings keeps this content while closed and reopens it in a new window, so look it up on each open.
  function changeOptionsOpen(open: boolean): void {
    if (open) setMenuOwner(toolbarElement?.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]') ?? document.body);
    setOptionsOpen(open);
  }

  /** The control that opened details, or its card's replacement after a refresh rebuilt the cards. */
  function liveFocusOrigin(origin: HTMLElement | undefined, pluginId: string | undefined): HTMLElement | undefined {
    if (origin?.isConnected) return origin;
    return [...(catalogElement?.querySelectorAll<HTMLElement>(".plugin-card__open") ?? [])]
      .find((button) => button.dataset.pluginId === pluginId);
  }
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
    skillsController?.abort();
    updateController?.abort();
  });

  // The toolbar leaves with the last entry; its menu must not reopen by itself when entries return.
  createEffect(() => {
    if ((props.inventory?.entries.length ?? 0) === 0) setOptionsOpen(false);
  });

  createEffect(() => {
    if (
      selectedPluginId() !== undefined &&
      selectedPlugin() === undefined
    ) {
      closePluginDetails();
    }
  });

  // Skills follow the open plugin's activated release, including one activated while details are open.
  // The memo compares the key's value, so a refresh of the same release does not read them again.
  const skillsKey = createMemo(() => {
    const plugin = selectedPlugin();
    return plugin === undefined ? undefined
      : JSON.stringify([plugin.pluginId, plugin.activated, plugin.lifecycleVersion, plugin.sourceManifestDigest]);
  });
  createEffect(on(skillsKey, () => untrack(() => loadPluginSkills(selectedPlugin()))));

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

  function requestAction(plugin: PluginLifecycleProjection, operation: PluginLifecycleOperation, origin?: HTMLElement): void {
    if (operation === "uninstall") {
      uninstallOrigin = origin ?? (document.activeElement instanceof HTMLElement ? document.activeElement : undefined);
      setUninstallTarget(plugin);
    } else {
      props.onAction(plugin, operation);
    }
  }

  function selectView(view: PluginCatalogView): void {
    setSelectedView(view);
    setVisibleLimit(PLUGIN_PAGE_SIZE);
  }

  function openPluginDetails(
    plugin: PluginLifecycleProjection,
    focusOrigin: HTMLElement,
    originPluginId = plugin.pluginId,
  ): void {
    props.onDismissLifecycleFeedback(plugin.pluginId);
    detailFocusOrigin = focusOrigin;
    detailOriginPluginId = originPluginId;
    setStepAnnouncement("");
    setSelectedPluginId(plugin.pluginId);
    void loadCatalogDetail(plugin.pluginId);
  }

  /** Steps details through the visible order; focus still returns to the card that opened them. */
  function stepPluginDetails(offset: number): void {
    const target = neighbour(offset);
    const current = selectedPluginId();
    if (target === undefined || props.busyPluginId !== undefined) return;
    // Like closing, stepping away leaves no message from the previous plugin behind the window.
    if (current !== undefined) props.onDismissLifecycleFeedback(current);
    openPluginDetails(target, detailFocusOrigin ?? document.body, detailOriginPluginId);
    setStepAnnouncement(`${target.name}, ${pluginStatusChip(target, props.inventory).label}`);
  }

  /** Skills an activated plugin declares; a failed read says so rather than showing none. */
  function loadPluginSkills(plugin: PluginLifecycleProjection | undefined): void {
    skillsController?.abort();
    skillsController = undefined;
    setPluginSkills(undefined);
    const operations = props.skillOperations;
    if (plugin === undefined || operations === undefined || !plugin.activated) return;
    const controller = (skillsController = new AbortController());
    operations.list(controller.signal).then(
      (skills) => {
        if (skillsController === controller) {
          setPluginSkills(skills.filter((skill) => skill.plugin_id === plugin.pluginId).map((skill) => skill.name));
        }
      },
      () => { if (skillsController === controller && !controller.signal.aborted) setPluginSkills("unavailable"); },
    );
  }

  /**
   * Leaves details for another part of Settings once their window has closed and released focus, so the
   * destination keeps it. A window that returns focus, such as module settings, gets the card first.
   */
  function leaveDetails(go: ((pluginId: string) => void) | undefined, returnFocus = false): (() => void) | undefined {
    return go && (() => {
      const pluginId = selectedPluginId();
      if (pluginId === undefined) return;
      const origin = detailFocusOrigin;
      const originPluginId = detailOriginPluginId;
      closePluginDetails(() => {
        if (returnFocus) liveFocusOrigin(origin, originPluginId)?.focus();
        go(pluginId);
      });
    });
  }

  /** The details window has closed: navigate if asked, otherwise return focus to the card. */
  function detailsClosed(): void {
    const next = afterDetailsClosed;
    afterDetailsClosed = undefined;
    next?.();
  }

  function closePluginDetails(then?: () => void): void {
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
    const originPluginId = detailOriginPluginId;
    detailFocusOrigin = undefined;
    detailOriginPluginId = undefined;
    setStepAnnouncement("");
    afterDetailsClosed = then ?? (() => liveFocusOrigin(focusOrigin, originPluginId)?.focus());
  }

  async function loadCatalogDetail(pluginId: string): Promise<void> {
    detailController?.abort();
    detailController = undefined;
    const sequence = ++detailSequence;
    setCatalogDetail(undefined);
    setCatalogDetailError(undefined);
    const releases = registry.offers().get(pluginId)?.releases;
    if (releases || (props.browseRequest && !incompleteCatalog() && registry.sources().length)) {
      if (releases?.length === 1) setCatalogDetail(releases[0]);
      setCatalogDetailLoading(false);
      return;
    }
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
      <Show when={!props.authorityAvailable && !props.runtimeReconciliationPending}>
        <SystemError message="Open the Shell from Branespace Core to manage plugins." />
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
        <Button variant="quiet"
          class="system-action system-action--quiet"
          type="button"
          disabled={props.busyPluginId !== undefined}
          onClick={props.onRetryRuntimeVerification}
        >
          Retry runtime verification
        </Button>
      </Show>
      <Show
        when={
          selectedPluginOwnsLifecycleFeedback()
            ? undefined
            : props.lifecycleStatus
        }
      >
        {(notice) => <PluginLifecycleStatus notice={notice()} />}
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
      <Show when={registry.loading()}><UiLoadingIndicator label="Reading plugins from enabled registries…" variant="linear" /></Show>
      <Show when={registry.listFailed() || registry.sources().some(row => row.failed)}>
        <UiAlert severity="warning" title="Some plugin listings are unavailable">
          {registry.listFailed() ? "Core could not list your registries." : registry.sources().filter(row => row.failed).map(row => row.source.displayName).join(", ")} Counts cover the sources that responded.
          <Button variant="quiet" disabled={registry.loading()} onClick={() => void registry.load()}>Retry registry listings</Button>
        </UiAlert>
      </Show>
      <Show when={props.browseRequest && props.active !== false && props.registryOperations && !registry.loading() &&
          !registry.listFailed() && !registry.sources().length && props.onManageRegistries}>
        <p>Enable a registry to see more plugins. <Button variant="quiet" onClick={() => props.onManageRegistries?.()}>Manage registries</Button></p>
      </Show>
      <Show when={registry.sources().some(row => row.nextPage)}>
        <Button variant="quiet" disabled={registry.loading()} onClick={() => void registry.load(true)}>Load more registry plugins</Button>
      </Show>
      <Show when={allCount() > 0 || props.browseRequest}>
        <div class="plugin-agenda-toolbar" ref={(element) => { toolbarElement = element; }}>
          <SegmentedControl class="br-segmented plugin-filter-group" value={activeView()} orientation="horizontal"
            aria-label="Plugin filters" onChange={(value) => {
              if (value === "all" || value === "installed" || value === "available") selectView(value);
            }}>
            <For each={["all", "installed", "available"] as const}>{(value) =>
              <SegmentedControl.Item class="br-segmented__item" value={value}>
                <SegmentedControl.ItemInput />
                <SegmentedControl.ItemLabel class="br-segmented__label">
                  {value === "all" ? "All" : value === "installed" ? "Installed" : "Available"}{" "}
                  <span class="br-tab-count">{value === "all" ? allCount() : value === "installed" ? installedCount() : availableCount()}{value !== "installed" && incompleteCatalog() ? "+" : ""}</span>
                </SegmentedControl.ItemLabel>
              </SegmentedControl.Item>
            }</For>
            <SegmentedControl.Indicator class="br-segmented__indicator" />
          </SegmentedControl>
          <div class="system-search plugin-search" role="search">
            <label class="system-search__field">
              <span class="sr-only">
                Search {activeView()} plugins
              </span>
              <svg viewBox="0 0 20 20" aria-hidden="true">
                <circle cx="8.5" cy="8.5" r="5.5" />
                <path d="m12.7 12.7 4 4" />
              </svg>
              <input class="br-input" ref={(element) => { searchInput = element; }}
                type="search"
                placeholder={`Search ${activeView()} plugins`}
                value={query()}
                onInput={(event) => {
                  setQuery(event.currentTarget.value);
                  setVisibleLimit(PLUGIN_PAGE_SIZE);
                }}
              />
            </label>
            {/* The filter already counts the list; the count shows only while a search narrows it. */}
            <Show when={normalizedQuery().length > 0}>
              <span class="system-search__count" aria-hidden="true">{searchCount()}</span>
            </Show>
            {/* Mounted from the start, so a screen reader hears the first count too. */}
            <span class="br-sr-only plugin-search__announcement" aria-live="polite">
              {normalizedQuery().length > 0 ? `${searchCount()} plugins match` : ""}
            </span>
          </div>
          <Show when={props.onUpdateAll && (props.localUpdateCount ?? 0) > 0}>
            <Button variant="primary" type="button" disabled={lifecycleControlsDisabled() || props.loading
              || props.error !== undefined || props.busyPluginId !== undefined || props.updateBatchRunning}
              onClick={props.onUpdateAll}>Update all ({props.localUpdateCount})</Button>
          </Show>
          <Show when={props.pendingUpdateSetup && props.onResumeUpdateSetup}>
            <Button variant="quiet" type="button" disabled={lifecycleControlsDisabled() || props.updateBatchRunning
              || props.busyPluginId !== undefined} onClick={props.onResumeUpdateSetup}>Resume update setup</Button>
          </Show>
          <div class="plugin-toolbar-pair">
            <DropdownMenu open={optionsOpen()} onOpenChange={changeOptionsOpen} modal={false}
              placement="bottom-end" gutter={6} fitViewport>
              <DialogMenuTrigger variant="quiet" type="button" class="br-icon-button"
                aria-label="Plugin options"><Icon name="more" /></DialogMenuTrigger>
              <DropdownMenu.Portal mount={menuOwner()}>
                <DropdownMenu.Content class="br-popup br-menu plugin-options-menu" aria-label="Plugin options">
                  <DropdownMenu.Item class="br-menu-item" disabled={props.registryOperations === undefined
                    || installedCount() === 0 || updateCheckLoading()} onSelect={() => void checkForUpdates()}>
                    <div>
                      <DropdownMenu.ItemLabel>{updateCheckLoading() ? "Checking…" : "Check for updates"}</DropdownMenu.ItemLabel>
                      <DropdownMenu.ItemDescription class="plugin-options-menu__description">
                        {pluginUpdateCheckTooltip(props, installedCount())}
                      </DropdownMenu.ItemDescription>
                    </div>
                  </DropdownMenu.Item>
                  <Show when={props.onCheckAllSetup}>
                    <DropdownMenu.Item class="br-menu-item" disabled={lifecycleControlsDisabled() || props.updateBatchRunning
                      || props.busyPluginId !== undefined} onSelect={() => props.onCheckAllSetup?.()}>
                      <div>
                        <DropdownMenu.ItemLabel>Check all setup</DropdownMenu.ItemLabel>
                        <DropdownMenu.ItemDescription class="plugin-options-menu__description">
                          Review saved settings, connections and profiles after plugin changes.
                        </DropdownMenu.ItemDescription>
                      </div>
                    </DropdownMenu.Item>
                  </Show>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu>
            <UiTooltip label="All counts each ID once across this device and its enabled registries, including shared contracts. Installed uses this device’s installation records. Available shows uninstalled plugins. Enable and activate a plugin to use it. Plugin changes may require Branespace to reconnect or restart. Follow the instructions shown after each change.">
              {(descriptionId) => (
                <Button variant="quiet"
                  class="br-icon-button plugin-help"
                  type="button"
                  aria-label="About plugin lifecycle"
                  aria-describedby={descriptionId}
                >
                  <InfoIcon />
                </Button>
              )}
            </UiTooltip>
          </div>
        </div>
      </Show>
      <Show when={allCount() > 0} fallback={
        <Show when={!props.loading && !registry.loading() && props.error === undefined}>
          <p class="system-empty">No plugin projections are available.</p>
        </Show>
      }>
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
          when={matchCount() > 0}
          fallback={
            <p class="system-empty">{emptyMessage()}</p>
          }
        >
          <div id="plugin-catalog-results" class="plugin-catalog" role="region" aria-label={`${activeView()} plugins`}
            ref={(element) => { catalogElement = element; }}>
            {/* Fixed sections keep each card mounted while searching; only cards that leave are removed. */}
            <For each={GROUP_ORDER}>{(id) => <>
              <Show when={id === "shared" && visibleOffers().length > 0}>
                <section class="plugin-group" aria-label="Published plugins">
                  <h3 class="plugin-group__heading">From your registries <span class="plugin-group__count">{filteredOffers().length}</span></h3>
                  <div class="plugin-grid"><For each={visibleOffers()}>{offer => {
                    const first = offer.releases[0];
                    return <PluginCard pluginId={offer.pluginId} name={offer.releases.every(row => row.item.displayName === first.item.displayName) ? first.item.displayName : offer.pluginId}
                      summary={offer.releases.length === 1 ? first.item.summary : "Choose a registry to review its release."}
                      release={<span class="plugin-version">{offer.releases.length === 1 ? "v" + first.item.currentVersion + " · " + first.source.displayName : offer.releases.length + " registry sources"}</span>}
                      onOpen={origin => { origin.focus(); setSelectedOffer(offer); }}
                      status={<Button class="plugin-card__action" variant="secondary" size="small" type="button"
                        aria-label={offer.releases.length > 1 ? "Choose source for " + offer.pluginId : "Review install for " + first.item.displayName}
                        onClick={event => {
                        event.currentTarget.focus(); setSelectedOffer(offer);
                      }}>{offer.releases.length > 1 ? "Choose source" : "Review install"}</Button>} />;
                  }}</For></div>
                </section>
              </Show>
              <Show when={visibleGroups().find((group) => group.id === id)}>{(group) =>
              <section class="plugin-group" aria-label={`${groupLabel(group(), visibleGroups())} (${group().total})`}>
                <Show when={id !== "rest" || visibleGroups().length > 1}>
                  <h3 class="plugin-group__heading">
                    {groupLabel(group(), visibleGroups())} <span class="plugin-group__count">{group().total}</span>
                  </h3>
                  <Show when={group().note}>{(note) => <p class="plugin-group__note">{note()}</p>}</Show>
                </Show>
                <div class="plugin-grid">
                  <For each={group().plugins}>{(plugin) => {
                    const status = () => pluginCardStatus(plugin, props.inventory);
                    const lifecycleUnavailable = () => lifecycleControlsDisabled() || props.loading || props.error !== undefined
                      || props.busyPluginId !== undefined || props.updateBatchRunning === true;
                    return <PluginCard pluginId={plugin.pluginId} name={plugin.name} summary={plugin.summary ?? ""}
                      release={<>
                        <span class="plugin-version">{pluginVersionLabel(plugin, activeView() === "all")}</span>
                        <Show when={pluginUpdateBadgeLabel(updateFinding(plugin.pluginId))}>{(label) =>
                          <Badge class="br-badge" data-tone={updateFinding(plugin.pluginId)?.conflict ? "danger" : "accent"}>{label()}</Badge>
                        }</Show>
                      </>}
                      status={status() ? <PluginStatusLine status={status()!} subject={plugin.name}
                        actionLabel={inlineActionLabel(plugin, status()!.action, props)}
                        actionDisabled={status()!.action !== "install"
                          && (lifecycleUnavailable() || !pluginLifecycleOperationAvailable(plugin, status()!.action!))}
                        onAction={(origin) => status()!.action === "install"
                          ? openPluginDetails(plugin, origin) : props.onAction(plugin, status()!.action!)} /> : undefined}
                      onOpen={(origin) => openPluginDetails(plugin, origin)}
                      actions={[...pluginLifecycleActions(plugin).map((operation) => ({
                        label: props.busyPluginId === plugin.pluginId ? "Working…"
                          : operation === "activate" && props.activationConfirmation === plugin.pluginId
                            ? (plugin.activated ? "Confirm reload" : "Confirm activation") : lifecycleOperationLabel(operation, plugin),
                        disabled: lifecycleUnavailable() || !pluginLifecycleOperationAvailable(plugin, operation),
                        onSelect: (origin: HTMLButtonElement) => requestAction(plugin, operation, origin),
                      })), ...(plugin.installed === true && plugin.activated === true && props.onReviewPluginUpdateSetup ? [{
                        label: "Review update setup",
                        disabled: lifecycleUnavailable(),
                        onSelect: () => props.onReviewPluginUpdateSetup?.(plugin.pluginId),
                      }] : [])]}
                      actionNote={plugin.preflightState !== "eligible" && pluginLifecycleActions(plugin).includes("activate")
                        ? "Activation needs attention. Open details for the reason and next steps." : undefined}>
                      <Show when={props.activationConfirmation === plugin.pluginId && selectedPluginId() !== plugin.pluginId}>
                        <UiAlert severity="warning" role="status">
                          {plugin.activated
                            ? "Select Confirm reload to request this exact activated release. Active work must finish before Core can reload."
                            : "Activation may stage artifacts and run plugin migrations. Select Confirm activation to proceed; disconnecting is not rollback."}
                        </UiAlert>
                      </Show>
                    </PluginCard>;
                  }}</For>
                </div>
              </section>
              }</Show>
            </>}</For>
          </div>
          <Show when={visiblePlugins().length + visibleOffers().length < matchCount()}>
            <div class="plugin-load-more">
              <Button variant="quiet"
                class="system-action system-action--quiet"
                type="button"
                onClick={() =>
                  setVisibleLimit((current) => current + PLUGIN_PAGE_SIZE)
                }
              >
                Show{" "}
                {Math.min(
                  PLUGIN_PAGE_SIZE,
                  matchCount() - visiblePlugins().length - visibleOffers().length,
                )}{" "}
                more
              </Button>
            </div>
          </Show>
        </Show>
        <Show when={hiddenSharedMatches() > 0}>
          <p class="plugin-shared-hint">
            {hiddenSharedMatches() === 1 ? "1 shared contract package also matches." : `${hiddenSharedMatches()} shared contract packages also match.`}{" "}
            <Button variant="quiet" type="button" class="plugin-shared-hint__action"
              onClick={() => { selectView("all"); searchInput?.focus(); }}>Show in All</Button>
          </p>
        </Show>
      </Show>
      <Show when={selectedOffer()} keyed>{offer => <Show when={props.registryOperations}>{operations =>
        <RegistryOfferDetails offer={offer} operations={operations()} canInstall={detail => canAcquire(offer.pluginId, detail)}
          onInstalled={id => props.onRegistryInstalled?.(id)} onClose={() => setSelectedOffer(undefined)} />
      }</Show>}</Show>
      <Show keyed when={uninstallTarget()}>{target =>
        <DialogWindow role="alertdialog" size="small" title={`Uninstall ${target.name}?`}
          onCloseAutoFocus={() => (liveFocusOrigin(uninstallOrigin, target.pluginId) ?? searchInput)?.focus()}
          closeLabel="Cancel uninstall" onClose={() => setUninstallTarget(undefined)}
          footer={<div class="plugin-uninstall-actions">
            <Button onClick={() => setUninstallTarget(undefined)}>Cancel</Button>
            <Button variant="danger" disabled={lifecycleControlsDisabled() || props.loading || props.error !== undefined ||
              props.busyPluginId !== undefined || props.updateBatchRunning === true}
              onClick={() => {
                const plugin = target;
                setUninstallTarget(undefined);
                props.onAction(plugin, "uninstall");
              }}>Uninstall</Button>
          </div>}>
          <p>Your saved content and settings are kept.</p>
          <Show when={target.sourceDiscovered && !target.sourceOnly}><p>You can reinstall it from Available.</p></Show>
        </DialogWindow>
      }</Show>
      <Show when={selectedPlugin()}>
        {(plugin) => (
          <PluginDetailsDialog
            plugin={plugin()}
            inventory={props.inventory}
            previewOperations={props.previewOperations}
            updateFinding={updateFinding(plugin().pluginId)}
            onReviewRegistry={reviewableOffer(plugin()) ? () => setSelectedOffer(reviewableOffer(plugin())) : undefined}
            catalogDetail={catalogDetail()}
            catalogLoading={catalogDetailLoading()}
            catalogError={catalogDetailError()}
            authorityAvailable={!lifecycleControlsDisabled() && !props.updateBatchRunning}
            loading={props.loading}
            inventoryError={props.error}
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
            contributions={contributions()}
            onOpenModuleSettings={leaveDetails(props.onOpenModuleSettings, true)}
            onOpenConnections={leaveDetails(props.onOpenConnections && (() => props.onOpenConnections?.()))}
            onOpenContracts={leaveDetails(props.onOpenContracts && (() => props.onOpenContracts?.()))}
            onOpenSkills={leaveDetails(props.onOpenSkills && (() => props.onOpenSkills?.()))}
            onPrevious={neighbour(-1) && props.busyPluginId === undefined ? () => stepPluginDetails(-1) : undefined}
            onNext={neighbour(1) && props.busyPluginId === undefined ? () => stepPluginDetails(1) : undefined}
            announcement={stepAnnouncement()}
            onAction={requestAction}
            onClose={() => closePluginDetails()}
            onClosed={detailsClosed}
          />
        )}
      </Show>
    </>
  );
}

/** Release changes and attention items lead; the rest follow; shared contract packages close the list. */
function groupPlugins(
  plugins: readonly PluginLifecycleProjection[],
  inventory: PluginInventory | undefined,
): readonly PluginGroup[] {
  const groups = { release: [], attention: [], rest: [], shared: [] } as Record<PluginGroup["id"], PluginLifecycleProjection[]>;
  for (const plugin of plugins) {
    groups[plugin.sourceOnly ? "shared" : pluginCardStatus(plugin, inventory)?.group ?? "rest"].push(plugin);
  }
  return ([
    { id: "release", label: "Release changes", plugins: groups.release },
    { id: "attention", label: "Needs attention", plugins: groups.attention },
    { id: "rest", label: "Plugins", plugins: groups.rest },
    { id: "shared", label: "Shared contracts", note: "Definitions other plugins build on. There is nothing to install.", plugins: groups.shared },
  ] as const).filter((group) => group.plugins.length > 0);
}

/** "Other plugins" only when groups above them lead the list. */
function groupLabel(group: PluginGroup, groups: readonly PluginGroup[]): string {
  return group.id === "rest" && groups.some((other) => other.id === "release" || other.id === "attention")
    ? "Other plugins" : group.label;
}

/** A card offers its status's next step only where the lifecycle actions include it. */
function inlineActionLabel(
  plugin: PluginLifecycleProjection,
  operation: PluginLifecycleOperation | undefined,
  props: SystemPluginsPanelProps,
): string | undefined {
  if (operation === undefined) return undefined;
  // Replacing a release can leave the plugin disabled, so the card leads to details and their warning.
  if (operation === "install") return "Review";
  if (!pluginLifecycleActions(plugin).includes(operation)) return undefined;
  if (props.busyPluginId === plugin.pluginId) return "Working…";
  if (operation === "activate") {
    if (props.activationConfirmation === plugin.pluginId) return plugin.activated ? "Confirm reload" : "Confirm activation";
    return plugin.activated ? "Reload" : "Activate";
  }
  return lifecycleOperationLabel(operation, plugin);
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
