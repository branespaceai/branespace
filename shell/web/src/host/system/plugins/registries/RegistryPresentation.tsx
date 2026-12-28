import { Button, DialogWindow, Icon, NumberField } from "@brane-uikit";
import type { JSX } from "solid-js";
import { For, Show, createEffect, createSignal } from "solid-js";

import { UiAlert, UiLoadingIndicator } from "../../../ui/UiPrimitives";
import type { PluginRegistrySource } from "../../../../contracts/plugins/pluginRegistry";
import type { RegistryManagerController } from "./registryManagerController";
import { PluginCard } from "../manager/pluginLifecyclePresentation";
import { RegistryPluginDetailsDialog, type PluginCatalogDetail } from "../manager/PluginDetailsDialog";

interface RegistrySubdialogProps {
  readonly title: string;
  readonly description: string;
  readonly danger?: boolean;
  readonly wide?: boolean;
  readonly onClose: () => void;
  readonly children: JSX.Element;
}

function RegistryIcon() {
  return (
    <span class="registry-source-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24">
        <ellipse cx="12" cy="6" rx="7" ry="3" />
        <path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6" />
      </svg>
    </span>
  );
}

function RegistrySubdialog(props: RegistrySubdialogProps) {
  return <DialogWindow class="registry-subdialog-layer registry-subdialog" title={props.title}
    description={props.description} closeLabel={`Close ${props.title}`}
    size={props.wide ? "large" : "medium"} bodyClass="registry-subdialog__content" onClose={props.onClose}>
    {props.children}
  </DialogWindow>;
}

function InfoIcon() {
  return <Icon name="info" />;
}

function RefreshIcon() {
  return <Icon name="reset" />;
}

export {
  InfoIcon,
  RefreshIcon,
  RegistryIcon,
  RegistrySubdialog,
};

export function RegistryPriorityField(props: {
  readonly value: string;
  readonly onChange: (value: string) => void;
  readonly disabled: boolean;
}) {
  return <NumberField class="br-field br-number" value={props.value} onChange={props.onChange}
    minValue={0} maxValue={1000} step={1} format={false} disabled={props.disabled}>
    <NumberField.Label class="br-label">Priority</NumberField.Label>
    <div class="br-number__control">
      <NumberField.DecrementTrigger class="br-number__step" aria-label="Decrease registry priority">
        <Icon name="minus" />
      </NumberField.DecrementTrigger>
      <NumberField.Input class="br-number__input" />
      <NumberField.IncrementTrigger class="br-number__step" aria-label="Increase registry priority">
        <Icon name="plus" />
      </NumberField.IncrementTrigger>
    </div>
  </NumberField>;
}

export function RegistryEditFields(props: { manager: RegistryManagerController }) {
  const {
    busy, editDisplayName, setEditDisplayName, editPriority, setEditPriority, editEnabled, setEditEnabled,
  } = props.manager;
  return (
    <>
      <label>
        <span>Display name</span>
        <input class="br-input"
          aria-label="Registry display name"
          value={editDisplayName()}
          disabled={busy()}
          onInput={(event) => setEditDisplayName(event.currentTarget.value)}
        />
      </label>
      <RegistryPriorityField value={editPriority()} onChange={setEditPriority} disabled={busy()} />
      <label class="registry-checkbox registry-source-edit__wide">
        <input class="br-native-choice"
          aria-label="Registry enabled"
          type="checkbox"
          checked={editEnabled()}
          disabled={busy()}
          onChange={(event) => setEditEnabled(event.currentTarget.checked)}
        />
        Enabled for catalog browsing
      </label>
    </>
  );
}

export function RegistryRootReview(props: { manager: RegistryManagerController; source: PluginRegistrySource }) {
  return <Show when={!props.source.acquisitionAvailable}>
    <p>Confirm this registry’s signing root before installing its plugins.</p>
    <Show when={props.manager.packageRoot()} fallback={
      <Button variant="secondary" disabled={props.manager.busy()}
        onClick={() => void props.manager.checkPackageRoot(props.source)}>Check package signing root</Button>
    }>{(root) => <section aria-label="Confirm registry signing root">
      <p>Compare this fingerprint with the one provided by the registry owner. Trusting it allows this registry to supply plugin code.</p>
      <code style={{ "overflow-wrap": "anywhere" }}>{root().rootSha256}</code>
      <Button variant="primary" disabled={props.manager.busy() || props.source.revision !== root().sourceRevision}
        onClick={() => void props.manager.trustPackageRoot(props.source)}>Trust this signing root</Button>
    </section>}</Show>
  </Show>;
}

