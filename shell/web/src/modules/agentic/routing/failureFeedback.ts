export function routerFailureFeedback(reason: string | null) {
  switch (reason) {
    case "routing_target_storage_busy":
      return { label: "Storage busy", explanation: "The selected profile timed out waiting for database access. It did not start a turn. You can submit the prompt again." };
    case "routing_storage_busy":
      return { label: "Storage busy", explanation: "The router timed out waiting for database access before choosing a profile for this prompt." };
    case "routing_unavailable":
      return { label: "Router unavailable", explanation: "The router stopped before choosing a destination for this prompt." };
    case "routing_classifier_unavailable":
      return { label: "Routing stopped", explanation: "The router could not get a decision from its routing model. No destination profile started a turn." };
  }
}
