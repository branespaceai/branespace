import type { PendingInput } from "../../../contracts/agents/pendingInputs";
import { routerFailureFeedback } from "../routing/failureFeedback";
import { turnInterruption } from "../workspace/feedback";

/** Closed presentation of Core's hold reasons; a hold is not an approval request. */
export function heldFeedback(item: PendingInput): { label: string; explanation: string } {
  const interruption = turnInterruption(item.reason);
  if (interruption) return interruption;
  const routing = routerFailureFeedback(item.reason);
  if (routing) return routing;
  switch (item.reason) {
    case "skill_reference_invalid": return { label: "Check skills",
      explanation: "This prompt did not start a turn. Copy it to the composer and choose up to 16 available skills from the suggestions or remove the reference." };
    case "profile_preparation_storage_busy": return { label: "Storage busy",
      explanation: "The profile timed out waiting for database access before starting this turn. You can submit the prompt again." };
    case "routing_target_files_unsupported": return { label: "Text-only profile",
      explanation: "This prompt includes files. The selected profile accepts text only. You can use the prompt as text or choose a profile that accepts files." };
    case "routing_target_file_required": return { label: "File required",
      explanation: "The selected profile needs a file with this prompt. Attach a file or choose a profile that accepts text alone." };
    case "routing_catalog_tools_changed": return { label: "Tool review needed",
      explanation: "The selected profile needs an updated tool selection. No chat request was sent to that profile. In Settings → Profiles, review and save the updated tools, then review the profile’s permissions." };
    case "routing_catalog_authorization_required": return { label: "Tool permission needed",
      explanation: "The selected destination profile needs permission to refresh its connection’s tool list. No chat request was sent to that profile. Review the connection’s Tools setup in Settings → Profiles." };
    case "routing_catalog_unavailable": return { label: "Tool list unavailable",
      explanation: "The selected destination profile’s tool list could not be prepared or verified. No chat request was sent to that profile. Check the connection’s status and Tools setup in Settings → Profiles." };
    case "routing_catalog_preparation_expired": return { label: "Tool check timed out",
      explanation: "The selected destination profile’s tool check exceeded its time limit. No chat request was sent to that profile. Check the connection’s status and Tools setup in Settings → Profiles." };
    case "routing_catalog_outcome_unknown": return { label: "Tool refresh unconfirmed",
      explanation: "Your message stopped before reaching the selected profile. To check whether the tool list refreshed, open the connection’s Sign-in and tools tab." };
    case "routing_target_authorization_required": return { label: "Profile permission needed",
      explanation: "The selected destination profile needs permission for this message’s model, conversation context or tools. No chat request was sent to that profile. Review that destination’s permissions in Settings → Profiles." };
    case "routing_target_authorization_unavailable": return { label: "Permission check unavailable",
      explanation: "The selected destination profile’s permissions could not be checked. No chat request was sent to that profile. Refresh that destination’s permission review in Settings → Profiles." };
    case "routing_classifier_max_output_tokens": return { label: "Router output limit reached",
      explanation: "The routing model reached its output limit before choosing a destination. Review the router’s model and output limit in Settings → Profiles." };
    case "routing_failed": return { label: "Could not start",
      explanation: "The routed request stopped before a chat response could start. Check the router configuration and the destination profiles’ availability and permissions in Settings → Profiles." };
    case "routing_cancelled": return { label: "Routing cancelled",
      explanation: "Routing was cancelled before a chat response could start." };
    case "turn_failed": return { label: "Request stopped",
      explanation: "Check the conversation activity for steps that already completed before sending a new request." };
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