export function RegistryCatalogDialog(props: { manager: RegistryManagerController; localInstallLabels?: ReadonlyMap<string, string> }) {
  const { dialogKind, dialogSource, closeDialog, catalog, catalogLoading, catalogError, catalogQuery, query, setQuery, browseSource } = props.manager;
  const [selectedPlugin, setSelectedPlugin] = createSignal<PluginCatalogDetail>();
  const canSearch = () => !props.manager.busy() && (!catalogLoading() || query().trim() !== catalogQuery());

  function changePage(page: number) {
    const source = dialogSource();
    if (source && !catalogLoading()) void browseSource(source, page, catalogQuery());
  }

  createEffect(() => {
    const detail = selectedPlugin();
    if (detail && (dialogKind() !== "catalog" || detail.source.sourceId !== dialogSource()?.sourceId
      || !catalog()?.items.includes(detail.item))) setSelectedPlugin(undefined);
  });
  return (
    <Show when={dialogKind() === "catalog" && dialogSource()}>
      {(source) => (
        <RegistrySubdialog
          title={`${source().displayName} catalog`}
          description="Browse published releases and install them into this Branespace."
          wide
          onClose={() => { if (!props.manager.busy()) closeDialog(); }}
        >
          <Show when={props.manager.error()}>{(text) => <UiAlert severity="error" role="alert">{text()}</UiAlert>}</Show>
          <Show when={props.manager.status()}>{(text) => <UiAlert severity="success" role="status">{text()}</UiAlert>}</Show>
          <RegistryRootReview manager={props.manager} source={source()} />
          <form class="registry-catalog-search" onSubmit={(event) => { event.preventDefault(); if (canSearch()) void browseSource(source()); }}>
            <label>
              <span>Search catalog</span>
              <input class="br-input" value={query()} onInput={(event) => setQuery(event.currentTarget.value)} />
            </label>
            <Button variant="secondary" class="system-action" type="submit" disabled={!canSearch()}>Search</Button>
          </form>
          <Show when={catalogError()}>
            {(text) => <UiAlert severity="error" title="Catalog could not be loaded" role="alert">
              <p>{text()}</p><p>{catalog()
                ? "Check that the registry is running, then try the page again."
                : "Check that the registry is running, then use Search to retry. You can close this window and continue setup."}</p>
            </UiAlert>}
          </Show>
          <Show when={catalogLoading()}>
            <UiLoadingIndicator
              class="registry-catalog__loading"
              label="Loading catalog from Core…"
              variant="linear"
            />
          </Show>
          <Show when={catalog()}>
            {(page) => (
              <section class="registry-catalog" aria-label="Registry catalog results" aria-busy={catalogLoading()}>
                <div class="registry-catalog__summary">
                  <strong>{page().total} {page().total === 1 ? "plugin" : "plugins"}</strong>
                  <nav class="registry-manager__actions" aria-label="Catalog pages">
                    <span role="status">{page().page > page().totalPages
                      ? `Page ${page().page} is no longer available`
                      : `Page ${page().page} of ${page().totalPages}`}</span>
                    <Show when={page().totalPages > 1 || page().page > 1}>
                      <Button variant="secondary" size="small" type="button" aria-label="Previous page"
                        disabled={props.manager.busy() || page().page <= 1} aria-disabled={catalogLoading() || undefined}
                        onClick={() => changePage(Math.min(page().page - 1, page().totalPages))}>Previous</Button>
                      <Button variant="secondary" size="small" type="button" aria-label="Next page"
                        disabled={props.manager.busy() || page().page >= page().totalPages} aria-disabled={catalogLoading() || undefined}
                        onClick={() => changePage(page().page + 1)}>Next</Button>
                    </Show>
                  </nav>
                </div>
                <Show when={page().total === 0}><p>No plugins match this search.</p></Show>
                <div class="plugin-grid">
                  <For each={page().items}>
                    {(plugin) => (
                      <PluginCard pluginId={plugin.pluginId} name={plugin.displayName} summary={plugin.summary}
                        release={<>
                          <span class="plugin-version">v{plugin.currentVersion} · {plugin.releaseChannel}</span>
                          <Show when={props.localInstallLabels?.get(plugin.pluginId)}>{(label) =>
                            <span class="plugin-version">{label()}</span>
                          }</Show>
                        </>}
                        onOpen={(origin) => { origin.focus(); setSelectedPlugin({ item: plugin, source: source() }); }} />
                    )}
                  </For>
                </div>
              </section>
            )}
          </Show>
          <Show when={selectedPlugin()}>{(detail) =>
            <RegistryPluginDetailsDialog detail={{ ...detail(), source: source() }}
              busy={props.manager.busy()} error={props.manager.error()} status={props.manager.status()}
              onInstall={props.manager.canInstall() ? () => void props.manager.installCatalogPlugin(source(), detail().item) : undefined}
              onClose={() => {
                if (props.manager.busy()) return;
                props.manager.dismissInstallation();
                setSelectedPlugin(undefined);
              }} />
          }</Show>
          <div class="registry-subdialog__actions">
            <Button variant="secondary" class="system-action" type="button" disabled={props.manager.busy()} onClick={closeDialog}>Close</Button>
          </div>
        </RegistrySubdialog>
      )}
    </Show>
  );
}
