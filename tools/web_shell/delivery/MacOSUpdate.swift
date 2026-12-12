import Foundation
import CryptoKit

// Acquisition belongs to the native installer. The advisory index cannot select
// a signing identity, another origin, a command, or a local installation path.
struct DesktopUpdateCandidate {
    let configuration: Data
    let expectedDistribution: [String: Any]
    let download: URL
    let imageBytes: Int
    let imageDigest: String
    let team: String
    let version: String
    let revision: Int
    let architecture: String
    let minimumOS: String
    let maximumOS: String
    let compatibility: String

    static func matches(_ value: String, _ pattern: String) -> Bool {
        value.range(of: pattern, options: .regularExpression) == value.startIndex..<value.endIndex
    }

    static func document(_ url: URL) throws -> (Data, [String: Any]) {
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        let data = try file.read(upToCount: 65537) ?? Data()
        guard data.count <= 65536,
              let value = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw CocoaError(.fileReadCorruptFile)
        }
        return (data, value)
    }

    init(selection: [String: Any], proposal: String, resources: URL, info: [String: Any]) throws {
        func invalid() -> CocoaError { CocoaError(.fileReadCorruptFile) }
        let (raw, current) = try Self.document(resources.appendingPathComponent("distribution.json"))
        guard Self.matches(proposal, "^[0-9a-f]{64}$"),
              selection["state"] as? String == "update_selection",
              selection["status"] as? String == "selected",
              selection["proposal_sha256"] as? String == proposal,
              selection["configuration_sha256"] as? String == SHA256.hash(data: raw).map({ String(format: "%02x", $0) }).joined(),
              let distribution = selection["distribution"] as? [String: String],
              Set(distribution.keys) == Set(["origin", "channel", "track", "platform", "architecture", "installation_owner"]),
              distribution.allSatisfy({ current[$0.key] as? String == $0.value }),
              distribution["platform"] == "macos", distribution["installation_owner"] == "direct",
              ["staging", "production"].contains(distribution["channel"] ?? ""),
              ["stable", "preview"].contains(distribution["track"] ?? ""),
              let origin = distribution["origin"], let endpoint = URLComponents(string: origin),
              endpoint.scheme == "https", endpoint.host?.isEmpty == false,
              endpoint.user == nil, endpoint.password == nil, endpoint.path.isEmpty,
              endpoint.query == nil, endpoint.fragment == nil,
              let selected = selection["candidate"] as? [String: Any],
              selected["installation_owner"] as? String == "direct",
              selected["package_version"] is NSNull,
              let version = selected["version"] as? String,
              Self.matches(version, #"^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:(?:a|b|rc)[0-9]{1,4})?$"#),
              let revision = selected["revision"] as? NSNumber,
              CFGetTypeID(revision) != CFBooleanGetTypeID(),
              revision.doubleValue == Double(revision.intValue), (1...9999).contains(revision.intValue),
              let compatibility = selected["compatibility_sha256"] as? String,
              Self.matches(compatibility, "^sha256:[0-9a-f]{64}$"),
              let profile = selected["support_profile"] as? [String: Any],
              let architecture = profile["architecture"] as? String,
              ["arm64", "x86_64"].contains(architecture), architecture == distribution["architecture"],
              let os = profile["operating_system"] as? [String: Any], os["name"] as? String == "macos",
              let bounds = os["versions"] as? [String: String],
              let minimum = bounds["minimum"], let maximum = bounds["maximum_exclusive"],
              Self.matches(minimum, #"^[0-9]{1,3}\.[0-9]{1,3}(?:\.[0-9]{1,3})?$"#),
              Self.matches(maximum, #"^[0-9]{1,3}\.[0-9]{1,3}(?:\.[0-9]{1,3})?$"#),
              let delivery = selected["delivery"] as? [String: Any],
              let path = delivery["path"] as? String,
              Self.matches(path, "^/downloads/[a-zA-Z0-9_./-]+$"),
              path.split(separator: "/", omittingEmptySubsequences: false).dropFirst().allSatisfy({ !$0.isEmpty && $0 != "." && $0 != ".." }),
              let download = URL(string: origin + path),
              let digest = delivery["sha256"] as? String, Self.matches(digest, "^sha256:[0-9a-f]{64}$"),
              let bytes = delivery["bytes"] as? NSNumber, CFGetTypeID(bytes) != CFBooleanGetTypeID(),
              bytes.doubleValue == Double(bytes.intValue), (1...2147483648).contains(bytes.intValue),
              let team = info["BranespaceDeveloperTeamID"] as? String,
              Self.matches(team, "^[A-Z0-9]{10}$") else { throw invalid() }
        self.configuration = raw
        self.download = download
        self.imageBytes = bytes.intValue
        self.imageDigest = String(digest.dropFirst(7))
        self.team = team
        self.version = version
        self.revision = revision.intValue
        self.architecture = architecture
        self.minimumOS = minimum
        self.maximumOS = maximum
        self.compatibility = compatibility
        self.expectedDistribution = (distribution as [String: Any]).merging([
            "schema": "branespace.application_distribution.v1", "version": version,
            "compatibility_sha256": compatibility
        ], uniquingKeysWith: { _, new in new }).merging(["revision": revision.intValue] as [String: Any], uniquingKeysWith: { _, new in new })
    }

    var handoffArguments: [String] {
        ["--branespace-apply-update", expectedDistribution["origin"] as! String,
         expectedDistribution["channel"] as! String, expectedDistribution["track"] as! String,
         version, String(revision), compatibility, team, architecture]
    }

    func acceptsApplication(_ application: URL) throws -> Bool {
        let (_, distribution) = try Self.document(application.appendingPathComponent("Contents/Resources/distribution.json"))
        let data = try Data(contentsOf: application.appendingPathComponent("Contents/Info.plist"))
        guard let info = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any] else { return false }
        return NSDictionary(dictionary: distribution).isEqual(to: expectedDistribution) &&
            Self.acceptsHandoff(handoffArguments, distribution: distribution, info: info)
    }

    static func acceptsHandoff(_ arguments: [String], distribution: [String: Any], info: [String: Any]) -> Bool {
        guard arguments.count == 9, arguments[0] == "--branespace-apply-update",
              distribution["schema"] as? String == "branespace.application_distribution.v1",
              distribution["platform"] as? String == "macos", distribution["installation_owner"] as? String == "direct",
              distribution["origin"] as? String == arguments[1],
              distribution["channel"] as? String == arguments[2], distribution["track"] as? String == arguments[3],
              distribution["version"] as? String == arguments[4],
              let revision = distribution["revision"] as? NSNumber,
              CFGetTypeID(revision) != CFBooleanGetTypeID(), revision.stringValue == arguments[5],
              distribution["compatibility_sha256"] as? String == arguments[6],
              distribution["architecture"] as? String == arguments[8],
              info["BranespaceReleaseVersion"] as? String == arguments[4], info["CFBundleVersion"] as? String == arguments[5],
              info["BranespaceCompatibilitySHA256"] as? String == arguments[6],
              info["BranespaceDeveloperTeamID"] as? String == arguments[7],
              info["BranespaceArchitecture"] as? String == arguments[8] else { return false }
        return true
    }

    var curlArguments: [String] {
        // --disable precedes all other options, preventing personal curl config.
        // No redirects, retries, cookies, credentials, shell expansion or proxy.
        ["--disable", "--globoff", "--silent", "--show-error", "--fail", "--proto", "=https",
         "--tlsv1.2", "--noproxy", "*", "--connect-timeout", "15", "--max-time", "300",
         "--max-filesize", String(imageBytes), "--retry", "0", "--header", "Accept-Encoding: identity",
         "--output", "-", "--write-out", "%{http_code}", "--url", download.absoluteString]
    }

    static func captureResponse(_ reader: FileHandle, to output: FileHandle, expectedBytes: Int) throws {
        // Older system curl versions cannot bound an unknown-length response.
        // Keep only the final status suffix in memory and cap every disk write.
        var suffix = Data()
        var received = 0
        while let chunk = try reader.read(upToCount: 65536), !chunk.isEmpty {
            received += chunk.count
            guard received <= expectedBytes + 3 else { throw CocoaError(.fileReadTooLarge) }
            suffix.append(chunk)
            if suffix.count > 3 {
                try output.write(contentsOf: suffix.prefix(suffix.count - 3))
                suffix.removeFirst(suffix.count - 3)
            }
        }
        guard received == expectedBytes + 3, suffix == Data("200".utf8) else {
            throw CocoaError(.fileReadCorruptFile)
        }
        try output.synchronize()
    }

    func acquire(resources: URL) throws -> URL {
        let files = FileManager.default
        let workspace = files.temporaryDirectory.resolvingSymlinksInPath()
            .appendingPathComponent("branespace-update-" + UUID().uuidString, isDirectory: true)
        try files.createDirectory(at: workspace, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        // Retain uncertain or rejected downloads for inspection. Nothing here
        // stops a service, executes downloaded code or overwrites an application.
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/curl")
        task.arguments = curlArguments
        task.currentDirectoryURL = workspace
        task.environment = ["PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"]
        task.standardInput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        let response = Pipe()
        task.standardOutput = response
        let descriptor = open(workspace.appendingPathComponent("download.dmg").path,
                              O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard descriptor >= 0 else { throw CocoaError(.fileWriteUnknown) }
        let output = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? output.close() }
        try task.run()
        do {
            try Self.captureResponse(response.fileHandleForReading, to: output, expectedBytes: imageBytes)
        } catch {
            // Closing only our pipe ends curl's writer; never signal an app or
            // retry a partial transfer. curl also retains its finite time budget.
            try? response.fileHandleForReading.close()
            task.waitUntilExit()
            throw error
        }
        try response.fileHandleForReading.close()
        task.waitUntilExit()
        try output.close()
        guard task.terminationStatus == 0 else { throw CocoaError(.fileReadUnknown) }
        let arguments = [workspace.appendingPathComponent("download.dmg").path, workspace.path, team,
                         version, String(revision), architecture, minimumOS, maximumOS,
                         String(compatibility.dropFirst(7)), imageDigest, String(imageBytes)]
        let strings = arguments.map { strdup($0)! }
        defer { strings.forEach { free($0) } }
        let verified = strings.map { UnsafePointer<CChar>($0) as UnsafePointer<CChar>? }.withUnsafeBufferPointer {
            branespace_macos_acquire_update_image(Int32($0.count), $0.baseAddress)
        }
        guard verified == 1,
              try Self.document(resources.appendingPathComponent("distribution.json")).0 == configuration else {
            throw CocoaError(.fileReadCorruptFile)
        }
        let staged = workspace.appendingPathComponent("application")
        guard try acceptsApplication(staged) else { throw CocoaError(.fileReadCorruptFile) }
        let application = workspace.appendingPathComponent("Branespace.app", isDirectory: true)
        try files.moveItem(at: staged, to: application)
        return application
    }
}

// The shared GUI uses the already authenticated package bootstrap. Only this
// sealed program and closed, locally rechecked selection enter OS authorization.
extension DesktopUpdateCandidate {
    static func shellQuote(_ value: String) -> String {
        "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    func sharedProgram(application: URL, resources: URL, desktopPID: Int32) throws -> String {
        guard desktopPID > 1, try acceptsApplication(application),
              try Self.document(resources.appendingPathComponent("distribution.json")).0 == configuration else {
            throw CocoaError(.fileReadCorruptFile)
        }
        let templateFile = try FileHandle(forReadingFrom: resources.appendingPathComponent("package-bootstrap.txt"))
        defer { try? templateFile.close() }
        let templateData = try templateFile.read(upToCount: 65537) ?? Data()
        guard templateData.count <= 65536, let template = String(data: templateData, encoding: .utf8),
              template.components(separatedBy: "# ROOT_RELEASE_PINS").count == 2,
              template.components(separatedBy: "phase='installing or updating Branespace'").count == 2,
              template.hasPrefix("set -euo pipefail\n") else { throw CocoaError(.fileReadCorruptFile) }
        let helper = try FileHandle(forReadingFrom: application.appendingPathComponent("Contents/MacOS/BranespaceCLI"))
        defer { try? helper.close() }
        let helperBytes = try helper.read(upToCount: 16 * 1024 * 1024 + 1) ?? Data()
        guard !helperBytes.isEmpty, helperBytes.count <= 16 * 1024 * 1024 else { throw CocoaError(.fileReadTooLarge) }
        func sha(_ data: Data) -> String { SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() }
        let pins: [(String, String)] = [
            ("TEAM_ID", team), ("RELEASE_VERSION", version), ("BUNDLE_BUILD", String(revision)),
            ("ARCHITECTURE", architecture), ("OS_VERSION", minimumOS), ("OS_MAXIMUM_EXCLUSIVE", maximumOS),
            ("COMPATIBILITY_SHA256", String(compatibility.dropFirst(7))),
            ("IMAGE_SHA256", imageDigest), ("IMAGE_SIZE", String(imageBytes)),
            ("HELPER_SHA256", sha(helperBytes)), ("HELPER_SIZE", String(helperBytes.count)),
            ("EXPECTED_DISTRIBUTION", sha(configuration)), ("DESKTOP_PID", String(desktopPID))
        ]
        let binding = """
        require_selected_application() {
            installed='/Applications/Branespace.app'
            [ -d "$installed" ] && [ ! -L "$installed" ] || exit 75
            [ "$(/usr/bin/stat -f %u "$installed")" = 0 ] || exit 75
            selected=$(/usr/bin/shasum -a 256 "$installed/Contents/Resources/distribution.json")
            [ "${selected%% *}" = "$EXPECTED_DISTRIBUTION" ] || exit 75
        }
        require_selected_application
        """
        let block = pins.map { "readonly \($0.0)=\(Self.shellQuote($0.1))" }.joined(separator: "\n") + "\n" + binding
        let wait = """
        # Wait only for the requesting window to leave. Never signal a process;
        # native exclusive application custody remains the replacement gate.
        attempts=0
        while /bin/kill -0 "$DESKTOP_PID" 2>/dev/null; do
            [ "$attempts" -lt 30 ] || exit 75
            attempts=$((attempts + 1))
            /bin/sleep 1
        done
        require_selected_application
        phase='installing or updating Branespace'
        """
        return template.replacingOccurrences(of: "# ROOT_RELEASE_PINS", with: block)
            .replacingOccurrences(of: "phase='installing or updating Branespace'", with: wait)
    }

    static let sharedAuthorizationScript = """
    on run argv
        try
            set resultText to do shell script (item 1 of argv) with administrator privileges
            if resultText is not "Branespace updated." then error number 75
            do shell script "/usr/bin/open -n /Applications/Branespace.app"
        on error ignored number code
            if code is -128 then
                do shell script "/usr/bin/open -n /Applications/Branespace.app"
            else
                display alert "Branespace update needs attention" message "The update could not be confirmed. Its application files and update records have been retained for inspection. Do not repeat an uncertain update." buttons {"OK"} default button "OK" as warning
            end if
        end try
    end run
    """

    func launchSharedUpdate(application: URL, resources: URL) throws {
        guard resources.standardizedFileURL.path == "/Applications/Branespace.app/Contents/Resources",
              getuid() != 0, getuid() == geteuid(), getgid() == getegid() else {
            throw CocoaError(.fileReadNoPermission)
        }
        let program = try sharedProgram(application: application, resources: resources, desktopPID: getpid())
        let command = ["/usr/bin/env", "-i", "PATH=/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL=C",
                       "/bin/bash", "-c", program, "branespace-package-update",
                       application.deletingLastPathComponent().appendingPathComponent("release.dmg").path,
                       application.path].map(Self.shellQuote).joined(separator: " ")
        let arguments = (["/usr/bin/osascript", "-e", Self.sharedAuthorizationScript, command] as [String]).map { strdup($0)! }
        let environment = (["PATH=/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL=C"] as [String]).map { strdup($0)! }
        defer { arguments.forEach { free($0) }; environment.forEach { free($0) } }
        var actions: posix_spawn_file_actions_t?
        var attributes: posix_spawnattr_t?
        guard posix_spawn_file_actions_init(&actions) == 0 else { throw CocoaError(.executableNotLoadable) }
        defer { posix_spawn_file_actions_destroy(&actions) }
        guard posix_spawnattr_init(&attributes) == 0 else { throw CocoaError(.executableNotLoadable) }
        defer { posix_spawnattr_destroy(&attributes) }
        for descriptor in 0...2 {
            guard posix_spawn_file_actions_addopen(&actions, Int32(descriptor), "/dev/null", O_RDWR, 0) == 0 else {
                throw CocoaError(.executableNotLoadable)
            }
        }
        guard posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_CLOEXEC_DEFAULT)) == 0 else {
            throw CocoaError(.executableNotLoadable)
        }
        var argv: [UnsafeMutablePointer<CChar>?] = arguments.map { $0 } + [nil]
        var envp: [UnsafeMutablePointer<CChar>?] = environment.map { $0 } + [nil]
        var child: pid_t = 0
        guard posix_spawn(&child, "/usr/bin/osascript", &actions, &attributes, &argv, &envp) == 0 else {
            throw CocoaError(.executableNotLoadable)
        }
        // Dispatch is not installation success. The independent OS script owns
        // authorization, the final result, and reopening the installed window.
    }
}
