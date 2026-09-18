import { For, Show, type Accessor } from "solid-js";
import type { ResolvedFrontendViewDescriptor } from "../../../composition/contracts";
import type { PluginViewTypeDescriptor } from "../../../contracts/plugins/pluginViews";
import { AGENTIC_FRONTEND_MODULE_ID } from "../../../modules/agentic/workspace/descriptor";
import { UiLoadingIndicator } from "../../ui/UiPrimitives";

interface WorkspaceViewMenuOptions {
  readonly builtInAvailableViews: readonly ResolvedFrontendViewDescriptor[];
  readonly openAgenticView: () => Promise<void>;
  readonly createView: (descriptor: ResolvedFrontendViewDescriptor) => string | undefined;
  readonly busy: Accessor<boolean>;
  readonly safeMode: Accessor<boolean>;
  readonly sessionChanging: Accessor<boolean>;
  readonly pluginViewCatalogLoading: Accessor<boolean>;
  readonly pluginViewCatalogError: Accessor<string | undefined>;
  readonly pluginViewCatalog: Accessor<readonly PluginViewTypeDescriptor[]>;
  readonly openPluginViewConsent: (view: PluginViewTypeDescriptor) => void;
  readonly refreshCatalog: () => Promise<void>;
  readonly installedAvailable: Accessor<boolean>;
}

const PLUGIN_VIEW_CATALOG_RETRY_LABEL = "Retry";

export function createWorkspaceViewMenu(options: WorkspaceViewMenuOptions) {
  let viewMenu: HTMLDetailsElement | undefined;
  function WorkspaceViewMenu(menuProps: { toolbar?: boolean }) {
    const openDescriptor = (descriptor: ResolvedFrontendViewDescriptor) => {
      viewMenu?.removeAttribute("open");
      if (descriptor.moduleId === AGENTIC_FRONTEND_MODULE_ID) {
        void options.openAgenticView();
      } else {
        options.createView(descriptor);
      }
    };

    return (
      <details
        class="workspace-view-menu"
        classList={{
          "workspace-view-menu--toolbar": menuProps.toolbar === true,
        }}
        ref={(element) => {
          viewMenu = element;
        }}
        onToggle={(event) => {
          if (event.currentTarget.open) void options.refreshCatalog();
        }}
      >
        <summary
          class="workspace-action workspace-action--primary"
          aria-label="Choose a view type"
        >
          <span aria-hidden="true">+</span> View
        </summary>
        <div class="workspace-view-menu__items" role="menu">
          <p class="workspace-view-menu__label">Built in</p>
          <For each={options.builtInAvailableViews}>
            {(descriptor) => (
              <button
                type="button"
                role="menuitem"
                disabled={options.busy() || options.safeMode() || options.sessionChanging()}
                onClick={() => openDescriptor(descriptor)}
              >
                <strong>
                  {descriptor.moduleId === AGENTIC_FRONTEND_MODULE_ID
                    ? "Conversation"
                    : descriptor.title}
                </strong>
                <span>{descriptor.description}</span>
              </button>
            )}
          </For>
          <Show
            when={
              options.pluginViewCatalogLoading() ||
              options.pluginViewCatalogError() !== undefined ||
              options.pluginViewCatalog().length > 0
            }
          >
            <div class="workspace-view-menu__divider" role="separator" />
            <p class="workspace-view-menu__label">Installed modules</p>
          </Show>
          <Show when={options.pluginViewCatalogLoading()}>
            <UiLoadingIndicator
              class="workspace-view-menu__status"
              label="Checking installed app views…"
            />
          </Show>
          <Show when={options.pluginViewCatalogError()}>
            {(message) => (
              <div class="workspace-view-menu__error" role="alert">
                <span>{message()}</span>
                <button
                  type="button"
                  onClick={() => void options.refreshCatalog()}
                >
                  {PLUGIN_VIEW_CATALOG_RETRY_LABEL}
                </button>
              </div>
            )}
          </Show>
          <For each={options.pluginViewCatalog()}>
            {(view) => (
              <button
                type="button"
                role="menuitem"
                disabled={
                  options.busy() ||
                  options.safeMode() ||
                  !options.installedAvailable()
                }
                onClick={() => options.openPluginViewConsent(view)}
              >
                <strong>{view.title}</strong>
                <span>{view.description}</span>
                <small>
                  {view.pluginName} · {view.pluginVersion}
                </small>
              </button>
            )}
          </For>
        </div>
      </details>
    );
  }

  return {
    View: WorkspaceViewMenu,
    close: () => viewMenu?.removeAttribute("open"),
  };
}
