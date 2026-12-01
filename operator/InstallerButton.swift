import AppKit
import ApplicationServices
import CryptoKit
import Darwin
import Foundation

// This tool only controls a single Branespace installer inside a clean hosted
// Mac. No request for accessibility consent is made, even during preflight.
let productID = "ai.branespace.desktop"
let installed = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Applications/Branespace.app").standardizedFileURL

func finish(_ name: String, _ code: Int32) -> Never {
    FileHandle.standardOutput.write(Data((name + "\n").utf8))
    exit(code)
}

func matchesSubject(_ app: NSRunningApplication, _ expected: String) -> Bool {
    guard let url = app.bundleURL?.standardizedFileURL, let executable = app.executableURL?.standardizedFileURL,
          executable.path == url.appendingPathComponent("Contents/MacOS/Branespace").path,
          let data = try? Data(contentsOf: url.appendingPathComponent("Contents/Resources/distribution.json")),
          data.count > 0 && data.count <= 65536,
          let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
          json["installation_owner"] as? String == "direct" else {return false}
    return SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() == expected
}

func isMountedInstaller(_ candidate: NSRunningApplication) -> Bool {
    guard let original = ProcessInfo.processInfo.environment["BRANESPACE_TEST_MOUNT"],
          let app = candidate.bundleURL?.standardizedFileURL,
          let mode = try? app.resourceValues(forKeys: [.volumeIsReadOnlyKey]),
          mode.volumeIsReadOnly == true else {return false}
    let volume = URL(fileURLWithPath: original).standardizedFileURL
    return volume.deletingLastPathComponent().path == "/Volumes" &&
        volume.appendingPathComponent("Branespace.app").path == app.path
}

func readAttribute(_ object: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(object, name as CFString, &value) == .success ? value : nil
}

func visibleButton(_ app: NSRunningApplication, _ title: String = "Install in Applications") -> AXUIElement? {
    let target = AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetMessagingTimeout(target, 2)
    guard app.isActive, let windows = readAttribute(target, kAXWindowsAttribute) as? [AXUIElement],
          windows.count == 1, let window = windows.first,
          readAttribute(window, kAXTitleAttribute) as? String == "Branespace",
          readAttribute(window, kAXMinimizedAttribute) as? Bool != true else {return nil}
    var matches: [AXUIElement] = [], pending = [window], count = 0
    while let element = pending.popLast() {
        count += 1
        guard count <= 400 else {return nil}
        let role = readAttribute(element, kAXRoleAttribute) as? String
        if role == kAXSheetRole {return nil}
        if role == kAXButtonRole,
           readAttribute(element, kAXTitleAttribute) as? String == title,
           readAttribute(element, kAXEnabledAttribute) as? Bool == true,
           readAttribute(element, kAXHiddenAttribute) as? Bool != true {
            var actions: CFArray?
            if AXUIElementCopyActionNames(element, &actions) == .success,
               (actions as? [String])?.contains(kAXPressAction) == true {
                matches.append(element)
            }
        }
        if let children = readAttribute(element, kAXChildrenAttribute) as? [AXUIElement] {
            guard children.count <= 100 else {return nil}
            pending.append(contentsOf: children)
        }
    }
    return matches.count == 1 ? matches.first : nil
}

func delay() { RunLoop.current.run(until: Date().addingTimeInterval(0.20)) }
func installerSignal(_ category: String) {
    FileHandle.standardOutput.write(Data(("install_observation_" + category + "\n").utf8))
}
func responseCategory(_ status: AXError) -> String {
    switch status {
    case .success: return "ax_acknowledged"
    case .cannotComplete: return "ax_cannot_complete"
    case .invalidUIElement: return "ax_element_retired"
    case .actionUnsupported: return "ax_action_unsupported"
    case .apiDisabled: return "ax_access_disabled"
    default: return "ax_other_response"
    }
}
func applications() -> [NSRunningApplication] {
    NSRunningApplication.runningApplications(withBundleIdentifier: productID).filter { !$0.isTerminated }
}
let env = ProcessInfo.processInfo.environment
guard env["GITHUB_ACTIONS"] == "true", env["RUNNER_ENVIRONMENT"] == "github-hosted",
      env["GITHUB_REPOSITORY"] == "branespaceai/branespace", getuid() == geteuid(), getuid() != 0,
      CommandLine.arguments.count >= 2 else {finish("host_refused", 78)}
if CommandLine.arguments[1] == "preflight" {
    guard CommandLine.arguments.count == 2, applications().isEmpty,
          !FileManager.default.fileExists(atPath: installed.path) else {finish("nonempty_host", 78)}
    guard AXIsProcessTrusted() else {finish("aqua_press_access_unavailable", 77)}
    finish("aqua_press_access_available", 0)
}
guard CommandLine.arguments.count == 4, let temp = env["RUNNER_TEMP"] else {finish("invalid_arguments", 78)}
let mode = CommandLine.arguments[1], distribution = CommandLine.arguments[2]
let mark = URL(fileURLWithPath: CommandLine.arguments[3]).standardizedFileURL
guard distribution.range(of: "^[0-9a-f]{64}$", options: .regularExpression) != nil,
      mark.lastPathComponent == "press.attempt", mark.deletingLastPathComponent().deletingLastPathComponent().path ==
        URL(fileURLWithPath: temp).standardizedFileURL.path else {finish("invalid_subject",78)}
