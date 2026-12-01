"""Review the exact local conversation relevance grants on a synthetic test home."""

from tools.web_shell.acceptance.onboarding_system_ui import ProductUi, close_system, open_system
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError

_PANEL = "#system-panel-permissions:not([hidden])"
_ROW = (
    f"{_PANEL} [role='tabpanel']:not([hidden]) "
    "tr[data-source-plugin-id='ai.branespace.core.conversations']"
)
_DIALOG = ".br-dialog-window:has(button[aria-label='Close permission details'])"
_FIELDS = """
const windows = [...document.querySelectorAll(arguments[0])];
if (windows.length !== 1) return null;
const facts = {};
for (const row of windows[0].querySelectorAll('table[aria-label="Permission details"] tr')) {
  const name = row.querySelector('th')?.textContent?.trim();
  if (!name || Object.hasOwn(facts, name)) return null;
  facts[name] = row.querySelector('td')?.textContent?.trim();
}
return facts;
"""


def authorize_conversation_relevance(ui: ProductUi, *, embedding_model: str) -> None:
    """Grant the three reviewed local scopes, with their current recipient and source."""
    endpoint = "ai.branespace.provider.ollama.embedding"
    vector = "ai.branespace.relevance.local_vector"
    local_source = {
        "Source authority": "ai.branespace.core.conversations/local",
        "Data location": "local",
    }
    open_system(ui)
    ui.click("#system-tab-permissions")
    for category, decisions in (
        (
            "Semantic indexing",
            (
                (
                    {
                        "Relevance module": vector,
                        "Embedding provider": endpoint,
                        "Embedding model": embedding_model,
                        "Embedding data sharing": "This device",
                        "Status": "Model permission needed",
                    },
                    "Authorize embedding model",
                    "Confirm model access",
                ),
                (
                    {
                        **local_source,
                        "Index destination": vector + ".query",
                        "Index data sharing": "This device",
                        "Embedding recipient": endpoint,
                        "Embedding data sharing": "This device",
                        "Status": "Permission needed",
                    },
                    "Authorize host-managed indexing",
                    "Confirm indexing authority",
                ),
            ),
        ),
        (
            "Conversation relevance",
            (
                (
                    {
                        **local_source,
                        "Ranking destination": vector + ".query",
                        "Data sharing": "This device",
                        "Status": "Permission needed",
                    },
                    "Authorize exact route",
                    "Confirm authorization",
                ),
            ),
        ),
    ):
        ui.driver.click(ui.wait_control(f"{_PANEL} [role=tab]", text=category))
        ui.click(f"{_ROW} button[aria-label='Review permission']")
        for facts, action, confirm in decisions:
            control = ui.wait_control(f"{_DIALOG} button", text=action)
            _require_scope(ui.driver.execute_script(_FIELDS, arguments=(_DIALOG,)), facts)
            ui.driver.click(control)
            confirmation = ui.wait_control(f"{_DIALOG} button", text=confirm)
            _require_scope(ui.driver.execute_script(_FIELDS, arguments=(_DIALOG,)), facts)
            ui.driver.click(confirmation)
        ui.click(f"{_DIALOG} button[aria-label='Close permission details']")
        ui.wait_attribute(_ROW, "data-state", frozenset({"authorized"}))
    close_system(ui)


def _require_scope(observed: object, expected: dict[str, str]) -> None:
    if type(observed) is not dict or any(
        observed.get(key) != value
        for key, value in {"Module": "Core Conversations", **expected}.items()
    ):
        raise WebShellAcceptanceError("Spatial conversation permission recipient or scope changed")
