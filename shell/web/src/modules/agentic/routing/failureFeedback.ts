export function routerFailureFeedback(reason: string | null) {
  switch (reason) {
    case "routing_target_storage_busy":
      return { label: "Storage busy", explanation: "The selected profile timed out waiting for database access. It did not start a turn. You can submit the prompt again." };
    case "routing_storage_busy":
      return { label: "Storage busy", explanation: "The router ran out of time waiting for database access to check this prompt’s permissions." };
    case "routing_unavailable":
      return { label: "Router unavailable", explanation: "The router stopped before choosing a destination for this prompt." };
  }
}
