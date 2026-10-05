import { render } from "solid-js/web";
import type { FrontendContributionModule } from "../../composition/contracts";
import type { SchedulerOperations } from "../../contracts/agents/scheduling";
import type { RunRequestControlsSource } from "../../contracts/agents/runRequestControls";
import { SchedulerView } from "./SchedulerView";

export function createScheduledModule(options: {
  operations?: SchedulerOperations; runControls?: RunRequestControlsSource;
  onOpenConversation(sessionId: string, title: string): void;
}): FrontendContributionModule {
  return { apiVersion: 1, activate: () => ({ dispose() {}, createView: (_, context) => ({ kind: "dom", dispose() {},
    mount(container) { context.setTitle("Scheduled"); const dispose = render(() => <SchedulerView {...options} />, container); return { dispose }; },
  }) }) };
}
