import AppKit

// This chooses the window's installed controls, not application authority.
// Native entry and lifecycle requests still verify the app and instance inputs.
func desktopApplicationIsInstalled(application: URL, userHome: URL) -> Bool {
    // Bundle URLs carry a directory flag; a not-yet-resolved destination URL
    // may not. Compare normalized paths so that flag cannot change the window.
    let current = application.standardizedFileURL.path
    let personal = userHome.appendingPathComponent("Applications/Branespace.app").standardizedFileURL.path
    return current == personal || current == "/Applications/Branespace.app"
}

func desktopUpdateCheckMessage(_ reply: [String: Any], installationOwner: String? = nil) -> String {
    let failure = "The update check could not finish. Check your connection and try again."
    guard reply["state"] as? String == "update_check", let status = reply["status"] as? String else { return failure }
    switch status {
    case "not_configured": return "Update checks are not configured for this installation."
    case "unsupported": return "This installation does not support update checks on this computer."
    case "available", "none":
        func version(_ field: String) -> String? {
            guard let value = reply[field] as? String, value.range(of: #"^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:(?:a|b|rc)[0-9]{1,4})?$"#, options: .regularExpression) == value.startIndex..<value.endIndex else { return nil }
            return value
        }
        func integer(_ field: String, maximum: Int) -> Int? {
            guard let value = reply[field] as? NSNumber,
                  CFGetTypeID(value) != CFBooleanGetTypeID(),
                  value.doubleValue == Double(value.int64Value),
                  value.int64Value > 0, value.int64Value < maximum else { return nil }
            return value.intValue
        }
        guard let installed = version("installed_version"),
              let build = integer("installed_revision", maximum: 10000),
              let checked = integer("checked_at", maximum: 253402300800) else { return failure }
        var message = "No newer compatible version is listed. "
        if status == "available" {
            guard let available = version("available_version"), let revision = integer("available_revision", maximum: 10000) else { return failure }
            message = "Branespace \(available) (build \(revision)) is available. "
        }
        let formatter = DateFormatter()
        formatter.dateStyle = .medium
        formatter.timeStyle = .short
        message += "Installed: \(installed) (build \(build)).\nChecked: " + formatter.string(from: Date(timeIntervalSince1970: Double(checked)))
        if status == "available" && installationOwner == "homebrew" {
            message += "\n\nTo update with Homebrew, run brew upgrade --cask branespaceai/tap/branespace."
        }
        return message
    default: return failure
    }
}

// Presentation only. Native acquisition and the Python lifecycle own release
// verification; this process never sees a pairing URL or database credentials.
extension DesktopApp {
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        return true
    }
}

