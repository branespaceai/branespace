import { createEffect, createSignal, onCleanup, onMount } from "solid-js";

import type { AgenticHostOperations } from "../contracts/agentic";
import type { PluginSettingsOperations } from "../contracts/pluginSettings";
import type { PluginLifecycleOperations } from "../contracts/pluginLifecycle";
import type { PluginRegistryOperations } from "../contracts/pluginRegistry";
import type {
  OnboardingApplyResult,
  OnboardingOperations,
} from "../contracts/onboarding";
import {
  ShellCompositionWorkspace,
  type WorkspaceCommand,
  type WorkspaceCommandRequest,
  type WorkspaceUtilityState,
} from "./ShellCompositionWorkspace";
import { OnboardingWizard } from "./OnboardingWizard";
import {
  SystemSurface,
  type SystemSection,
  type SystemSectionRequest,
} from "./SystemSurface";

interface SurfaceHostProps {
  pluginSettings: PluginSettingsOperations | undefined;
  pluginLifecycle: PluginLifecycleOperations | undefined;
  agenticHost: AgenticHostOperations | undefined;
  onboarding: (OnboardingOperations & PluginLifecycleOperations) | undefined;
  pluginRegistries: PluginRegistryOperations | undefined;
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

export function ProductSurfaceHost(props: SurfaceHostProps) {
  const [systemOpen, setSystemOpen] = createSignal(false);
  const [workspaceTabsMount, setWorkspaceTabsMount] =
    createSignal<HTMLElement>();
  const [workspaceRequest, setWorkspaceRequest] =
    createSignal<WorkspaceCommandRequest>();
  const [workspaceState, setWorkspaceState] =
    createSignal<WorkspaceUtilityState>({
      busy: false,
      safeMode: false,
      spatialEnabled: false,
    });
  const [systemSectionRequest, setSystemSectionRequest] =
    createSignal<SystemSectionRequest>();
  const [onboardingRequest, setOnboardingRequest] = createSignal<number>();
  const [coreConfigurationRevision, setCoreConfigurationRevision] = createSignal(0);
  const [preferredInferencePresetId, setPreferredInferencePresetId] =
    createSignal<string>();
  const [theme, setTheme] = createSignal<ShellTheme>(savedShellTheme());
  const [systemPrefersDark, setSystemPrefersDark] = createSignal(true);
  let workspaceRequestId = 0;
  let systemSectionRequestId = 0;
  let onboardingRequestId = 0;
  let shellRoot: HTMLDivElement | undefined;
  let systemDialog: HTMLDialogElement | undefined;
  let systemMenu: HTMLDetailsElement | undefined;
  let systemSummary: HTMLElement | undefined;
  let themeMenu: HTMLDetailsElement | undefined;
  let removePopupMenuListeners: () => void = () => {};
  let removeSystemThemeListener: () => void = () => {};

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
    removePopupMenuListeners();
    removeSystemThemeListener();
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
    systemSectionRequestId += 1;
    setSystemSectionRequest({ id: systemSectionRequestId, section });
    setSystemOpen(true);
    closeSystemMenu();
  }

  function openOnboardingWizard(): void {
    onboardingRequestId += 1;
    setOnboardingRequest(onboardingRequestId);
    setSystemOpen(false);
    closeSystemMenu();
  }

  function closeSystemSettings(): void {
    setSystemOpen(false);
    window.setTimeout(() => systemSummary?.focus(), 0);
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
    systemMenu?.removeAttribute("open");
    themeMenu?.removeAttribute("open");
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
          <details
            class="system-menu"
            ref={(element) => {
              systemMenu = element;
            }}
            onToggle={(event) => {
              if (!event.currentTarget.open) {
                themeMenu?.removeAttribute("open");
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
              <span class="system-menu__chevron" aria-hidden="true">⌄</span>
            </summary>
            <div class="system-menu__popover" role="menu" aria-label="System menu">
              <p class="system-menu__label">Workspace</p>
              <button
                type="button"
                role="menuitem"
                disabled={workspaceState().busy || workspaceState().safeMode}
                onClick={() => requestWorkspaceCommand("toggle-spatial")}
              >
                {workspaceState().spatialEnabled
                  ? "Disable spatial"
                  : "Enable spatial"}
              </button>
              <button
                type="button"
                role="menuitem"
                disabled={workspaceState().busy}
                onClick={() => requestWorkspaceCommand("toggle-safe-mode")}
              >
                {workspaceState().safeMode ? "Leave safe mode" : "Enter safe mode"}
              </button>

              <div class="system-menu__divider" role="separator" />
              <button
                type="button"
                role="menuitem"
                onClick={openOnboardingWizard}
              >
                Onboarding Wizard
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => openSystemSection("overview")}
              >
                System Settings
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => openSystemSection("registries")}
              >
                Registries
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => openSystemSection("plugins")}
              >
                Plugins Manager
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => openSystemSection("settings")}
              >
                Provider Settings
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => openSystemSection("profiles")}
              >
                Profiles
              </button>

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
                <div class="system-menu__theme-options" role="menu">
                  {SHELL_THEMES.map((option) => (
                    <button
                      type="button"
                      role="menuitemradio"
                      aria-checked={theme() === option.id}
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

              <div class="system-menu__divider" role="separator" />
              <p class="system-menu__label">Open source</p>
              <a
                class="system-menu__link"
                href="https://github.com/branespaceai/branespace"
                rel="noopener noreferrer"
                role="menuitem"
                target="_blank"
                onClick={closeSystemMenu}
              >
                Source code
              </a>
              <a
                class="system-menu__link"
                href="https://github.com/branespaceai/branespace/blob/main/LICENSE"
                rel="noopener noreferrer"
                role="menuitem"
                target="_blank"
                onClick={closeSystemMenu}
              >
                License (AGPL-3.0-only)
              </a>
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
            agenticHost={props.agenticHost}
            compactControls
            onActivate={() => undefined}
            onUtilityStateChange={setWorkspaceState}
            showViewMenu={false}
            spatialEnabledByDefault
            tabMount={workspaceTabsMount()}
            utilityRequest={workspaceRequest()}
            coreConfigurationRevision={coreConfigurationRevision()}
            preferredInferencePresetId={preferredInferencePresetId()}
          />
        </section>

        <OnboardingWizard
          operations={props.onboarding}
          agenticHost={props.agenticHost}
          registryOperations={props.pluginRegistries}
          openRequest={onboardingRequest()}
          onConfigured={(result: OnboardingApplyResult) => {
            setPreferredInferencePresetId(result.inferencePresetId);
            setCoreConfigurationRevision((revision) => revision + 1);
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
        onClose={() => {
          if (systemOpen()) setSystemOpen(false);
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
          compositionPresets={props.onboarding}
          coreConfigurationRevision={coreConfigurationRevision()}
          onClose={closeSystemSettings}
          pluginLifecycle={props.pluginLifecycle}
          pluginSettings={props.pluginSettings}
          pluginRegistries={props.pluginRegistries}
          sectionRequest={systemSectionRequest()}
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
