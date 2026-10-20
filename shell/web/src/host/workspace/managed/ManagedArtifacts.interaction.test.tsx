import { afterEach, describe, expect, test, vi } from "vitest";
import { createSignal } from "solid-js";
import { ManagedConversationError, type ManagedArtifactImport } from "../../../contracts/onboarding/managedConversations";
import { ManagedArtifacts } from "./ManagedArtifacts";
import { ManagedConversationWorkspace } from "./ManagedConversationWorkspace";
import { artifactJournal } from "./artifactJournal";
import { button, context, deferred, disposers, id, mount, operations, turnId } from "./managedFixtures";
import { downloadArtifactContent } from "../../../modules/agentic/artifacts/content/browserActions";

vi.mock("../../../modules/agentic/artifacts/content/browserActions", () => ({ downloadArtifactContent: vi.fn() }));
const material = { artifact_id: id, version_id: turnId, content_object_id: "a".repeat(64), content_size_bytes: 7 };
const file = () => new File(["private"], "private-name.txt", { type: "text/plain" });
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); localStorage.clear(); vi.clearAllMocks(); });
async function open() { await vi.waitFor(() => expect(button("File transfers")).toBeTruthy()); button("File transfers").click(); await vi.waitFor(() => expect(button("Upload file")).toBeTruthy()); }
function choose(selected = file()) {
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
  Object.defineProperty(input, "files", { configurable: true, value: [selected] }); input.dispatchEvent(new Event("change", { bubbles: true }));
}

