import { Button, DropdownMenu, Icon } from "@brane-uikit";
import { For, Show, createSignal, type Accessor } from "solid-js";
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
  const [open, setOpen] = createSignal(false);
  const changeOpen = (next: boolean) => {
    const opening = next && !open();
    setOpen(next);
    if (opening) void options.refreshCatalog();
  };
  function WorkspaceViewMenu(menuProps: { toolbar?: boolean }) {
    const openDescriptor = (descriptor: ResolvedFrontendViewDescriptor) => {
      setOpen(false);
      if (descriptor.moduleId === AGENTIC_FRONTEND_MODULE_ID) {
        void options.openAgenticView();
      } else {
        options.createView(descriptor);
      }
    };

    return (
      <DropdownMenu
        open={open()}
        onOpenChange={changeOpen}
        placement={menuProps.toolbar ? "bottom-start" : "bottom-end"}
        gutter={8}
        fitViewport
      >
        <DropdownMenu.Trigger
          as={Button}
          variant="primary"
          class={`workspace-view-menu workspace-action${menuProps.toolbar ? " workspace-view-menu--toolbar" : ""}`}
          aria-label="Choose a view type"
        >
          <Icon name="plus" /> View
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content class="br-popup br-menu workspace-view-menu__items">
            <DropdownMenu.Group>
              <For each={options.builtInAvailableViews}>
                {(descriptor) => (
                  <DropdownMenu.Item class="br-menu-item"
                    disabled={options.busy() || options.safeMode() || options.sessionChanging()}
                    onSelect={() => openDescriptor(descriptor)}>
                    <div class="workspace-view-menu__copy">
                      <DropdownMenu.ItemLabel as="strong">
                        {descriptor.moduleId === AGENTIC_FRONTEND_MODULE_ID
                          ? "Conversation"
                          : descriptor.title}
                      </DropdownMenu.ItemLabel>
                      <DropdownMenu.ItemDescription class="workspace-view-menu__description">
                        {descriptor.description}
                      </DropdownMenu.ItemDescription>
                    </div>
                  </DropdownMenu.Item>
                )}
              </For>
            </DropdownMenu.Group>
            <Show when={options.pluginViewCatalogLoading() ||
              options.pluginViewCatalogError() !== undefined || options.pluginViewCatalog().length > 0}>
              <DropdownMenu.Separator class="br-menu-separator" />
              <DropdownMenu.Group>
                <DropdownMenu.GroupLabel class="workspace-view-menu__label">Installed modules</DropdownMenu.GroupLabel>
                <Show when={options.pluginViewCatalogLoading()}>
                  <UiLoadingIndicator class="workspace-view-menu__status" label="Checking installed app views…" />
                </Show>
                <Show when={options.pluginViewCatalogError()}>
                  {(message) => <>
                    <div class="workspace-view-menu__error" role="alert">{message()}</div>
                    <DropdownMenu.Item class="br-menu-item" closeOnSelect={false}
                      disabled={options.pluginViewCatalogLoading()}
                      onSelect={() => void options.refreshCatalog()}>
                      {PLUGIN_VIEW_CATALOG_RETRY_LABEL}
                    </DropdownMenu.Item>
                  </>}
                </Show>
                <For each={options.pluginViewCatalog()}>
                  {(view) => (
                    <DropdownMenu.Item class="br-menu-item"
                      disabled={options.busy() || options.safeMode() || !options.installedAvailable()}
                      onSelect={() => {
                        setOpen(false);
                        options.openPluginViewConsent(view);
                      }}>
                      <div class="workspace-view-menu__copy">
                        <DropdownMenu.ItemLabel as="strong">{view.title}</DropdownMenu.ItemLabel>
                        <DropdownMenu.ItemDescription class="workspace-view-menu__description">
                          {view.description}
                          <small>{view.pluginName} · {view.pluginVersion}</small>
                        </DropdownMenu.ItemDescription>
                      </div>
                    </DropdownMenu.Item>
                  )}
                </For>
              </DropdownMenu.Group>
            </Show>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu>
    );
  }

  return {
    View: WorkspaceViewMenu,
    close: () => setOpen(false),
  };
}
