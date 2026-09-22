import { SystemAgendaDialog } from "../ui/SystemAgendaDialog";

export function AboutDialog(props: { onClose(): void }) {
  return <SystemAgendaDialog
    title="About branespace.ai"
    description="Modular Intelligence. Unified Experience."
    closeLabel="Close About"
    size="small"
    onClose={props.onClose}
  >
    <div class="about-dialog">
      <img class="about-dialog__logo" src="/branespace-logo.png"
        alt="branespace.ai" width={1502} height={848} decoding="async" />
      <p class="about-dialog__description">
        A local-first, plugin-native AI operating space for agents, models,
        memory, and your work.
      </p>
      <dl class="about-dialog__details">
        <div><dt>Version</dt><dd>{import.meta.env.BRANESPACE_VERSION}</dd></div>
        <div><dt>License</dt><dd>
          <a href="https://github.com/branespaceai/branespace/blob/main/LICENSE"
            target="_blank" rel="noopener noreferrer">AGPL-3.0-only</a>
        </dd></div>
      </dl>
      <nav class="about-dialog__links" aria-label="Project links">
        <a href="https://github.com/branespaceai" target="_blank" rel="noopener noreferrer">GitHub organization</a>
        <a href="https://github.com/branespaceai/branespace" target="_blank" rel="noopener noreferrer">Source code</a>
      </nav>
      <section class="about-dialog__websites" aria-label="Project websites">
        <p class="about-dialog__coming-soon">Websites · Coming soon</p>
        <nav class="about-dialog__links" aria-label="Project websites">
          <a href="https://branespace.ai" target="_blank" rel="noopener noreferrer">Website</a>
          <a href="https://docs.branespace.ai" target="_blank" rel="noopener noreferrer">Documentation</a>
          <a href="https://registry.branespace.ai" target="_blank" rel="noopener noreferrer">Plugin registry</a>
        </nav>
      </section>
    </div>
  </SystemAgendaDialog>;
}
