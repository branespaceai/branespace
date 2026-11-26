const cards = ["Write release notes"];
let revision = 1;
let preview;

const list = document.createElement("ul");
const suggestion = document.createElement("p");
const accept = document.createElement("button");
const discard = document.createElement("button");
const undo = document.createElement("button");
accept.textContent = "Apply";
discard.textContent = "Discard";
undo.textContent = "Undo";
document.getElementById("branespace-plugin-root").append(list, suggestion, accept, discard, undo);
if (window.braneView.agent.openConversation) {
  const chat = document.createElement("button");
  chat.textContent = "Open conversation";
  chat.onclick = () => window.braneView.agent.openConversation();
  undo.after(chat);
}

function render() {
  list.replaceChildren(...cards.map(title => {
    const item = document.createElement("li");
    item.textContent = title;
    return item;
  }));
  suggestion.textContent = preview?.title ?? "";
  accept.hidden = discard.hidden = !preview;
  undo.disabled = cards.length <= 1 || Boolean(preview);
}

const live = window.braneView.agent.openDocument({
  label: "Work board",
  revision: () => String(revision),
  describe: () => ({ cards: [...cards] }),
  propose({ change }, call) {
    const title = change.trim();
    if (!title || title.length > 120) return { status: "invalid", reason: "Use a card title of 1 to 120 characters." };
    if (cards.length >= 24) return { status: "invalid", reason: "The board already has 24 cards." };
    if (cards.includes(title)) return { status: "invalid", reason: "A card already has that title." };
    preview = { id: call.previewId, revision: call.revision, title };
    render();
    return { status: "previewed" };
  },
  discardPreview(id) {
    if (preview?.id === id) {
      preview = undefined;
      render();
    }
  },
});

function finish() {
  live.finishPreview(preview.id);
  preview = undefined;
  render();
}
accept.onclick = () => {
  if (!preview) return;
  if (preview.revision === String(revision)) {
    cards.push(preview.title);
    revision++;
  }
  finish();
};
discard.onclick = () => { if (preview) finish(); };
undo.onclick = () => {
  if (!preview && cards.length > 1) { cards.pop(); revision++; render(); }
};
render();