describe("managed private file transfers", () => {
  test("confirmed file selectors survive receipt expiry and never supply download authority", async () => {
    const journal = artifactJournal(context); journal.retain(turnId); journal.confirm(turnId, material);
    const api = operations(); const bytes = new Blob(["private"], { type: "application/octet-stream" }); api.artifactContent.mockResolvedValue(bytes);
    mount(() => <ManagedArtifacts context={context} operations={api} onAuthenticationRequired={() => undefined} />); await open();
    expect(document.body.textContent).toContain("Saved file reference"); expect(api.artifactContent).not.toHaveBeenCalled();
    button("Download file").click(); await vi.waitFor(() => expect(downloadArtifactContent).toHaveBeenCalledWith(bytes, `artifact-${id}.bin`));
    expect(api.inspectArtifactImport).not.toHaveBeenCalled(); expect(api.importArtifact).not.toHaveBeenCalled();
    expect(Object.values(localStorage).join()).not.toContain(material.content_object_id);
    api.artifactContent.mockRejectedValue(new ManagedConversationError("authentication_required"));
    vi.mocked(downloadArtifactContent).mockClear(); button("Download file").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Download is unavailable"));
    expect(downloadArtifactContent).not.toHaveBeenCalled(); expect(journal.read()).toEqual([turnId]);
  });
  test("ordinary managed workspace uploads once and explicitly downloads current bytes", async () => {
    const api = operations(); api.importArtifact.mockResolvedValue({ artifact: material, duplicate: false });
    const content = new Blob(["private"], { type: "application/octet-stream" }); api.artifactContent.mockResolvedValue(content);
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await open(); choose();
    await vi.waitFor(() => expect(button("Download file")).toBeTruthy());
    expect(api.importArtifact).toHaveBeenCalledTimes(1);
    const reference = artifactJournal(context).read()[0]!;
    expect(api.importArtifact.mock.calls[0]!.slice(0, 2)).toEqual([id, reference]);
    expect(Object.values(localStorage).join()).not.toContain("private-name");
    button("Download file").click(); await vi.waitFor(() => expect(downloadArtifactContent).toHaveBeenCalledWith(content, `artifact-${id}.bin`));
    expect(api.artifactContent).toHaveBeenCalledExactlyOnceWith(id, id, turnId);
    button("Remove from this list").click(); expect(artifactJournal(context).read()).toEqual([]);
  });
  test("refresh restores only a reference and requires inspection without reimporting", async () => {
    artifactJournal(context).retain(turnId); const api = operations();
    api.inspectArtifactImport.mockResolvedValue({ operation_id: turnId, state: "confirmed", artifact: material });
    mount(() => <ManagedArtifacts context={context} operations={api} onAuthenticationRequired={() => undefined} />); await open();
    expect(api.inspectArtifactImport).not.toHaveBeenCalled(); expect(api.importArtifact).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain("Download file"); button("Check import").click();
    await vi.waitFor(() => expect(button("Download file")).toBeTruthy());
    expect(api.inspectArtifactImport).toHaveBeenCalledExactlyOnceWith(id, turnId);
    expect(api.importArtifact).not.toHaveBeenCalled();
  });
  test("an uncertain upload retains only its reference and inspection never repeats it", async () => {
    const api = operations(); api.importArtifact.mockRejectedValue(new ManagedConversationError("outcome_unknown"));
    mount(() => <ManagedArtifacts context={context} operations={api} onAuthenticationRequired={() => undefined} />); await open(); choose();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Upload was not confirmed"));
    const references = artifactJournal(context).read(); expect(references).toHaveLength(1);
    button("Check import").click(); await vi.waitFor(() => expect(document.body.textContent).toContain("remains unresolved"));
    expect(artifactJournal(context).read()).toEqual(references); expect(api.importArtifact).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).not.toContain("Remove from this list");
  });
  test("sign-out hides private controls and discards a late download", async () => {
    artifactJournal(context).retain(turnId); const api = operations(); const bytes = deferred<Blob>();
    api.inspectArtifactImport.mockResolvedValue({ operation_id: turnId, state: "confirmed", artifact: material }); api.artifactContent.mockReturnValue(bytes.promise);
    mount(() => <ManagedConversationWorkspace context={context} operations={api} />); await open(); button("Check import").click();
    await vi.waitFor(() => expect(button("Download file")).toBeTruthy()); button("Download file").click();
    button("Sign out").click(); await vi.waitFor(() => expect(api.sessionEnd).toHaveBeenCalled());
    bytes.resolve(new Blob(["private"])); await vi.waitFor(() => expect(document.body.textContent).not.toContain("Private file transfers"));
    expect(downloadArtifactContent).not.toHaveBeenCalled(); expect(artifactJournal(context).read()).toEqual([turnId]);
  });
  test("changed workspace and local storage failure cannot release or silently dispatch", async () => {
    const api = operations(); const pending = deferred<ManagedArtifactImport>(); api.importArtifact.mockReturnValue(pending.promise);
    const [selected, setSelected] = createSignal(context);
    mount(() => <ManagedArtifacts context={selected()} operations={api} onAuthenticationRequired={() => undefined} />); await open(); choose();
    await vi.waitFor(() => expect(api.importArtifact).toHaveBeenCalledTimes(1));
    setSelected({ ...context, context_id: turnId }); pending.resolve({ artifact: material, duplicate: false }); await open();
    expect(document.body.textContent).not.toContain("Download file"); expect(artifactJournal(context).read()).toHaveLength(1);
    const broken = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error(); });
    choose(); await vi.waitFor(() => expect(document.body.textContent).toContain("Nothing was uploaded"));
    expect(api.importArtifact).toHaveBeenCalledTimes(1); broken.mockRestore();
  });
  test("expired read authority clears the result and requests fresh sign-in", async () => {
    artifactJournal(context).retain(turnId); const api = operations(); const expired = vi.fn();
    api.inspectArtifactImport.mockRejectedValue(new ManagedConversationError("authentication_required"));
    mount(() => <ManagedArtifacts context={context} operations={api} onAuthenticationRequired={expired} />); await open(); button("Check import").click();
    await vi.waitFor(() => expect(expired).toHaveBeenCalledTimes(1));
    expect(artifactJournal(context).read()).toEqual([turnId]); expect(document.body.textContent).not.toContain("Download file");
  });
});
