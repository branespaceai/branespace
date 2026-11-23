import { isWorkspaceAppVersion } from "../../contracts/plugins/pluginViews";
import { Button } from "@brane-uikit";
import { For, Show, onCleanup } from "solid-js";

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

interface PluginWorkspaceViewPaneProps {
  readonly pending?: readonly PendingMemoryForget[];
  readonly onRetry?: (key: string) => void;
  readonly instance: PluginWorkspaceViewInstance;
  readonly active: boolean;
  readonly onAuthorize: () => void;
  readonly onClose: () => void;
  readonly onMountTarget: (target: HTMLDivElement | undefined) => void;
  readonly onToggleConversation?: () => void;
  readonly conversationOpen?: boolean;
}

/**
 * Host-owned consent and mount surface. Executable plugin bytes never enter
 * this component; the controller may mount only after the exact-release
 * consent action is taken.
 */
export function PluginWorkspaceViewPane(props: PluginWorkspaceViewPaneProps) {
  onCleanup(() => props.onMountTarget(undefined));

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
      <Show when={props.instance.state === "mounted" && props.instance.view.agentAccess && props.onToggleConversation}>
        <div class="workspace-plugin-pane__agent">
          <Button variant="secondary" type="button" aria-expanded={props.conversationOpen === true}
            onClick={() => props.onToggleConversation?.()}>
            {props.conversationOpen ? "Hide conversation" : "Open conversation"}
          </Button>
        </div>
      </Show>
      <Show when={props.instance.state === "mounted" && (props.pending?.length ?? 0) > 0}>
        <aside class="workspace-plugin-pane__status" aria-label="Uncertain forget requests">
          <p>An earlier forget request may have completed. Reconciliation uses its original identity.</p>
          <For each={props.pending}>{(item) => <div><p>{item.text}</p>
            <Button variant="secondary" type="button" class="ui-action" onClick={() => props.onRetry?.(item.key)}>Retry / reconcile</Button>
          </div>}</For>
        </aside>
      </Show>
      <Show when={props.instance.state === "consent"}>
        <PluginViewConsent
          instanceId={props.instance.id}
          view={props.instance.view}
          onAuthorize={props.onAuthorize}
          onClose={props.onClose}
        />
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
        hidden={
          props.instance.state === "consent" ||
          props.instance.state === "failed"
        }
        ref={(element) => props.onMountTarget(element)}
      />
    </section>
  );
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

        <PluginViewCoordinate view={props.view} detailed />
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
        <section>
          <h4>Granted record bridge</h4>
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
        </section>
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
          <section><h4>Declared plugin operations</h4><ul>
            <For each={props.view.operationAccess}>{(operation) => <li>
              <strong>{operation.operationId}</strong><code>{operation.capabilityName}</code>
              <code>{operation.contractReference.contractId}</code>
              <code>{operation.contractReference.contractDigest}</code>
            </li>}</For>
          </ul><p>Opening this view grants no effect permission. Operations remain subject to host confirmation and current capability policy.</p></section>
        </Show>
      </Show>
    </div>
  );
}
