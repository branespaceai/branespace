import { isWorkspaceAppVersion } from "../../contracts/plugins/pluginViews";
import { Accordion, Button, DialogWindow, Icon } from "@brane-uikit";
import { For, Show, onCleanup, type JSX } from "solid-js";

import type { PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import { UiLoadingIndicator } from "../ui/UiPrimitives";
import type { PendingMemoryForget } from "./pluginOperationHost";
import type { LiveAppDocument } from "../workspace/appAgent/liveAppDocument";

export type PluginWorkspaceViewState =
  | "consent"
  | "loading"
  | "mounted"
  | "failed";

export interface PluginWorkspaceViewInstance {
  readonly id: string;
  readonly view: PluginViewTypeDescriptor;
  readonly state: PluginWorkspaceViewState;
  readonly error?: string;
  readonly document?: LiveAppDocument;
}

interface PluginViewProps {
  readonly pending?: readonly PendingMemoryForget[];
  readonly onRetry?: (key: string) => void;
  readonly instance: PluginWorkspaceViewInstance;
  readonly onAuthorize: () => void;
  readonly onClose: () => void;
  readonly onMountTarget: (target: HTMLDivElement | undefined) => void;
}

/**
 * Host-owned consent and mount surface. Executable plugin bytes never enter
 * this component; the controller may mount only after the exact-release
 * consent action is taken.
 */
export function PluginWorkspaceViewPane(props: PluginViewProps & { readonly active: boolean }) {
  return (
    <section
      id={`workspace-panel-${props.instance.id}`}
      class="workspace-pane workspace-plugin-pane"
      classList={{
        "workspace-plugin-pane--consent": props.instance.state === "consent",
      }}
      role="tabpanel"
      aria-label={props.instance.view.title}
      aria-labelledby={`workspace-tab-${props.instance.id}`}
      hidden={!props.active}
      aria-busy={props.instance.state === "loading"}
    >
      <Show when={props.instance.state === "consent"}>
        <PluginViewConsent
          instanceId={props.instance.id}
          view={props.instance.view}
          onAuthorize={props.onAuthorize}
          onClose={props.onClose}
        />
      </Show>
      <PluginViewRuntime {...props} />
    </section>
  );
}

export function PluginModuleViewDialog(props: PluginViewProps) {
  const view = () => props.instance.view;
  const consent = () => props.instance.state === "consent";
  return <DialogWindow class="module-view-dialog" bodyClass="module-view-dialog__body"
    title={consent() ? `Open ${view().title}?` : view().title}
    description={`${view().pluginName} · Version ${view().pluginVersion}`}
    fill={props.instance.state === "loading" || props.instance.state === "mounted"}
    closeLabel={`Close ${view().title}`} onClose={props.onClose}
    footer={consent() && <div class="br-dialog__actions">
      <Button variant="secondary" type="button" onClick={props.onClose}>Cancel</Button>
      <Button variant="primary" type="button" onClick={props.onAuthorize}>Authorize and open</Button>
    </div>}>
    <Show when={consent()}>
      <p>{view().description}</p>
      <p class="plugin-view-consent__warning">
        Only open views from modules you trust. This installed code runs in an isolated frame.
        It can receive the data listed here. Untrusted code could expose that data or disrupt the Shell.
      </p>
      <div class="plugin-view-coordinate"><PluginViewAccess view={view()} /></div>
      <Accordion class="br-accordion" collapsible>
        <Accordion.Item class="br-accordion__item" value="release">
          <Accordion.Header class="br-accordion__heading"><Accordion.Trigger class="br-accordion__trigger">
            Installed release details<Icon name="plus" />
          </Accordion.Trigger></Accordion.Header>
          <Accordion.Content class="br-accordion__content">
            <PluginViewCoordinate view={view()} detailed />
          </Accordion.Content>
        </Accordion.Item>
      </Accordion>
    </Show>
    <PluginViewRuntime {...props} />
  </DialogWindow>;
}

function PluginViewRuntime(props: PluginViewProps) {
  onCleanup(() => props.onMountTarget(undefined));
  return <>
    <Show when={props.instance.state === "mounted" && (props.pending?.length ?? 0) > 0}>
      <aside class="workspace-plugin-pane__status" aria-label="Uncertain forget requests">
        <p>An earlier forget request may have completed. Reconciliation uses its original identity.</p>
        <For each={props.pending}>{(item) => <div><p>{item.text}</p>
          <Button variant="secondary" type="button" class="ui-action" onClick={() => props.onRetry?.(item.key)}>Retry / reconcile</Button>
        </div>}</For>
      </aside>
    </Show>
    <Show when={props.instance.state === "loading"}>
      <UiLoadingIndicator
        class="workspace-plugin-pane__loading"
        label={`Opening ${props.instance.view.title}…`}
        variant="circular"
      />
    </Show>
    <Show when={props.instance.state === "failed"}>
      <div
        class="workspace-plugin-pane__failure"
        role="alert"
      >
        <h3>{props.instance.view.title} closed</h3>
        <p>
          {props.instance.error ??
            "The installed view could not be proven current and ready."}
        </p>
        <Button variant="secondary" type="button" class="ui-action" onClick={props.onClose}>
          Close view
        </Button>
      </div>
    </Show>
    <div
      class="workspace-plugin-pane__mount"
      aria-busy={props.instance.state === "loading"}
      hidden={
        props.instance.state === "consent" ||
        props.instance.state === "failed"
      }
      ref={(element) => props.onMountTarget(element)}
    />
  </>;
}

interface PluginViewConsentProps {
  readonly instanceId: string;
  readonly view: PluginViewTypeDescriptor;
  readonly onAuthorize: () => void;
  readonly onClose: () => void;
}

function PluginViewConsent(props: PluginViewConsentProps) {
  return (
    <article
      class="plugin-view-consent"
      aria-labelledby={`plugin-view-consent-title-${props.instanceId}`}
    >
      <div class="plugin-view-consent__details">
        <div class="plugin-view-consent__copy">
          <p class="workspace-eyebrow">Installed module view</p>
          <h3 id={`plugin-view-consent-title-${props.instanceId}`}>
            Open {props.view.title}?
          </h3>
          <p>{props.view.description}</p>
          <p class="plugin-view-consent__warning">
            Authorizing loads this exact installed release as executable code in
            an isolated browser frame. It receives only the declared operations
            listed below. The frame reduces authority; it is not a confidentiality
            or availability boundary for code you do not trust.
          </p>
        </div>

        <PluginViewCoordinate view={props.view} detailed>
          <PluginViewAccess view={props.view} />
        </PluginViewCoordinate>
      </div>

      <div class="plugin-view-consent__actions">
        <Button variant="primary"
          type="button"
          class="ui-action ui-action--primary"
          onClick={props.onAuthorize}
        >
          Authorize exact release and open
        </Button>
        <Button variant="secondary" type="button" class="ui-action" onClick={props.onClose}>
          Cancel
        </Button>
      </div>
    </article>
  );
}

export function PluginViewInfo(props: {
  readonly view: PluginViewTypeDescriptor;
}) {
  return <PluginViewCoordinate view={props.view} detailed={false} />;
}

function PluginViewCoordinate(props: {
  readonly view: PluginViewTypeDescriptor;
  readonly detailed: boolean;
  readonly children?: JSX.Element;
}) {
  return (
    <div class="plugin-view-coordinate">
      <dl>
        <dt>Module</dt>
        <dd>{props.view.pluginName}</dd>
        <dt>Plugin id</dt>
        <dd><code>{props.view.declaringPluginId}</code></dd>
        <dt>Version</dt>
        <dd>{props.view.pluginVersion}</dd>
        <dt>View type</dt>
        <dd><code>{props.view.viewTypeId}</code></dd>
        <dt>Activation revision</dt>
        <dd>{props.view.activationLifecycleRevision}</dd>
        <dt>Manifest</dt>
        <dd><code>{props.view.manifestDigest}</code></dd>
        <dt>Runtime</dt>
        <dd><code>{props.view.runtimeArtifactRevision}</code></dd>
        <dt>View declaration</dt>
        <dd><code>{props.view.declarationDigest}</code></dd>
      </dl>
      <Show when={props.detailed}>
        <section>
          <h4>Packaged assets</h4>
          <ul>
            <For each={props.view.assets}>
              {(asset) => (
                <li>
                  <strong>{asset.role}</strong>
                  <code>{asset.path}</code>
                  <span>{asset.sizeBytes.toLocaleString()} bytes</span>
                  <code>{asset.contentDigest}</code>
                </li>
              )}
            </For>
          </ul>
        </section>
        <Show when={props.view.operationAccess?.length}>
          <section>
            <h4>Operation contracts</h4>
            <ul><For each={props.view.operationAccess}>{operation => <li>
              <strong>{operation.operationId}</strong>
              <code>{operation.contractReference.contractId}</code>
              <code>{operation.contractReference.contractDigest}</code>
            </li>}</For></ul>
          </section>
        </Show>
      </Show>
      {props.children}
    </div>
  );
}

function PluginViewAccess(props: { readonly view: PluginViewTypeDescriptor }) {
  return <>
    <Show when={props.view.recordAccess.length > 0}><section>
      <h4>Record access</h4>
      <ul>
        <For each={props.view.recordAccess}>
          {(access) => (
            <li>
              <code>{access.recordTypeId}</code>
              <span>{access.operations.join(", ")}</span>
              <code>{access.declarationDigest}</code>
            </li>
          )}
        </For>
      </ul>
    </section></Show>
    <Show when={isWorkspaceAppVersion(props.view.bridgeVersion)}>
      <section>
        <h4>Files on your computer</h4>
        <Show when={(props.view.fileAccess?.length ?? 0) > 0} fallback={<p>This view cannot request file actions.</p>}>
          <ul><For each={props.view.fileAccess}>{action => <li>{action === "open" ? "Open a file you choose" : action === "save" ? "Save a document to a file you choose" : "Export a copy to a file"}</li>}</For></ul>
          <p>You confirm each action in Branespace. Files stay on your selected filesystem; saving does not add them to artifact storage.</p>
        </Show>
        <Show when={props.view.workerAccess}>
          <h4>Background calculations</h4>
          <p>This view may use browser workers while it is open. They can consume computer resources and end when the view closes.</p>
        </Show>
      </section>
    </Show>
    <Show when={props.view.bridgeVersion === 2 || isWorkspaceAppVersion(props.view.bridgeVersion)}>
      <section><h4>What this view can request</h4><ul>
        <For each={props.view.operationAccess}>{(operation) => <li>
          <strong>{operation.operationId}</strong><code>{operation.capabilityName}</code>
        </li>}</For>
      </ul><p>Branespace checks access for each request and asks you to confirm changes.</p></section>
    </Show>
  </>;
}