if mode == "close" {
    let own = applications().filter { app in
        (isMountedInstaller(app) || app.bundleURL?.standardizedFileURL.path == installed.path) && matchesSubject(app, distribution)
    }
    for app in own { _ = app.terminate() }
    let deadline = Date().addingTimeInterval(12)
    while own.contains(where: { !$0.isTerminated }) && Date() < deadline {delay()}
    finish(own.allSatisfy(\.isTerminated) ? "closed" : "close_incomplete", own.allSatisfy(\.isTerminated) ? 0 : 79)
}
if mode == "first-run" {
    guard FileManager.default.fileExists(atPath: mark.path),
          (try? String(contentsOf:mark,encoding:.utf8)) == distribution+"\n" else {finish("installed_subject_not_measured",78)}
    firstRun(distribution,mark.deletingLastPathComponent())
}
if mode == "reopen" || mode == "shutdown-reopened" {
    let area=mark.deletingLastPathComponent()
    guard (try? String(contentsOf:mark,encoding:.utf8)) == distribution+"\n",
          FileManager.default.fileExists(atPath:area.appendingPathComponent("confirm_stop_owned_workspace.attempt").path)
        else {finish("first_run_initial_stop_missing",78)}
    if mode == "reopen" {reopenFirstRun(distribution,area)}
    guard FileManager.default.fileExists(atPath:area.appendingPathComponent("reopen_owned_workspace.attempt").path)
        else {finish("first_run_reopen_was_not_attempted",78)}
    shutdownFirstRun(distribution,area,reopened:true)
}
if mode == "shutdown" {
    guard FileManager.default.fileExists(atPath:mark.deletingLastPathComponent().appendingPathComponent("setup.attempt").path)
        else {finish("no_setup_was_attempted",78)}
    shutdownFirstRun(distribution,mark.deletingLastPathComponent())
}
guard mode == "press", AXIsProcessTrusted(), !FileManager.default.fileExists(atPath: installed.path)
    else {finish("before_press_unavailable",77)}
let deadline = Date().addingTimeInterval(120)
var clickedPID: pid_t?
while Date() < deadline {
    let running = applications()
    if running.count == 1, let candidate = running.first, isMountedInstaller(candidate),
       matchesSubject(candidate, distribution), let button = visibleButton(candidate) {
        let fd = Darwin.open(mark.path, O_WRONLY | O_NOFOLLOW | O_CREAT | O_EXCL, 0o600)
        guard fd >= 0 else { finish("already_attempted_or_unrecordable", 78) }
        let bytes = Array((distribution + "\n").utf8)
        let written = bytes.withUnsafeBytes {Darwin.write(fd, $0.baseAddress, bytes.count)}
        let synced = fsync(fd)
        Darwin.close(fd)
        guard written == bytes.count, synced == 0 else {finish("unrecorded_action",78)}
        // The native button synchronously copies the signed app before its
        // hosting process exits. Its AX acknowledgement can be lost even if
        // Launch Services opens the copied app. Issue the one action once,
        // then determine its effect only by observing the new process.
        AXUIElementSetMessagingTimeout(button, 15)
        let response = AXUIElementPerformAction(button, kAXPressAction as CFString)
        installerSignal(responseCategory(response))
        clickedPID = candidate.processIdentifier
        break
    }
    delay()
}
guard let sourcePID = clickedPID else {finish("button_unavailable_before_press",77)}
let reopenDeadline = Date().addingTimeInterval(100)
while Date() < reopenDeadline {
    let apps = applications()
    if apps.count == 1, let next = apps.first, next.processIdentifier != sourcePID,
       next.bundleURL?.standardizedFileURL.path == installed.path, next.isFinishedLaunching,
       matchesSubject(next, distribution) {
        finish("pressed_once_and_new_installed_app_running", 0)
    }
    delay()
}
let remaining = applications()
installerSignal(FileManager.default.fileExists(atPath: installed.path) ? "target_present" : "target_absent")
installerSignal(remaining.contains { $0.processIdentifier == sourcePID } ? "source_running" : "source_closed")
installerSignal(remaining.contains { $0.processIdentifier != sourcePID && $0.bundleURL?.standardizedFileURL.path == installed.path }
                ? "destination_process_present" : "destination_process_absent")
let publishedErrorTitles = [
    "Installation could not finish": "copy_refused",
    "Installed, but could not open": "reopen_refused",
    "Branespace could not start": "native_entry_refused"
]
for app in remaining where (isMountedInstaller(app) || app.bundleURL?.standardizedFileURL.path == installed.path)
    && matchesSubject(app, distribution) {
    let ax = AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetMessagingTimeout(ax, 2)
    guard let windows = readAttribute(ax, kAXWindowsAttribute) as? [AXUIElement], windows.count <= 4 else { continue }
    for window in windows {
        let elements = descendants(window, stopAtWebAreas: true)
        for (title, category) in publishedErrorTitles where has(elements, title) { installerSignal(category) }
    }
}
finish("press_recorded_installed_launch_unconfirmed",79)
