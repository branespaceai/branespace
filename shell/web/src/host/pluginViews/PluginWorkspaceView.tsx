import { For, Show, onCleanup } from "solid-js";

import type { PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import { UiLoadingIndicator } from "../ui/UiPrimitives";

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
}

interface PluginWorkspaceViewPaneProps {
  readonly instance: PluginWorkspaceViewInstance;
  readonly active: boolean;
  readonly onAuthorize: () => void;
  readonly onClose: () => void;
  readonly onMountTarget: (target: HTMLDivElement | undefined) => void;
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
      <Show when={props.instance.state === "loading"}>
        <UiLoadingIndicator
          class="workspace-plugin-pane__status"
          label={`Opening ${props.instance.view.title} in its isolated frame…`}
          variant="linear"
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
          <button type="button" class="ui-action" onClick={props.onClose}>
            Close view
          </button>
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
            an isolated browser frame. It receives only the record operations
            listed below. The frame reduces authority; it is not a confidentiality
            or availability boundary for code you do not trust.
          </p>
        </div>

        <PluginViewCoordinate view={props.view} detailed />
      </div>

      <div class="plugin-view-consent__actions">
        <button
          type="button"
          class="ui-action ui-action--primary"
          onClick={props.onAuthorize}
        >
          Authorize exact release and open
        </button>
        <button type="button" class="ui-action" onClick={props.onClose}>
          Cancel
        </button>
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
          <h4>Executable assets</h4>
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
      </Show>
    </div>
  );
}