final class DesktopApp: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var window: NSWindow!
    private let heading = NSTextField(labelWithString: "Welcome to Branespace")
    private let detail = NSTextField(wrappingLabelWithString: "")
    private let location = NSTextField(wrappingLabelWithString: "")
    private var openButton, enableButton, disableButton, pairButton, stopButton: NSButton!
    private var chooseButton, storageButton, updateButton, installButton: NSButton!
    private var backupButton, checkUpdatesButton, optionsButton: NSButton!
    private let openProgress = NSProgressIndicator()
    private var opening = false, enabling = false, awaitingPairing = false, pollingPairing = false
    private var openGeneration = 0, expectedUpdate: String?
    private var optionsPanel: NSGridView!
    private var contentStack: NSStackView!
    private var optionsNeedAttention = false, checkingUpdates = false, acquiringUpdate = false
    private var polling = false, busy = false, reviewingStorage = false, rebindingOrigin = false
    private var stoppingForeground = false, quitting = false, reportFailure = false
    private var foreground: Process?, timer: Timer?
    private var state = "loading", reason = ""
    private var startAtLogin = false, backgroundRegistered = false, firstObservation = true
    private var home: URL {
        let saved = UserDefaults.standard.string(forKey: "instanceHome")
        return saved.map { URL(fileURLWithPath: $0) }
            ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".branespace")
    }
    private var resources: URL { Bundle.main.resourceURL! }
    private var destination: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Applications/Branespace.app")
    }
    private var installed: Bool {
        desktopApplicationIsInstalled(application: Bundle.main.bundleURL,
                                      userHome: FileManager.default.homeDirectoryForCurrentUser)
    }
    private var updatable: Bool {
        let application = Bundle.main.bundleURL.standardizedFileURL
        if application.path == destination.standardizedFileURL.path { return true }
        guard application.path == "/Applications/Branespace.app",
              let attributes = try? FileManager.default.attributesOfItem(atPath: application.path),
              attributes[.type] as? FileAttributeType == .typeDirectory,
              attributes[.ownerAccountID] as? NSNumber == 0 else { return false }
        return true
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        let menu = NSMenu()
        let item = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit Branespace", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        item.submenu = appMenu
        menu.addItem(item)
        NSApp.mainMenu = menu

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 590, height: 275),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.contentMinSize = NSSize(width: 545, height: 245)
        window.title = "Branespace"
        window.delegate = self
        window.isReleasedWhenClosed = false
        let view = window.contentView!
        heading.font = .systemFont(ofSize: 23, weight: .semibold)
        detail.font = .systemFont(ofSize: 14)
        location.font = .systemFont(ofSize: 13)
        location.maximumNumberOfLines = 2
        location.lineBreakMode = .byTruncatingMiddle
        openButton = button("Open Branespace", #selector(openBranespace))
        openButton.keyEquivalent = "\r"
        enableButton = button("Enable background startup", #selector(enableBackground))
        disableButton = button("Disable background startup…", #selector(disableBackground))
        pairButton = button("Pair this browser…", #selector(pairBrowser))
        stopButton = button("Stop Branespace…", #selector(stopBranespace))
        backupButton = button("Back up…", #selector(backUp))
        chooseButton = button("Choose instance…", #selector(chooseInstance))
        storageButton = button("Review storage…", #selector(reviewStorage))
        updateButton = button("Review app update…", #selector(reviewAppUpdate))
        installButton = button("Install in Applications", #selector(installApp))
        checkUpdatesButton = button("Check for updates…", #selector(checkForUpdates))
        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.imageScaling = .scaleProportionallyUpOrDown
        icon.setAccessibilityElement(false)
        openButton.controlSize = .large
        installButton.controlSize = .large
        openProgress.style = .spinning
        openProgress.controlSize = .small
        openProgress.isDisplayedWhenStopped = false
        openProgress.setAccessibilityLabel("Opening Branespace")
        let actions = NSStackView(views: [openButton, openProgress, installButton, checkUpdatesButton])
        actions.orientation = .horizontal
        actions.spacing = 10
        let message = NSStackView(views: [heading, detail, actions, updateButton])
        message.orientation = .vertical
        message.alignment = .leading
        message.spacing = 5
        message.setCustomSpacing(16, after: detail)
        let header = NSStackView(views: [icon, message])
        header.alignment = .top
        header.spacing = 16
        let caption = NSTextField(labelWithString: "Workspace folder")
        caption.textColor = .secondaryLabelColor
        caption.font = .systemFont(ofSize: 11, weight: .medium)
        let folder = NSStackView(views: [caption, location])
        folder.orientation = .vertical
        folder.alignment = .leading
        folder.spacing = 3
        folder.setContentHuggingPriority(.defaultLow, for: .horizontal)
        folder.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        optionsButton = button("Workspace options", #selector(toggleWorkspaceOptions))
        optionsButton.setButtonType(.pushOnPushOff)
        optionsButton.bezelStyle = .accessoryBarAction
        optionsButton.imagePosition = .imageRight
        let footer = NSStackView(views: [folder, optionsButton])
        footer.alignment = .centerY
        footer.spacing = 16
        let startup = NSStackView(views: [enableButton, disableButton])
        startup.orientation = .vertical
        startup.alignment = .width
        optionsPanel = NSGridView(views: [
            [pairButton!, chooseButton!],
            [storageButton!, backupButton!],
            [startup, stopButton!]
        ])
        optionsPanel.xPlacement = .fill
        optionsPanel.yPlacement = .center
        optionsPanel.rowSpacing = 6
        optionsPanel.columnSpacing = 12
        optionsPanel.isHidden = true
        let separator = NSBox()
        separator.boxType = .separator
        let stack = NSStackView(views: [header, separator, footer, optionsPanel])
        contentStack = stack
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.setCustomSpacing(20, after: header)
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 28),
            stack.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -28),
            stack.topAnchor.constraint(equalTo: view.topAnchor, constant: 28),
            stack.bottomAnchor.constraint(lessThanOrEqualTo: view.bottomAnchor, constant: -20),
            icon.widthAnchor.constraint(equalToConstant: 52),
            icon.heightAnchor.constraint(equalToConstant: 52),
            separator.widthAnchor.constraint(equalTo: stack.widthAnchor),
            detail.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -68),
            footer.widthAnchor.constraint(equalTo: stack.widthAnchor),
            optionsPanel.widthAnchor.constraint(equalTo: stack.widthAnchor),
            pairButton.widthAnchor.constraint(equalTo: chooseButton.widthAnchor)
        ])
        updateOptionsLayout(resize: false)
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        render()
        if installed { refresh() }
        else if CommandLine.arguments.contains("--branespace-apply-update") { beginSelectedUpdate() }
        timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.refresh() }
    }

    private func button(_ title: String, _ action: Selector) -> NSButton {
        NSButton(title: title, target: self, action: action)
    }

    @objc private func toggleWorkspaceOptions() {
        updateOptionsLayout(resize: true)
    }

    private func updateOptionsLayout(resize: Bool) {
        let expanded = optionsButton.state == .on
        optionsPanel.isHidden = !expanded
        optionsButton.image = NSImage(systemSymbolName: expanded ? "chevron.down" : "chevron.right",
                                      accessibilityDescription: nil)
        guard resize else { return }
        window.contentView?.layoutSubtreeIfNeeded()
        var frame = window.frame
        let content = NSSize(width: frame.width, height: max(245, ceil(contentStack.fittingSize.height) + 52))
        let height = window.frameRect(forContentRect: NSRect(origin: .zero, size: content)).height
        frame.origin.y += frame.height - height
        frame.size.height = height
        window.setFrame(frame, display: true)
    }

    private func render() {
        location.stringValue = home.path
        checkUpdatesButton.isHidden = !installed
        checkUpdatesButton.isEnabled = !busy && !checkingUpdates
        checkUpdatesButton.title = checkingUpdates ? "Checking for updates…" : "Check for updates…"
        installButton.isHidden = installed
        installButton.isEnabled = !busy
        installButton.title = FileManager.default.fileExists(atPath: destination.path)
            ? "Update installed Branespace…" : "Install in Applications"
        openButton.isHidden = !installed
        enableButton.isHidden = !installed || !(["foreground", "prepared"].contains(state) || enabling)
        enableButton.title = enabling ? "Enabling background startup…" : (startAtLogin ? "Resume background startup" : "Enable background startup")
        openButton.isEnabled = !opening && !enabling && !busy && !["loading", "starting", "setting_up", "reviewing_storage", "app_update_required", "update_review_required"].contains(state)
        enableButton.isEnabled = !busy && !enabling
        disableButton.isHidden = !installed || !backgroundRegistered || state == "app_update_required"
        disableButton.isEnabled = !busy && !enabling && !["loading", "starting", "setting_up", "reviewing_storage"].contains(state)
        pairButton.isEnabled = installed && !busy && (["running", "foreground", "prepared"].contains(state) || (awaitingPairing && foreground?.isRunning == true && state != "starting"))
        stopButton.isEnabled = installed && !busy && (["running", "foreground", "starting"].contains(state) || foreground?.isRunning == true)
        backupButton.isEnabled = installed && !busy && !enabling && backgroundRegistered && ["running", "stopped"].contains(state)
        chooseButton.isEnabled = !busy && !enabling && foreground?.isRunning != true
        storageButton.isHidden = !installed || state == "app_update_required"
        storageButton.isEnabled = !busy && !enabling && !["loading", "starting", "setting_up", "reviewing_storage"].contains(state)
        let originInUse = state == "needs_attention" && ["shell_origin_in_use", "origin_rebind_incomplete"].contains(reason)
        updateButton.title = originInUse ? "Use a new local port…" : "Review app update…"
        updateButton.isHidden = !installed || !(state == "app_update_required" || originInUse)
        updateButton.isEnabled = !busy && !enabling && ((originInUse && foreground?.isRunning != true) || expectedUpdate != nil)
        openButton.title = opening ? "Opening…" : (state == "setup_required" ? "Set up Branespace" : "Open Branespace")
        let activeProgress = opening || enabling
        openProgress.setAccessibilityLabel(enabling ? "Enabling background startup" : "Opening Branespace")
        openProgress.isHidden = !activeProgress
        if activeProgress { openProgress.startAnimation(nil) } else { openProgress.stopAnimation(nil) }
        if !installed {
            heading.stringValue = busy ? "Preparing Branespace" : "Install Branespace"
            detail.stringValue = busy
                ? "Checking and preparing the app files. Please keep this window open."
                : "Install this app in your Applications folder, or update the existing app. Python is included. Your instance data stays outside the app."
        } else if acquiringUpdate {
            heading.stringValue = "Downloading Branespace"
            detail.stringValue = "The update will be verified before installation. Running workspaces remain available during the download."
        } else if opening {
            heading.stringValue = "Opening Branespace…"
            detail.stringValue = "Your workspace will open in your browser."
        } else if enabling {
            heading.stringValue = "Enabling background startup…"
            detail.stringValue = awaitingPairing
                ? "Finish pairing in your browser. Branespace will finish enabling background startup automatically."
                : "Registering and starting your background service. Please keep this window open."
        } else if busy {
            heading.stringValue = "Getting Branespace ready"
            detail.stringValue = "Please wait. Complete database setup in your browser if it opens."
        } else {
            switch state {
            case "setup_required":
                heading.stringValue = "Welcome to Branespace"
                detail.stringValue = "Choose your database in the browser. Background startup is optional."
            case "prepared":
                heading.stringValue = "Background startup is off"
                detail.stringValue = "Open your workspace to use Branespace. You can enable background startup again here."
            case "foreground":
                heading.stringValue = startAtLogin ? "Ready to resume background startup" : "Your workspace is open"
                detail.stringValue = startAtLogin
                    ? "Your workspace is open. Resume background startup to finish; Branespace will restart once and reconnect your browser."
                    : "Finish pairing in your browser. You can use this workspace with background startup off."
            case "running":
                heading.stringValue = "Branespace is running"
                detail.stringValue = "You can close this window. Your workspace will keep running in the background."
            case "setting_up":
                heading.stringValue = "Complete setup in your browser"
                detail.stringValue = "Keep this app open while you choose your database and pair your browser."
            case "reviewing_storage":
                heading.stringValue = "Review storage in your browser"
                detail.stringValue = "Review the saved database and confirm any required update there. Then open Branespace in the browser and return here to finish. Keep this app open during the review."
            case "app_update_required":
                heading.stringValue = "Finish updating Branespace"
                detail.stringValue = "This app differs from the release registered for this instance. Review the app update before resuming background startup. Your existing workspace and browser pairing will be retained."
            case "update_review_required":
                heading.stringValue = "Finish reviewing this update"
                detail.stringValue = "Background startup is paused. Choose Review storage to continue, open Branespace in the browser, then return here to resume background startup."
            case "stopped":
                heading.stringValue = "Branespace is stopped"
                detail.stringValue = "Open your workspace to start it again. Background startup remains enabled for your next Mac login."
            case "starting", "loading":
                heading.stringValue = "Checking Branespace"
                detail.stringValue = "Checking the selected instance and its background service."
            default:
                let serviceFailed = backgroundRegistered && ["startup_failed", "service_needs_attention", "shell_origin_in_use", "origin_rebind_incomplete", "interrupted_start", "recovery_limit", "runtime_recovery_failed"].contains(reason)
                heading.stringValue = serviceFailed ? "Background startup needs attention" : "Branespace needs attention"
                detail.stringValue = message(reason)
            }
        }
        let attention = ["needs_attention", "update_review_required"].contains(state) ||
            ["package_registration_incomplete", "package_registration_retiring"].contains(reason)
        if attention && !optionsNeedAttention {
            optionsButton.state = .on
            updateOptionsLayout(resize: true)
        }
        optionsNeedAttention = attention
    }

    private func message(_ reason: String) -> String {
        switch reason {
        case "startup_failed":
            return "Background startup is registered, but the service failed to start. Choose Open Branespace to retry, Review storage if the database needs attention, or Disable background startup."
        case "service_needs_attention":
            return "Background startup is registered, but the service did not finish starting. Choose Open Branespace to retry, Review storage if the database needs attention, or Disable background startup."
        case "origin_rebind_incomplete":
            return "The previous port change did not finish. Choose Use a new local port to confirm a new port and pair this browser again."
        case "shell_origin_in_use":
            return "Branespace’s saved local port on 127.0.0.1 is in use or unavailable. Free that port and choose Open Branespace to retry and keep your browser pairing, or choose Use a new local port to switch ports and pair your browser again."
        case "pairing_unavailable":
            return "Branespace could not open a browser pairing link. Make sure your workspace can open, then try Pair this browser again."
        case "recovery_limit", "runtime_recovery_failed":
            return "Automatic recovery has stopped. Choose Open Branespace to try starting this instance again. Your instance data has been retained."
        case "interrupted_start":
            return "Background startup was interrupted. Choose Open Branespace to start this instance again. Your instance data has been retained."
        case "plugin_preparation_failed":
            return "Plugin setup could not finish. Check the plugin's activation status before trying again."
        case "backup_failed":
            return "Backup could not finish. Check the destination and the selected database's maintenance credentials and backup tools. An incomplete backup cannot be used for recovery. Choose Open Branespace to check whether the instance can restart."
        case "backup_postponed":
            return "The instance is busy or unavailable. Let its current work finish, then try Back up again. No backup was created."
        case "backup_restart_required":
            return "Your backup completed, but Branespace could not restart. Choose Open Branespace to try starting this instance again."
        case "browser_pairing_required":
            return "Finish pairing in the browser first. If the link expired, choose Pair this browser and try again."
        case "foreground_runtime_active":
            return "After your work finishes, choose Stop for the open workspace and try again."
        case "storage_review_required":
            return "Choose Review storage to check the existing database before opening this workspace."
        case "package_owner_repair_required":
            return "Use the original installation method to restore or repair this app, then check for updates. Your workspace is retained."
        case "registration_changed", "installation_changed":
            return "This app does not match the registered instance. Open the matching installed app before changing its service. Your data has been retained."
        case "legacy_workspace_unavailable":
            return "The installed app could not confirm the stopped Personal workspace and its paired browser. Open the installed app and check the workspace before updating."
        case "service_registration_required":
            return "This older workspace has no update registration. The installer can review a paired default Personal workspace. For other workspaces, open the original installed app to review its startup registration."
        case "update_selection_changed":
            return "The app or its registration changed after the update was shown. Review the current app update again. No different selection was accepted."
        case "update_postponed":
            return "An instance is still working or is not ready to update. Let its work finish, then try Update again. The installed app has not been replaced."
        case "update_storage_recovery_required":
            return "This update needs a database backup and recovery path that is not ready yet. The installed app and your selected database have been retained."
        case "update_running_repair_required":
            return "This instance's update recovery is not ready. Let any earlier updater finish or close before trying again. Your workspace and update state have been retained."
        case "update_review_required":
            return "Finish the storage review, then explicitly resume background startup. Your workspace has been retained."
        case "update_incomplete", "invalid_update_registration", "application_guard_unconfirmed", "application_guard_unavailable", "application_candidate_unverified":
            return "The application update has not finished. Complete or repair that update before starting Branespace. Your workspace has been retained."
        case "replacement_shared_app":
            return "Another instance also uses this installed app. This updater currently handles one registered personal instance. The app and all instance data have been retained."
        case "replacement_changed":
            return "The app files or registration changed after inspection. Reopen this installer and review the current update. Existing files and instance data have been retained."
        case "replacement_unverified":
            return "The update could not be confirmed. Keep this installer and reopen it to check and continue the same update. The previous app and instance data have been retained."
        case "app_in_use":
            return "Close the installed Branespace app and any other processes using it, then reopen this installer. No unknown process was stopped. Your instance data has been retained."
        case "service_start_unverified", "service_stop_unverified", "service_operation_unverified":
            return "The operation has not been confirmed. Check the instance status before retrying. Your data has been retained."
        case "invalid_app_bundle", "app_runtime_unavailable":
            return "This app is incomplete or its Python runtime is unavailable. Install a complete Branespace app."
        case "app_plugin_catalog_unavailable":
            return "This app is missing required starter plugins. Repair or reinstall the complete Branespace app. Your instance data stays outside the app."
        case "instance_path_too_long":
            return "This instance folder path is too long for the local service connection. Choose an instance folder closer to your home folder. Your data has been retained."
        default:
            return "Branespace could not complete the operation. Check that its release files are available. If its saved database needs an update, choose Review storage. Your data has been retained."
        }
    }

    private func process(_ action: String, expectedUpdate: String? = nil,
                         backupDestination: URL? = nil, nativeTools: URL? = nil,
                         confirmOriginRebind: Bool = false) -> Process {
        let task = Process()
        // Foundation closes unrelated descriptors. Enter through the native
        // command so each child can obtain application custody before Python.
        task.executableURL = resources.deletingLastPathComponent()
            .appendingPathComponent("MacOS/BranespaceCLI")
        task.arguments = ["shell", "desktop", action,
                          "--resources", resources.path, "--home", home.path]
        if let expectedUpdate { task.arguments! += ["--expected-update", expectedUpdate] }
        if confirmOriginRebind { task.arguments! += ["--confirm-origin-rebind"] }
        if let backupDestination { task.arguments! += ["--destination", backupDestination.path] }
        if let nativeTools { task.arguments! += ["--native-tool-directory", nativeTools.path] }
        task.currentDirectoryURL = URL(fileURLWithPath: "/")
        task.environment = ["HOME": FileManager.default.homeDirectoryForCurrentUser.path,
                            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"]
        task.standardInput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        return task
    }

    private func request(_ action: String, expectedUpdate: String? = nil,
                         backupDestination: URL? = nil, nativeTools: URL? = nil,
                         completion: @escaping ([String: Any]) -> Void) {
        let task = process(action, expectedUpdate: expectedUpdate,
                           backupDestination: backupDestination, nativeTools: nativeTools)
        let pipe = Pipe()
        task.standardOutput = pipe
        DispatchQueue.global().async {
            var reply: [String: Any] = ["state": "needs_attention", "reason": "operation_failed"]
            do {
                try task.run()
                // Only the closed JSON observation is displayed, never raw output.
                var data = Data()
                while let chunk = try pipe.fileHandleForReading.read(upToCount: 4096), !chunk.isEmpty {
                    data.append(chunk)
                    if data.count > 8192 { throw CocoaError(.fileReadTooLarge) }
                }
                task.waitUntilExit()
                if let value = try JSONSerialization.jsonObject(with: data) as? [String: Any] { reply = value }
            } catch { /* A closed error, not exception text, reaches the window. */ }
            try? pipe.fileHandleForReading.close()
            let result = reply
            DispatchQueue.main.async { completion(result) }
        }
    }

    @objc private func checkForUpdates() {
        guard installed, !busy, !checkingUpdates, !quitting else { return }
        checkingUpdates = true
        render()
        request("check-updates") { reply in
            self.checkingUpdates = false
            if self.quitting {
                if self.foreground?.isRunning != true { NSApp.reply(toApplicationShouldTerminate: true) }
                return
            }
            self.render()
            let alert = NSAlert()
            alert.messageText = "Branespace updates"
            let installationOwner = try? DesktopUpdateCandidate.document(self.resources.appendingPathComponent("distribution.json")).1["installation_owner"] as? String
            alert.informativeText = desktopUpdateCheckMessage(reply, installationOwner: installationOwner)
            let proposal = reply["proposal_sha256"] as? String
            let canUpdate = reply["status"] as? String == "available" && proposal.map {
                DesktopUpdateCandidate.matches($0, "^[0-9a-f]{64}$")
            } == true && self.updatable && self.foreground?.isRunning != true
                && installationOwner == "direct"
            if canUpdate {
                alert.informativeText += "\n\nUpdate will verify the download, restart idle running instances and preserve your databases and browser pairing. Active work postpones installation."
                alert.addButton(withTitle: "Update")
                alert.addButton(withTitle: "Later")
            } else {
                if reply["status"] as? String == "available" && self.foreground?.isRunning == true {
                    alert.informativeText += "\n\nAfter your work finishes, choose Stop, then check for updates again."
                }
                alert.addButton(withTitle: "OK")
            }
            alert.beginSheetModal(for: self.window) { response in
                if canUpdate && response == .alertFirstButtonReturn, let proposal { self.acquireUpdate(proposal) }
            }
        }
    }

    private func acquireUpdate(_ proposal: String) {
        guard !busy, foreground?.isRunning != true else { return }
        busy = true
        acquiringUpdate = true
        render()
        request("select-update", expectedUpdate: proposal) { reply in
            do {
                let candidate = try DesktopUpdateCandidate(selection: reply, proposal: proposal,
                    resources: self.resources, info: Bundle.main.infoDictionary ?? [:])
                DispatchQueue.global().async {
                    do {
                        let application = try candidate.acquire(resources: self.resources)
                        if Bundle.main.bundleURL.standardizedFileURL.path == "/Applications/Branespace.app" {
                            try candidate.launchSharedUpdate(application: application, resources: self.resources)
                            DispatchQueue.main.async {
                                self.busy = false
                                self.acquiringUpdate = false
                                NSApp.terminate(nil)
                            }
                            return
                        }
                        DispatchQueue.main.async {
                            let configuration = NSWorkspace.OpenConfiguration()
                            configuration.createsNewApplicationInstance = true
                            configuration.arguments = candidate.handoffArguments
                            NSWorkspace.shared.openApplication(at: application, configuration: configuration) { _, error in
                                DispatchQueue.main.async {
                                    self.busy = false
                                    self.acquiringUpdate = false
                                    if error == nil { NSApp.terminate(nil) }
                                    else { self.updateAcquisitionFailed() }
                                }
                            }
                        }
                    } catch { DispatchQueue.main.async { self.updateAcquisitionFailed() } }
                }
            } catch { self.updateAcquisitionFailed() }
        }
    }

    private func updateAcquisitionFailed() {
        busy = false
        acquiringUpdate = false
        render()
        showError("The update could not be prepared", "The selected release changed, could not be downloaded, or did not pass verification. Your installed app and running workspaces are unchanged. Check for updates again when ready.")
    }

    private func beginSelectedUpdate() {
        do {
            let (_, distribution) = try DesktopUpdateCandidate.document(resources.appendingPathComponent("distribution.json"))
            guard DesktopUpdateCandidate.acceptsHandoff(Array(CommandLine.arguments.dropFirst()),
                distribution: distribution, info: Bundle.main.infoDictionary ?? [:]) else { throw CocoaError(.fileReadCorruptFile) }
            busy = true
            render()
            waitForPreviousWindow(until: Date().addingTimeInterval(15))
        } catch { showError("The update selection changed", "Check for updates again from the installed Branespace app. No installation was started.") }
    }

    private func waitForPreviousWindow(until deadline: Date) {
        let previous = NSWorkspace.shared.runningApplications.contains {
            $0.bundleURL?.standardizedFileURL.path == destination.standardizedFileURL.path
        }
        if !previous { busy = false; replaceApp(confirmed: true); return }
        guard Date() < deadline else {
            busy = false
            render()
            showError("The previous window is still open", "Close the installed Branespace window, then choose Update installed Branespace here. Background workspaces may keep running.")
            return
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.waitForPreviousWindow(until: deadline) }
    }

    private func refresh() {
        checkPairingProgress()
        guard installed, !polling, !busy, !quitting else { return }
        polling = true
        let requestedHome = home
        let generation = openGeneration
        request("status") { reply in
            self.polling = false
            guard self.home == requestedHome, self.openGeneration == generation else { self.refresh(); return }
            guard !self.busy else { return }
            self.state = reply["state"] as? String ?? "needs_attention"
            self.reason = reply["reason"] as? String ?? ""
            self.startAtLogin = reply["start_at_login"] as? Bool ?? false
            if self.foreground?.isRunning == true {
                if self.rebindingOrigin && self.state == "foreground" {
                    self.rebindingOrigin = false; self.enabling = self.startAtLogin; self.awaitingPairing = self.startAtLogin
                } else if self.rebindingOrigin && self.state != "running" {
                    self.state = "starting"
                } else if self.reviewingStorage && !["foreground", "running"].contains(self.state) {
                    self.state = "reviewing_storage"
                } else if ["setup_required", "prepared"].contains(self.state) {
                    self.state = "setting_up"
                } else if self.opening && self.state == "stopped" {
                    self.state = "starting"
                }
            }
            self.backgroundRegistered = reply["background_registered"] as? Bool ?? false
            self.expectedUpdate = reply["expected_update"] as? String
            if self.state != "starting" { self.opening = false }
            self.render()
            let reopen = self.firstObservation && self.startAtLogin && ["running", "stopped"].contains(self.state)
            self.firstObservation = false
            if self.reportFailure && self.state != "needs_attention" { self.showError("Branespace could not open", self.message(self.reason)) }
            self.reportFailure = false
            if reopen { self.openBranespace() }
        }
    }

    private func checkPairingProgress() {
        guard installed, awaitingPairing, !pollingPairing, !busy, !quitting else { return }
        pollingPairing = true
        let requestedHome = home
        let generation = openGeneration
        request("pairing-status") { reply in
            self.pollingPairing = false
            guard self.home == requestedHome, self.openGeneration == generation,
                  self.awaitingPairing, !self.busy, !self.quitting else { return }
            let status = reply["state"] as? String
            if status == "paired" {
                self.awaitingPairing = false
                self.enabling = true
                self.perform(self.startAtLogin ? "resume" : "enable")
            } else if status == "needs_attention" {
                self.enabling = false
                self.awaitingPairing = false
                self.render()
                self.showError("Branespace needs attention", self.message(reply["reason"] as? String ?? ""))
                self.refresh()
            }
        }
    }

    @objc private func openBranespace() {
        guard !opening, !enabling, !busy, !quitting, !["loading", "starting", "setting_up", "reviewing_storage", "app_update_required", "update_review_required"].contains(state) else { return }
        openGeneration += 1
        opening = true
        render()
        if startAtLogin || foreground?.isRunning == true {
            perform("open")
            return
        }
        launchForeground("open")
    }

    private func launchForeground(_ action: String, expectedUpdate: String? = nil, confirmOriginRebind: Bool = false) {
        let task = process(action, expectedUpdate: expectedUpdate, confirmOriginRebind: confirmOriginRebind)
        task.standardOutput = FileHandle.nullDevice
        task.terminationHandler = { finished in
            DispatchQueue.main.async {
                guard self.foreground === finished else { return }
                self.foreground = nil
                self.reviewingStorage = false
                self.rebindingOrigin = false
                self.opening = false
                if self.awaitingPairing || (finished.terminationStatus != 0 && !self.busy) {
                    self.enabling = false
                    self.awaitingPairing = false
                }
                self.render()
                if self.stoppingForeground {
                    self.stoppingForeground = false
                    self.busy = false
                }
                self.reportFailure = finished.terminationStatus != 0 && !self.quitting
                self.openGeneration += 1
                self.refresh()
            }
        }
        do {
            try task.run()
            foreground = task
            reviewingStorage = ["storage-review", "update-review"].contains(action)
            state = "starting"
            render()
        } catch {
            opening = false; rebindingOrigin = false
            enabling = false; awaitingPairing = false
            render()
            showError("Branespace could not open", message("app_runtime_unavailable"))
        }
    }

    private func perform(_ action: String) {
        guard !busy else { return }
        busy = true
        render()
        request(action) { reply in
            self.busy = false
            if action == "open" { self.opening = false; self.render() }
            if ["enable", "resume"].contains(action) && self.enabling {
                if reply["state"] as? String == "needs_attention" && reply["reason"] as? String == "browser_pairing_required" {
                    self.continueEnableAfterPairing()
                    return
                }
                self.enabling = false
                self.awaitingPairing = false
                self.render()
            } else if action == "pair" && reply["state"] as? String == "needs_attention" {
                self.enabling = false
                self.awaitingPairing = false
                self.render()
            }
            if reply["state"] as? String == "needs_attention" {
                self.showError("Branespace needs attention", self.message(reply["reason"] as? String ?? ""))
            } else if action == "disable" && self.foreground?.isRunning == true {
                self.stoppingForeground = true
                self.busy = true
                self.render()
                return
            }
            self.refresh()
        }
    }

    @objc private func enableBackground() {
        guard installed, !enabling, !busy, !quitting, ["foreground", "prepared"].contains(state) else { return }
        openGeneration += 1
        enabling = true
        render()
        window.displayIfNeeded()
        perform(startAtLogin ? "resume" : "enable")
    }

    private func continueEnableAfterPairing() {
        guard confirm("Pair this browser?", "Finish pairing in your browser first. Branespace will open a pairing link and finish enabling background startup automatically once paired.", "Pair browser") else {
            enabling = false
            awaitingPairing = false
            render()
            refresh()
            return
        }
        awaitingPairing = true
        render()
        if ["running", "foreground"].contains(state) || foreground?.isRunning == true {
            perform("pair")
        } else {
            launchForeground("pair")
        }
    }

    @objc private func backUp() {
        guard !busy, backgroundRegistered, ["running", "stopped"].contains(state) else { return }
        let panel = NSSavePanel()
        panel.title = "Back up Branespace"
        panel.message = "Choose a new backup folder. Branespace pauses an idle workspace, saves its database and files, then restarts it if it was running. Active work postpones backup."
        panel.nameFieldStringValue = "Branespace Backup " + Date().formatted(.iso8601.year().month().day().dateSeparator(.dash))
        panel.prompt = "Back Up"
        panel.canCreateDirectories = true
        let chooseTools = NSButton(checkboxWithTitle: "Choose a database tools folder (optional)", target: nil, action: nil)
        chooseTools.sizeToFit()
        panel.accessoryView = chooseTools
        guard panel.runModal() == .OK, let target = panel.url else { return }
        var tools: URL?
        if chooseTools.state == .on {
            let toolsPanel = NSOpenPanel()
            toolsPanel.title = "Choose database backup tools"
            toolsPanel.message = "Choose the folder containing the client utilities for your database. SQLite does not need separate tools."
            toolsPanel.canChooseDirectories = true
            toolsPanel.canChooseFiles = false
            toolsPanel.allowsMultipleSelection = false
            guard toolsPanel.runModal() == .OK, let chosen = toolsPanel.url else { return }
            tools = chosen
        }
        busy = true
        render()
        heading.stringValue = "Backing up Branespace"
        detail.stringValue = "Saving the selected database and its files. Please keep this window open. Large backups can take a while."
        request("backup", backupDestination: target, nativeTools: tools) { reply in
            self.busy = false
            if reply["state"] as? String == "backup_retained" {
                let restarted = reply["service_state"] as? String != "needs_attention"
                self.showError(restarted ? "Backup completed" : "Backup completed; restart needs attention",
                    "Saved to " + target.path + (restarted ? "." : ". Choose Open Branespace to try starting the instance again."))
            } else {
                self.showError("Backup could not finish", self.message(reply["reason"] as? String ?? "backup_failed"))
            }
            self.refresh()
        }
    }

    @objc private func disableBackground() {
        guard !busy, !quitting, backgroundRegistered,
              !["loading", "starting", "setting_up", "reviewing_storage", "app_update_required"].contains(state) else { return }
        guard confirm("Disable background startup?", "Branespace will stop this workspace and stop starting at sign-in. Your instance data and browser pairing are kept. You can open Branespace manually and enable background startup again.", "Disable background startup") else { return }
        perform("disable")
    }

    @objc private func reviewAppUpdate() {
        guard !busy, !enabling else { return }
        if state == "needs_attention", ["shell_origin_in_use", "origin_rebind_incomplete"].contains(reason), foreground?.isRunning != true {
            guard confirm("Use a new local port?", "Branespace will choose a new local port on 127.0.0.1, revoke existing browser pairings for the old port, and open a new pairing link in your default browser. Your workspace data and settings are kept.", "Use new port") else { return }
            openGeneration += 1
            rebindingOrigin = true
            launchForeground("origin-rebind", confirmOriginRebind: true)
            return
        }
        guard state == "app_update_required", let inspected = expectedUpdate else { return }
        guard confirm("Review this app update?", "Branespace will stop this instance and register this app for it. Its saved database will open for review in your browser; any database update needs a separate confirmation. Background startup stays paused until you explicitly resume it.", "Stop and review update") else { return }
        launchForeground("update-review", expectedUpdate: inspected)
    }

    @objc private func reviewStorage() {
        guard !busy, !["loading", "starting", "setting_up", "reviewing_storage"].contains(state) else { return }
        guard confirm("Review this instance’s storage?", "Branespace will stop this instance and open its saved database for review in your browser. Any database update requires a separate confirmation there. Return here afterward to resume background startup.", "Stop and review") else { return }
        launchForeground("storage-review")
    }

    @objc private func pairBrowser() {
        if confirm("Pair this browser?", "This grants this browser profile access to the selected local instance.", "Pair browser") {
            if state == "prepared" && foreground?.isRunning != true { launchForeground("pair") }
            else { perform("pair") }
        }
    }

    @objc private func stopBranespace() {
        guard !busy else { return }
        guard confirm("Stop Branespace?", "The workspace will be unavailable until you open it again. Current work will be settled before shutdown.", "Stop Branespace") else { return }
        enabling = false
        rebindingOrigin = false
        awaitingPairing = false
        if foreground?.isRunning == true && ["starting", "setting_up", "reviewing_storage"].contains(state) {
            stoppingForeground = true
            busy = true
            render()
            foreground?.terminate()  // SIGTERM unwinds the owned first-run launcher.
        } else { perform("stop") }
    }

    @objc private func chooseInstance() {
        let panel = NSOpenPanel()
        panel.title = "Choose a Branespace instance folder"
        panel.message = "Choose an existing instance, or create a new empty folder for database setup."
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url {
            UserDefaults.standard.set(url.standardizedFileURL.path, forKey: "instanceHome")
            state = "loading"
            render()
            refresh()
        }
    }

    @objc private func installApp() {
        guard !busy else { return }
        let files = FileManager.default
        if files.fileExists(atPath: destination.path) {
            replaceApp()
            return
        }
        let staging = destination.deletingLastPathComponent().appendingPathComponent(".Branespace-" + UUID().uuidString + ".app")
        do {
            try files.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
            try files.copyItem(at: Bundle.main.bundleURL, to: staging)
            try files.moveItem(at: staging, to: destination) // No replace; preserves quarantine.
            openInstalled()
        } catch {
            try? files.removeItem(at: staging)
            showError("Installation could not finish", "Check that your Applications folder is writable. Existing apps and instance data were retained.")
        }
    }

    private func replaceApp(confirmed: Bool = false) {
        if NSWorkspace.shared.runningApplications.contains(where: {
            $0.bundleURL?.standardizedFileURL.path == destination.standardizedFileURL.path
        }) {
            showError("Close the installed Branespace window", "Close the app in Applications, then return here. Its background instances may keep running; this updater will coordinate them after you confirm.")
            return
        }
        busy = true
        render()
        request("normal-update-plan") { reply in
            self.busy = false
            self.render()
            let state = reply["state"] as? String
            if state == "already_installed" { self.openInstalled(); return }
            if state == "workspace_review_required", let digest = reply["expected_update"] as? String {
                guard self.confirm("Remember this workspace for updates?",
                    "Your previous installation opened and paired the Personal workspace at \(self.home.path). Remember it so this and future app updates can maintain its selected database. The workspace stays stopped and Start at login stays off.",
                    "Remember workspace") else { return }
                self.busy = true
                self.render()
                self.request("remember-update-workspace", expectedUpdate: digest) { result in
                    self.busy = false
                    self.render()
                    if result["state"] as? String == "workspace_remembered" { self.replaceApp() }
                    else { self.showError("Workspace needs review", self.message(result["reason"] as? String ?? "")) }
                }
                return
            }
            guard ["update_ready", "update_repair_ready"].contains(state ?? ""),
                  let inspected = reply["expected_update"] as? String else {
                self.showError("App update needs attention", self.message(reply["reason"] as? String ?? ""))
                return
            }
            let repair = state == "update_repair_ready"
            guard (confirmed && !repair) || self.confirm(repair ? "Finish interrupted update?" : "Update installed Branespace?",
                repair
                    ? "Branespace will check this exact update and finish its remaining steps. A completed file replacement or database admission will not be repeated. Instances paused by this update will resume; other stopped instances stay stopped. Your workspaces and browser pairing stay in place."
                    : "Branespace will update this app and its registered instances, then restart the instances that are running now. Active work postpones the update. Your selected databases, workspaces and browser pairing stay in place. Stopped instances will stay stopped.",
                repair ? "Finish update" : "Update") else { return }
            self.busy = true
            self.render()
            self.request("normal-update", expectedUpdate: inspected) { result in
                self.busy = false
                self.render()
                if result["state"] as? String == "updated" { self.openInstalled() }
                else { self.showError("App update needs attention", self.message(result["reason"] as? String ?? "")) }
            }
        }
    }

    private func openInstalled() {
        // The installer has the same bundle identifier. Reusing its running
        // process would reopen this window instead of executing the installed app.
        let configuration = NSWorkspace.OpenConfiguration()
        configuration.createsNewApplicationInstance = true
        NSWorkspace.shared.openApplication(at: destination, configuration: configuration) { _, error in
            DispatchQueue.main.async {
                if error != nil { self.showError("Installed, but could not open", "Open Branespace from your Applications folder.") }
                else { NSApp.terminate(nil) }
            }
        }
    }

    private func confirm(_ title: String, _ text: String, _ action: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: action)
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == .alertFirstButtonReturn
    }

    private func showError(_ title: String, _ text: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.runModal()
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if busy { return .terminateCancel }
        guard let task = foreground, task.isRunning else {
            if checkingUpdates {
                quitting = true
                return .terminateLater
            }
            return .terminateNow
        }
        let closeMessage = reviewingStorage
            ? "Closing this app stops the storage review and its workspace. Your data and any pending maintenance are retained. Open Branespace again to continue; background startup has not resumed."
            : "Background startup is not enabled yet. Closing this app will stop this first-run workspace; its data will be kept."
        guard confirm(reviewingStorage ? "Stop storage review?" : "Stop first-time setup?", closeMessage, "Stop and close") else { return .terminateCancel }
        enabling = false; rebindingOrigin = false
        awaitingPairing = false; quitting = true
        task.terminate()
        DispatchQueue.global().async {
            task.waitUntilExit()
            DispatchQueue.main.async {
                if !self.checkingUpdates { NSApp.reply(toApplicationShouldTerminate: true) }
            }
        }
        return .terminateLater
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        NSApp.terminate(nil)
        return false
    }
}

@main
struct BranespaceDesktopEntry {
    static func main() {
        // Each native entry retains its own image. Foundation's child creation does
        // not inherit unrelated descriptors; BranespaceCLI acquires its own lease.
        let applicationLease: Int32 = {
            // URL.path may normalize Unicode filenames. Feed native custody the exact
            // filesystem spelling from realpath, just as the command launcher does.
            guard let application = realpath(Bundle.main.bundleURL.path, nil) else { return -1 }
            defer { free(application) }
            guard let location = Bundle.main.executableURL,
                  let executable = realpath(location.path, nil) else { return -1 }
            defer { free(executable) }
            return branespace_application_lease(executable, application, 0)
        }()
        guard applicationLease >= 0 else {
            let alert = NSAlert()
            alert.messageText = "Branespace could not start"
            alert.informativeText = String(cString: branespace_application_lease_error(applicationLease))
            alert.runModal()
            exit(126)
        }
        let delegate = DesktopApp()
        NSApplication.shared.delegate = delegate
        withExtendedLifetime(delegate) { NSApplication.shared.run() }
    }
}
