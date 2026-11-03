import type { PendingInput } from "../../../contracts/agents/pendingInputs";

/** Closed presentation of Core's hold reasons; a hold is not an approval request. */
export function heldFeedback(item: PendingInput): { label: string; explanation: string } {
  switch (item.reason) {
    case "routing_failed": return { label: "Could not start",
      explanation: "The routed request stopped before a chat response could start. Check the router configuration and the destination profiles’ availability and permissions in Settings → Profiles." };
    case "routing_cancelled": return { label: "Routing cancelled",
      explanation: "Routing was cancelled before a chat response could start." };
    case "turn_failed": return { label: "Run failed",
      explanation: "The run failed. Check its response and activity before submitting again; some actions may already have completed." };
    case "turn_cancelled": return { label: "Run cancelled",
      explanation: "The run was cancelled. Check its response and activity before submitting again; some actions may already have completed." };
    case "update_not_delivered": return { label: "Update not delivered",
      explanation: "The current run ended before it could receive this update." };
    case "prepared_refused": return { label: "Could not start",
      explanation: "The saved request could not pass its current startup checks. Review the selected profile before submitting again." };
    default: return { label: "Outcome unknown",
      explanation: "Branespace could not confirm the outcome of this request. Check the conversation before submitting again to avoid repeating work." };
  }
}
