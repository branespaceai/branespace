import type { MemoryRebuildOperations } from "../../contracts/memory/memoryRebuild";
import type { FeedbackOperations } from "../../contracts/feedback/feedback";
import {
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  onMount,
  type JSX,
} from "solid-js";

import type { AgenticHostOperations } from "../../contracts/agents/agentic";
import type { BrowserBindingOperations } from "../../bridge/authority/browserBindingClient";
import type { TrustedCommandOperations } from "../../bridge/authority/trustedShellSession";
import type { DomainRecordOperations } from "../../contracts/records/domainRecords";
import type { SpatialSemanticRecordOperations } from "../../contracts/relevance/spatial";
import type { BundledSystemModuleRegistration } from "../../composition/systemModules";
import type { PluginSettingsOperations } from "../../contracts/plugins/pluginSettings";
import type {
  ManagedRuntimeReconciler,
  PluginLifecycleOperations,
} from "../../contracts/plugins/pluginLifecycle";
import type { PluginRegistryOperations } from "../../contracts/plugins/pluginRegistry";
import type { PluginViewOperations } from "../../contracts/plugins/pluginViews";
import type { ConnectionOperations } from "../../contracts/connections/connections";
import type { RemoteToolOperations } from "../../contracts/connections/remoteTools";
import type { FunctionToolProfileOperations } from "../../contracts/functionTools/functionTools";
import type { FunctionToolGrantOperations } from "../../contracts/functionTools/functionToolGrants";
import type { OpenFunctionToolProfileDetails } from "../../contracts/functionTools/profileNavigation";
import type { AgenticRunDefaultsSource } from "../../contracts/agents/agenticRunDefaults";
import type { SystemModuleOpenRequest } from "../../composition/systemModules";
import type { DomainRecordAuthorityOperations } from "../../contracts/records/domainRecordAuthorities";
import type { RelevanceAuthorizationOperations } from "../../contracts/relevance/relevanceAuthorizations";
import type {
  OnboardingApplyResult,
  OnboardingOperations,
} from "../../contracts/onboarding/onboarding";
import {
  ShellCompositionWorkspace,
  type WorkspaceCommand,
  type WorkspaceCommandRequest,
  type WorkspaceUtilityState,
} from "../workspace/composition/ShellCompositionWorkspace";
import { OnboardingWizard } from "../onboarding/OnboardingWizard";
import {
  SystemSurface,
  type SystemInventoryState,
  type SystemSection,
  type SystemSectionRequest,
} from "../system/composition/SystemSurface";
import { SystemModuleHost } from "../system/composition/SystemModuleHost";
import { DeclaredModuleHost } from "../system/modules/DeclaredModuleHost";
import type { DefaultConnectionCredentialOperations } from "../../contracts/connections/defaultConnectionCredential";
import { hasLocalPluginReleaseDifference } from "../system/plugins/pluginReleasePresentation";
import { OperationalStatus } from "../operational/OperationalStatus";
import type { OperationalFailureOperations } from "../../bridge/operational/types";

interface SurfaceHostProps {
  defaultConnectionCredentials?: DefaultConnectionCredentialOperations;
  pluginSettings: PluginSettingsOperations | undefined;
  memoryRebuilds?: MemoryRebuildOperations;
  pluginLifecycle: PluginLifecycleOperations | undefined;
  reconcileManagedRuntime?: ManagedRuntimeReconciler;
  agenticHost: AgenticHostOperations | undefined;
  domainRecords?: DomainRecordOperations | undefined;
  spatialSemanticRecords?: SpatialSemanticRecordOperations | undefined;
  feedback?: FeedbackOperations | undefined;
  operationalFailures?: OperationalFailureOperations;
  onboarding: (OnboardingOperations & PluginLifecycleOperations) | undefined;
  pluginRegistries: PluginRegistryOperations | undefined;
  pluginViews?: PluginViewOperations | undefined;
  connections?: ConnectionOperations | undefined;
  remoteTools?: RemoteToolOperations | undefined;
  functionToolProfiles?: FunctionToolProfileOperations | undefined;
  functionToolGrants?: FunctionToolGrantOperations | undefined;
  browserBindings?: Partial<BrowserBindingOperations> | undefined;
  domainRecordAuthorities?: DomainRecordAuthorityOperations | undefined;
  relevanceAuthorizations?: RelevanceAuthorizationOperations | undefined;
  recoveryRegion?: JSX.Element;
  workspaceCommands?: TrustedCommandOperations | undefined;
  workspaceAuthorityState?: "active" | "locked" | "suspended";
  systemModules?: readonly BundledSystemModuleRegistration[];
  agenticRunDefaults?: AgenticRunDefaultsSource;
}

