import { Button, Icon } from "@brane-uikit";
import { createMemo, Show } from "solid-js";
import type { ModelOption } from "../../contracts/agents/agentic";
import { agentModelCaution, agentModelHint, isSmallAgentModel, suggestAgentModel } from "./providerLabels";
import "./agent-model-guidance.css";

export function AgentModelGuidance(props: {
  models: readonly Pick<ModelOption, "modelId" | "modelAdvice">[];
  value: string;
  disabled: boolean;
  onChoose: (id: string) => void;
  fallback?: string;
}) {
  const suggested = createMemo(() => suggestAgentModel(props.models));
  const current = () => props.value.trim();
  const selected = () => props.models.find(m => m.modelId === current())?.modelAdvice;
  const caution = () => !!agentModelCaution(selected());
  const matches = () => !!suggested() && current() === suggested();
  const heading = () => matches() ? "Suggested for Agent"
    : isSmallAgentModel(selected()) ? "Limited Agent capabilities" : "Memory warning";
  const message = () => {
    if (selected()) return agentModelHint(selected());
    if (current() && suggested()) return "No size or memory estimate for this choice.";
    if (current() || !props.models.length) return props.fallback;
    if (suggested()) return "Choose a model or use the suggested one.";
    return props.models.every(m => isSmallAgentModel(m.modelAdvice))
      ? "Choose a model. These smaller models may have limited Agent capabilities. Review commands carefully."
      : "Choose a model. We couldn’t recommend one based on model size and available memory.";
  };
  return <Show when={message()}>
    <div class="agent-model-guidance br-caption" classList={{ "is-caution": caution() }}>
      <div role="status">
        <Show when={matches() || caution()}>
          <strong><Icon name={matches() ? "spark" : "info"} />
            <span>{heading()}<Show keyed when={selected()?.parameterCount}>
              {count => ` · ${Number((count / 1e9).toPrecision(3))}B parameters`}
            </Show></span>
          </strong>
        </Show>
        {message()} {matches() ? "You can choose another model." : ""}
      </div>
      <Show when={suggested() && !matches()}>
        <Button type="button" size="small" variant="secondary" disabled={props.disabled}
          onClick={() => props.onChoose(suggested())}>Use {suggested()}</Button>
      </Show>
    </div>
  </Show>;
}
