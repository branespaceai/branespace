import { createResource, onCleanup, Show } from "solid-js";
import { fetchAbout } from "../../bridge/operational/aboutClient";
import { SystemAgendaDialog } from "../ui/SystemAgendaDialog";
import { UiKeyValueTable } from "../ui/UiPrimitives";

export function AboutDialog(props: { onClose(): void }) {
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  const [about] = createResource(async () => {
    try { return await fetchAbout(controller.signal); }
    catch { return undefined; }
  });
  return <SystemAgendaDialog
    title="About branespace.ai"
    description="Modular Intelligence. Unified Experience."
    closeLabel="Close About"
    size="small"
    onClose={props.onClose}
  >
    <div class="about-dialog">
      {/* The logo kit draws the horizontal logo once for dark surfaces and once for light; CSS shows the one for this skin. */}
      <span class="about-dialog__logo">
        <img src="/branespace-unified-gradient-on-dark.svg" alt="branespace.ai"
          width={1440} height={300} decoding="async" draggable={false} />
        <img src="/branespace-unified-gradient-on-light.svg" alt=""
          width={1440} height={300} decoding="async" draggable={false} />
      </span>
      {/* The landing page's hero description, kept word for word. */}
      <p class="about-dialog__description">
        A personal, local-first AI operating space where plugins provide everything from new AI
        capabilities to complete applications. It is designed to keep your conversations, artifacts,
        agentic work, databases, and all data connected - even as models, memory systems, agentic
        harnesses, local or remote computing infrastructure, devices, MCPs, tools, channels, routers,
        and applications change. Any software can be delivered as a module: once installed, it plugs
        into a universal latent space and your whole AI stack, letting you compose working apps and
        features alongside the agentic AI conversations. It's open to everyone, from hobbyists to
        large-scale enterprises on private networks that require strong safety measures and a system
        of permissions.
      </p>
      <UiKeyValueTable label="Project details" compact>
        <Show when={about()?.packageVersion}>{(version) =>
          <tr><th scope="row">Installed package</th><td>{version()}</td></tr>
        }</Show>
        <tr><th scope="row">{about() ? "Core version" : "Web Shell version"}</th>
          <td>{about()?.version ?? import.meta.env.BRANESPACE_VERSION}</td></tr>
        <tr><th scope="row">License</th><td>
          <a href="https://github.com/branespaceai/branespace/blob/main/LICENSE"
            target="_blank" rel="noopener noreferrer">AGPL-3.0-only</a>
        </td></tr>
        <tr><th scope="row">Project</th><td><span class="about-dialog__links">
          <a href="https://github.com/branespaceai" target="_blank" rel="noopener noreferrer">GitHub organization</a>
          <a href="https://github.com/branespaceai/branespace" target="_blank" rel="noopener noreferrer">Source code</a>
        </span></td></tr>
        <tr><th scope="row">Websites</th><td><span class="about-dialog__links">
          <a href="https://branespace.ai" target="_blank" rel="noopener noreferrer">Website</a>
          <a href="https://docs.branespace.ai" target="_blank" rel="noopener noreferrer">Documentation</a>
          <a href="https://registry.branespace.ai" target="_blank" rel="noopener noreferrer">Plugin registry</a>
        </span></td></tr>
      </UiKeyValueTable>
    </div>
  </SystemAgendaDialog>;
}