type ShellTheme = "dark" | "light" | "system" | "windows98";

const SHELL_THEME_STORAGE_KEY = "branespace.shell.theme.v1";
const SHELL_POPUP_MENU_SELECTOR = [
  ".system-menu",
  ".workspace-tab-menu",
  ".workspace-view-menu",
  ".plugin-info-popover",
  ".entity-card-menu",
].join(", ");
const SHELL_THEMES: readonly { id: ShellTheme; label: string }[] = [
  { id: "light", label: "Light" },
  { id: "dark", label: "Dark" },
  { id: "system", label: "System" },
  { id: "windows98", label: "Windows 98 (Nostalgic)" },
];
const SYSTEM_SETTINGS_SECTIONS: readonly {
  section: Exclude<SystemSection, "overview">;
  label: string;
}[] = [
  { section: "registries", label: "Registries" },
  { section: "plugins", label: "Plugins Manager" },
  { section: "connections", label: "Connections" },
  { section: "browsers", label: "Paired Browsers" },
  { section: "data-authority", label: "Data Authority" },
  { section: "permissions", label: "Permissions" },
  { section: "settings", label: "Provider Settings" },
  { section: "profiles", label: "Profiles" },
];

export function ProductSurfaceHost(props: SurfaceHostProps) {
  const [systemOpen, setSystemOpen] = createSignal(false);
  const [workspaceTabsMount, setWorkspaceTabsMount] =
    createSignal<HTMLElement>();
  const [workspaceRequest, setWorkspaceRequest] =
    createSignal<WorkspaceCommandRequest>();
  const [workspaceState, setWorkspaceState] =
    createSignal<WorkspaceUtilityState>({
      archiveDialogOpen: false,
      archivedSessionCount: 0,
      busy: false,
      safeMode: false,
      spatialEnabled: false,
    });
  const [systemSectionRequest, setSystemSectionRequest] =
    createSignal<SystemSectionRequest>();
  const [moduleRequest, setModuleRequest] = createSignal<SystemModuleOpenRequest>();
  const [moduleNavigationUnavailable, setModuleNavigationUnavailable] = createSignal(false);
  const [onboardingRequest, setOnboardingRequest] = createSignal<number>();
  const [coreConfigurationRevision, setCoreConfigurationRevision] = createSignal(0);
  const [relevanceAuthorizationRevision, setRelevanceAuthorizationRevision] =
    createSignal(0);
  const [preferredInferencePresetId, setPreferredInferencePresetId] =
    createSignal<string>();
  const [moduleInventoryState, setModuleInventoryState] =
    createSignal<SystemInventoryState>({
      inventory: undefined,
      error: undefined,
      loading: true,
    });
  const localReleaseDifferenceCount = createMemo(
    () =>
      moduleInventoryState().inventory?.entries.filter(
        hasLocalPluginReleaseDifference,
      ).length ?? 0,
  );
  const relevanceAuthorizationFocus = createMemo(() => {
    const sessionId = workspaceState().activeSessionId;
    return sessionId === undefined ? undefined : { sessionId };
  });
  const [theme, setTheme] = createSignal<ShellTheme>(savedShellTheme());
  const [systemPrefersDark, setSystemPrefersDark] = createSignal(true);
  const documentThemeBeforeMount =
    document.documentElement.getAttribute("data-theme");
  let workspaceRequestId = 0;
  let systemSectionRequestId = 0;
  let onboardingRequestId = 0;
  let shellRoot: HTMLDivElement | undefined;
  let systemDialog: HTMLDialogElement | undefined;
  let systemMenu: HTMLDetailsElement | undefined;
  let systemSummary: HTMLElement | undefined;
  let profileDetailsOrigin: HTMLElement | undefined;
  let completeProfileDetails: ((outcome: "closed" | "cancelled") => void) | undefined;
  let disposed = false;
  let moduleSettingsOrigin: HTMLElement | undefined;
  let moduleRequestId = 0;
  let themeMenu: HTMLDetailsElement | undefined;
  let removePopupMenuListeners: () => void = () => {};
  let removeSystemThemeListener: () => void = () => {};

  const publishCoreConfigurationChange = (
    nextPreferredInferencePresetId?: string,
  ) => {
    setPreferredInferencePresetId(nextPreferredInferencePresetId);
    setCoreConfigurationRevision((revision) => revision + 1);
  };

  onMount(() => {
    if (shellRoot !== undefined) {
      removePopupMenuListeners = installPopupMenuBehavior(shellRoot);
    }
    if (typeof window.matchMedia !== "function") return;
    const preference = window.matchMedia("(prefers-color-scheme: dark)");
    const update = () => setSystemPrefersDark(preference.matches);
    update();
    preference.addEventListener?.("change", update);
    removeSystemThemeListener = () =>
      preference.removeEventListener?.("change", update);
  });
  onCleanup(() => {
    disposed = true;
    finishProfileDetails("cancelled");
    removePopupMenuListeners();
    removeSystemThemeListener();
    if (documentThemeBeforeMount === null) {
      document.documentElement.removeAttribute("data-theme");
    } else {
      document.documentElement.setAttribute(
        "data-theme",
        documentThemeBeforeMount,
      );
    }
  });

  createEffect(() => {
    // Global and portaled overlays live outside `.product-shell`; mirroring the
    // resolved presentation theme at the document boundary keeps the same
    // semantic token contract without giving overlays their own palette.
    document.documentElement.dataset.theme = resolvedTheme(
      theme(),
      systemPrefersDark(),
    );
  });

  createEffect(() => {
    const dialog = systemDialog;
    if (dialog === undefined) return;
    if (systemOpen()) {
      if (!dialog.open) {
        if (typeof dialog.showModal === "function") {
          dialog.showModal();
        } else {
          dialog.setAttribute("open", "");
        }
      }
      return;
    }
    if (dialog.open) {
      if (typeof dialog.close === "function") {
        dialog.close();
      } else {
        dialog.removeAttribute("open");
      }
    }
  });

  function requestWorkspaceCommand(command: WorkspaceCommand): void {
    workspaceRequestId += 1;
    setWorkspaceRequest({ id: workspaceRequestId, command });
    closeSystemMenu();
  }

  function openSystemSection(section: SystemSection): void {
    finishProfileDetails("cancelled");
    profileDetailsOrigin = undefined;
    systemSectionRequestId += 1;
    setSystemSectionRequest({ id: systemSectionRequestId, section });
    setSystemOpen(true);
    closeSystemMenu();
  }

  const openFunctionToolProfileDetails: OpenFunctionToolProfileDetails = (target) => {
    if (disposed || props.workspaceAuthorityState === "locked" ||
        props.workspaceAuthorityState === "suspended") return Promise.resolve("cancelled");
    finishProfileDetails("cancelled");
    const authority = props.workspaceCommands ?? props.agenticHost;
    const profiles = props.functionToolProfiles;
    const grants = props.functionToolGrants;
    const authorityState = props.workspaceAuthorityState;
    const completion = new Promise<"closed" | "cancelled">((resolve) => {
      completeProfileDetails = (outcome) => resolve(
        !disposed && authority === (props.workspaceCommands ?? props.agenticHost) &&
        profiles === props.functionToolProfiles && grants === props.functionToolGrants &&
        authorityState === props.workspaceAuthorityState ? outcome : "cancelled",
      );
    });
    profileDetailsOrigin =
      document.activeElement instanceof HTMLElement ? document.activeElement : undefined;
    setSystemSectionRequest({
      id: ++systemSectionRequestId,
      section: "profiles",
      profileDetails: { ...target },
    });
    setSystemOpen(true);
    closeSystemMenu();
    return completion;
  };

  function finishProfileDetails(outcome: "closed" | "cancelled"): void {
    const complete = completeProfileDetails;
    completeProfileDetails = undefined;
    complete?.(outcome);
  }

  function openAgenticSettings(): void {
    moduleSettingsOrigin = systemOpen()
      ? profileDetailsOrigin ?? systemSummary
      : document.activeElement instanceof HTMLElement ? document.activeElement : undefined;
    closeSystemSettings(false);
    setModuleNavigationUnavailable(false);
    setModuleRequest({
      id: ++moduleRequestId,
      moduleId: "ai.branespace.shell.agentic-settings",
      contributionId: "settings",
    });
  }

  function openOnboardingWizard(): void {
    finishProfileDetails("cancelled");
    profileDetailsOrigin = undefined;
    setSystemSectionRequest(undefined);
    onboardingRequestId += 1;
    setOnboardingRequest(onboardingRequestId);
    setSystemOpen(false);
    closeSystemMenu();
  }

  function closeSystemSettings(restoreFocus = true): void {
    if (!systemOpen()) return;
    setSystemOpen(false);
    const origin = profileDetailsOrigin;
    profileDetailsOrigin = undefined;
    setSystemSectionRequest(undefined);
    finishProfileDetails("closed");
    if (restoreFocus) window.setTimeout(() => {
      if (!disposed && !systemOpen()) (origin?.isConnected ? origin : systemSummary)?.focus();
    }, 0);
  }

  function selectTheme(next: ShellTheme): void {
    setTheme(next);
    try {
      window.localStorage.setItem(SHELL_THEME_STORAGE_KEY, next);
    } catch {
      // Theme persistence is a disposable browser preference.
    }
    closeSystemMenu();
  }

  function closeSystemMenu(): void {
    if (systemMenu !== undefined) closePopupMenu(systemMenu);
    else themeMenu?.removeAttribute("open");
  }

  function closeSystemMenuAndRestoreFocus(): void {
    closeSystemMenu();
    window.setTimeout(() => systemSummary?.focus(), 0);
  }

  return (
    <div
      class="product-shell"
      data-shell-surface-host=""
      data-theme={resolvedTheme(theme(), systemPrefersDark())}
      data-theme-preference={theme()}
      ref={(element) => {
        shellRoot = element;
      }}
    >
      {props.recoveryRegion}
      <Show when={moduleNavigationUnavailable()}>
        <div class="status-message" role="alert">
          Agentic Engine settings are unavailable. Check the module's status in System → Settings → Modules.
          <button
            type="button"
            class="system-action"
            onClick={() => setModuleNavigationUnavailable(false)}
          >
            Dismiss
          </button>
        </div>
      </Show>
      <header class="product-toolbar">
        <div class="product-brand" aria-label="Branespace">
          <img
            class="product-brand__mark"
            src="/brane-manifold-logo.png"
            alt=""
            aria-hidden="true"
          />
          <span class="product-brand__copy">
            <strong>branespace</strong>
            <small>modular intelligence</small>
          </span>
        </div>

        <nav
          class="product-toolbar-tabs"
          classList={{
            "product-toolbar-tabs--muted": systemOpen(),
          }}
          aria-label="Open workspaces"
          ref={setWorkspaceTabsMount}
        />

        <div class="product-toolbar__actions">
          <OperationalStatus
            operations={props.operationalFailures}
            onOpenPlugin={(pluginId, target) => {
              openSystemSection(target === "plugin" ? "plugins" : "settings");
              setSystemSectionRequest({
                id: ++systemSectionRequestId,
                section: target === "plugin" ? "plugins" : "settings",
                pluginId,
              });
            }}
          />
          <details
            class="system-menu"
            ref={(element) => {
              systemMenu = element;
            }}
            onToggle={(event) => {
              if (!event.currentTarget.open) {
                for (const submenu of event.currentTarget.querySelectorAll(
                  ".system-menu__submenu[open]",
                )) {
                  submenu.removeAttribute("open");
                }
              }
            }}
          >
            <summary
              class="product-toolbar__action system-menu__summary"
              classList={{
                "product-toolbar__action--active": systemOpen(),
              }}
              aria-label="Open System menu"
              ref={(element) => {
                systemSummary = element;
              }}
            >
              <span>System</span>
              <Show when={localReleaseDifferenceCount() > 0}>
                <span
                  class="system-menu__release-count"
                  role="status"
                  aria-label={`${localReleaseDifferenceCount()} local plugin release ${localReleaseDifferenceCount() === 1 ? "difference" : "differences"} ready for review`}
                >
                  {localReleaseDifferenceCount()}
                </span>
              </Show>
              <span class="system-menu__chevron" aria-hidden="true">⌄</span>
            </summary>
            <div
              class="system-menu__popover"
              role="group"
              aria-label="System options"
            >
              <p class="system-menu__label">Workspace</p>
              <button
                type="button"
                aria-haspopup="dialog"
                aria-expanded={workspaceState().archiveDialogOpen}
                aria-controls="workspace-archive-dialog"
                disabled={workspaceState().busy}
                onClick={() => requestWorkspaceCommand("open-archive")}
              >
                Archived conversations ({workspaceState().archivedSessionCount})
              </button>
              <button
                type="button"
                disabled={workspaceState().busy || workspaceState().safeMode}
                onClick={() => requestWorkspaceCommand("toggle-spatial")}
              >
                {workspaceState().spatialEnabled
                  ? "Disable spatial"
                  : "Enable spatial"}
              </button>
              <button
                type="button"
                disabled={workspaceState().busy}
                onClick={() => requestWorkspaceCommand("toggle-safe-mode")}
              >
                {workspaceState().safeMode ? "Leave safe mode" : "Enter safe mode"}
              </button>

              <div class="system-menu__divider" role="separator" />
              <button
                type="button"
                onClick={openOnboardingWizard}
              >
                Onboarding Wizard
              </button>
              <Show when={localReleaseDifferenceCount() > 0}>
                <button
                  class="system-menu__release-review"
                  type="button"
                  onClick={() => openSystemSection("plugins")}
                >
                  Review local release differences ({localReleaseDifferenceCount()})
                </button>
              </Show>

              <details class="system-menu__submenu system-menu__settings">
                <summary>
                  <span>Settings</span>
                </summary>
                <div
                  class="system-menu__submenu-options"
                  role="group"
                  aria-label="Settings sections"
                >
                  {SYSTEM_SETTINGS_SECTIONS.map((option) => (
                    <button
                      type="button"
                      onClick={() => openSystemSection(option.section)}
                    >
                      {option.label}
                    </button>
                  ))}
                  <SystemModuleHost
                    declaredModules={<DeclaredModuleHost
                      inventory={moduleInventoryState().inventory}
                      inventoryError={moduleInventoryState().error}
                      inventoryLoading={moduleInventoryState().loading}
                      safeMode={workspaceState().safeMode}
                      settings={props.pluginSettings}
                      credentials={props.defaultConnectionCredentials}
                      pluginViews={props.pluginViews}
                      domainRecords={props.domainRecords}
                      onOpenConnections={() => openSystemSection("connections")}
                      onRequestCloseMenu={closeSystemMenu}
                      onRequestRestoreFocus={() => systemSummary?.focus()}
                    />}
                    moduleRequest={moduleRequest()}
                    onModuleRequestUnavailable={() => {
                      moduleSettingsOrigin = undefined;
                      setModuleNavigationUnavailable(true);
                    }}
                    registrations={props.systemModules ?? []}
                    inventory={moduleInventoryState().inventory}
                    inventoryError={moduleInventoryState().error}
                    inventoryLoading={moduleInventoryState().loading}
                    safeMode={workspaceState().safeMode}
                    onRequestCloseMenu={closeSystemMenu}
                    onRequestRestoreFocus={() => {
                      const origin = moduleSettingsOrigin;
                      moduleSettingsOrigin = undefined;
                      (origin?.isConnected ? origin : systemSummary)?.focus();
                    }}
                  />
                  <div class="system-menu__divider" role="separator" />
                  <button
                    type="button"
                    onClick={() => openSystemSection("overview")}
                  >
                    All settings
                  </button>
                </div>
              </details>

              <details
                class="system-menu__submenu"
                ref={(element) => {
                  themeMenu = element;
                }}
              >
                <summary>
                  <span>Themes</span>
                  <span class="system-menu__current-theme">
                    {themeLabel(theme())}
                  </span>
                </summary>
                <div
                  class="system-menu__theme-options"
                  role="group"
                  aria-label="Theme choices"
                >
                  {SHELL_THEMES.map((option) => (
                    <button
                      type="button"
                      aria-pressed={theme() === option.id}
                      onClick={() => selectTheme(option.id)}
                    >
                      <span>{option.label}</span>
                      <span aria-hidden="true">
                        {theme() === option.id ? "✓" : ""}
                      </span>
                    </button>
                  ))}
                </div>
              </details>



              <details class="system-menu__submenu system-menu__about">
                <summary>
                  <span>About</span>
                </summary>
                <div
                  class="system-menu__submenu-options"
                  role="group"
                  aria-label="About Branespace"
                >
                  <p class="system-menu__about-copy">
                    Branespace is a local-first, plugin-native personal AI
                    operating space for agentic, multimodal human-machine
                    collaboration.
                  </p>
                  <a
                    class="system-menu__link"
                    href="https://github.com/branespaceai/branespace"
                    rel="noopener noreferrer"
                    target="_blank"
                    onClick={closeSystemMenuAndRestoreFocus}
                  >
                    Source code
                  </a>
                  <a
                    class="system-menu__link"
                    href="https://github.com/branespaceai/branespace/blob/main/LICENSE"
                    rel="noopener noreferrer"
                    target="_blank"
                    onClick={closeSystemMenuAndRestoreFocus}
                  >
                    License (AGPL-3.0-only)
                  </a>
                </div>
              </details>
            </div>
          </details>
        </div>
      </header>

      <div class="product-stage">
        <section
          id="product-workspace-surface"
          class="product-view product-view--workspace"
          aria-label="Agentic workspace"
        >
          <ShellCompositionWorkspace
            agenticHost={props.workspaceCommands ?? props.agenticHost}
            authorityState={props.workspaceAuthorityState}
            domainRecords={props.workspaceCommands ?? props.domainRecords}
            pluginViews={props.workspaceCommands ?? props.pluginViews}
            spatialSemanticRecords={
              props.workspaceCommands ?? props.spatialSemanticRecords
            }
            feedback={props.workspaceCommands ?? props.feedback}
            compactControls
            onActivate={() => undefined}
            onArchiveDialogClose={() =>
              window.setTimeout(() => systemSummary?.focus(), 0)
            }
            onOpenRelevancePermissions={() =>
              openSystemSection("permissions")
            }
            onOpenFunctionToolProfileDetails={openFunctionToolProfileDetails}
            onOpenAgenticSettings={openAgenticSettings}
            agenticRunDefaults={props.agenticRunDefaults}
            onUtilityStateChange={setWorkspaceState}
            showViewMenu={false}
            spatialEnabledByDefault
            tabMount={workspaceTabsMount()}
            utilityRequest={workspaceRequest()}
            coreConfigurationRevision={coreConfigurationRevision()}
            relevanceAuthorizationRevision={relevanceAuthorizationRevision()}
            preferredInferencePresetId={preferredInferencePresetId()}
          />
        </section>

        <OnboardingWizard
          operations={props.onboarding}
          agenticHost={props.agenticHost}
          registryOperations={props.pluginRegistries}
          openRequest={onboardingRequest()}
          onConfigured={(result: OnboardingApplyResult) => {
            publishCoreConfigurationChange(result.inferencePresetId);
          }}
        />
      </div>

      <dialog
        class="system-modal"
        aria-labelledby="system-surface-title"
        aria-modal="true"
        ref={(element) => {
          systemDialog = element;
        }}
        onCancel={(event) => {
          event.preventDefault();
          closeSystemSettings();
        }}
        onClose={(event) => {
          if (!event.currentTarget.open && systemOpen()) closeSystemSettings();
        }}
        onClick={(event) => {
          if (event.target === event.currentTarget) closeSystemSettings();
        }}
        onKeyDown={(event) => {
          if (event.key !== "Escape") return;
          event.preventDefault();
          closeSystemSettings();
        }}
      >
        <SystemSurface
          agenticHost={props.agenticHost}
          agenticRunDefaults={props.agenticRunDefaults}
          onOpenAgenticSettings={openAgenticSettings}
          compositionPresets={props.onboarding}
          coreConfigurationRevision={coreConfigurationRevision()}
          onClose={closeSystemSettings}
          pluginLifecycle={props.pluginLifecycle}
          reconcileManagedRuntime={props.reconcileManagedRuntime}
          pluginSettings={props.pluginSettings}
          memoryRebuilds={props.memoryRebuilds}
          pluginRegistries={props.pluginRegistries}
          connections={props.connections}
          remoteTools={props.remoteTools}
          functionToolProfiles={props.functionToolProfiles}
          functionToolGrants={props.functionToolGrants}
          browserBindings={props.browserBindings}
          domainRecordAuthorities={props.domainRecordAuthorities}
          relevanceAuthorizations={props.relevanceAuthorizations}
          relevanceAuthorizationFocus={relevanceAuthorizationFocus()}
          sectionRequest={systemSectionRequest()}
          onInventoryStateChange={setModuleInventoryState}
          onRunProfilesChanged={() => publishCoreConfigurationChange()}
          onRelevanceAuthorizationChanged={() =>
            setRelevanceAuthorizationRevision((revision) => revision + 1)
          }
        />
      </dialog>
    </div>
  );
}

function installPopupMenuBehavior(root: HTMLElement): () => void {
  let latestMenu: HTMLDetailsElement | undefined;
  const closeOthers = (active?: HTMLDetailsElement): void => {
    for (const menu of root.querySelectorAll<HTMLDetailsElement>(
      `${SHELL_POPUP_MENU_SELECTOR}[open]`,
    )) {
      if (menu !== active) closePopupMenu(menu);
    }
  };
  const handleClick = (event: MouseEvent): void => {
    const active = popupMenuForTarget(root, event.target);
    latestMenu = active;
    closeOthers(active);
    if (active !== undefined && isPopupMenuAction(active, event.target)) {
      closePopupMenu(active);
      latestMenu = undefined;
    }
  };
  const handleKeyDown = (event: KeyboardEvent): void => {
    if (event.key !== "Escape") return;
    const openMenus = Array.from(
      root.querySelectorAll<HTMLDetailsElement>(
        `${SHELL_POPUP_MENU_SELECTOR}[open]`,
      ),
    );
    if (openMenus.length === 0) return;
    const targetMenu = popupMenuForTarget(root, event.target);
    const focusMenu =
      targetMenu?.open === true
        ? targetMenu
        : latestMenu?.open === true
          ? latestMenu
          : openMenus.at(-1);
    closeOthers();
    latestMenu = undefined;
    event.preventDefault();
    popupMenuSummary(focusMenu)?.focus();
  };
  const handleToggle = (event: Event): void => {
    const menu = event.target;
    if (
      menu instanceof HTMLDetailsElement &&
      menu.open &&
      menu.matches(SHELL_POPUP_MENU_SELECTOR) &&
      root.contains(menu)
    ) {
      latestMenu = menu;
      closeOthers(menu);
    }
  };

  document.addEventListener("click", handleClick);
  document.addEventListener("keydown", handleKeyDown);
  document.addEventListener("toggle", handleToggle, true);
  return () => {
    document.removeEventListener("click", handleClick);
    document.removeEventListener("keydown", handleKeyDown);
    document.removeEventListener("toggle", handleToggle, true);
  };
}

function popupMenuForTarget(
  root: HTMLElement,
  target: EventTarget | null,
): HTMLDetailsElement | undefined {
  if (!(target instanceof Element)) return undefined;
  const menu = target.closest(SHELL_POPUP_MENU_SELECTOR);
  return menu instanceof HTMLDetailsElement && root.contains(menu)
    ? menu
    : undefined;
}

function isPopupMenuAction(
  menu: HTMLDetailsElement,
  target: EventTarget | null,
): boolean {
  if (!(target instanceof Element)) return false;
  const action = target.closest("button");
  return (
    action instanceof HTMLButtonElement &&
    !action.disabled &&
    menu.contains(action)
  );
}

function closePopupMenu(menu: HTMLDetailsElement): void {
  for (const submenu of menu.querySelectorAll<HTMLDetailsElement>(
    "details[open]",
  )) {
    submenu.removeAttribute("open");
  }
  menu.removeAttribute("open");
}

function popupMenuSummary(
  menu: HTMLDetailsElement | undefined,
): HTMLElement | undefined {
  const summary = menu?.querySelector(":scope > summary");
  return summary instanceof HTMLElement ? summary : undefined;
}

function savedShellTheme(): ShellTheme {
  try {
    const saved = window.localStorage.getItem(SHELL_THEME_STORAGE_KEY);
    if (SHELL_THEMES.some((option) => option.id === saved)) {
      return saved as ShellTheme;
    }
  } catch {
    // Browser storage can be unavailable in hardened or ephemeral contexts.
  }
  return "dark";
}

function themeLabel(theme: ShellTheme): string {
  return SHELL_THEMES.find((option) => option.id === theme)?.label ?? "Dark";
}

function resolvedTheme(
  theme: ShellTheme,
  systemPrefersDark: boolean,
): Exclude<ShellTheme, "system"> {
  return theme === "system" ? (systemPrefersDark ? "dark" : "light") : theme;
}
