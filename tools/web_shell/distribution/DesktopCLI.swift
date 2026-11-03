import Darwin
import Foundation
import CoreFoundation
import CryptoKit

// Resolve the executable itself, including a terminal's PATH symlink, so the
// command remains paired with its app's runtime after relocation or replacement.
// execv preserves terminal IO, signals and the CLI's actual exit status.
func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(126)
}

// The update holder is a private copy of this native image, outside the app.
// It retains already-owned gates/listeners and may pass duplicates once to the
// exact same-user updater. It cannot install files or admit storage. Once the
// exact application update is complete it may exec the replacement native CLI
// in this same OS-managed process. A dispatched transfer is never repeated.
func nativeUUID(_ value: Any?) -> String? {
    guard let text = value as? String, let parsed = UUID(uuidString: text),
          parsed.uuidString.lowercased() == text else { return nil }
    return text
}

func nativeDigest(_ value: Any?) -> String? {
    guard let text = value as? String, text.utf8.count == 64,
          text.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else { return nil }
    return text
}

func nativeInteger(_ value: Any?) -> Int32? {
    guard let number = value as? NSNumber,
          CFGetTypeID(number) != CFBooleanGetTypeID(),
          number.doubleValue >= 0, number.doubleValue <= Double(Int32.max),
          number.doubleValue == Double(number.int32Value) else { return nil }
    return number.int32Value
}

func nativeJSON(_ value: [String: Any]) -> Data? {
    try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .withoutEscapingSlashes])
}

func nativeObject(_ data: Data) -> [String: Any]? {
    guard let value = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          nativeJSON(value) == data else { return nil }
    return value
}

func nativeRead(_ descriptor: Int32, _ count: Int) -> Data? {
    guard count > 0 && count <= 4096 else { return nil }
    var bytes = [UInt8](repeating: 0, count: count)
    var offset = 0
    let deadline = DispatchTime.now().uptimeNanoseconds + 2_000_000_000
    while offset < count {
        guard DispatchTime.now().uptimeNanoseconds < deadline else { return nil }
        var observation = pollfd(fd: descriptor, events: Int16(POLLIN), revents: 0)
        guard poll(&observation, 1, 100) >= 0 else {
            if errno == EINTR { continue }
            return nil
        }
        if observation.revents == 0 { continue }
        let received = bytes.withUnsafeMutableBytes {
            Darwin.read(descriptor, $0.baseAddress!.advanced(by: offset), count - offset)
        }
        if received < 0 && errno == EINTR { continue }
        guard received > 0 else { return nil }
        offset += received
    }
    return Data(bytes)
}

func nativeWrite(_ descriptor: Int32, _ data: Data) {
    var offset = 0
    let deadline = DispatchTime.now().uptimeNanoseconds + 2_000_000_000
    while offset < data.count && DispatchTime.now().uptimeNanoseconds < deadline {
        let written = data.withUnsafeBytes {
            Darwin.write(descriptor, $0.baseAddress!.advanced(by: offset), data.count - offset)
        }
        if written < 0 && errno == EINTR { continue }
        if written <= 0 { return }
        offset += written
    }
}

func nativeUpdateResponse(_ payload: [String: Any], _ held: [String: Any]) -> [String: Any]? {
    let fields: Set<String> = ["schema", "version", "request_id", "operation",
                               "generation_id", "update_id", "selection_digest"]
    guard Set(payload.keys) == fields,
          payload["schema"] as? String == "branespace.web_shell_update_request.v1",
          nativeInteger(payload["version"]) == 1,
          let requestID = nativeUUID(payload["request_id"]),
          let operation = payload["operation"] as? String,
          ["inspect_update", "prepare_update", "stop_update", "cancel_update"].contains(operation)
    else { return nil }
    let unbound = operation == "inspect_update" &&
        payload["generation_id"] as? String == "" && payload["update_id"] as? String == "" &&
        payload["selection_digest"] as? String == ""
    if !unbound && (nativeUUID(payload["generation_id"]) == nil ||
                    nativeUUID(payload["update_id"]) == nil || nativeDigest(payload["selection_digest"]) == nil) {
        return nil
    }
    let exact = unbound || ["generation_id", "update_id", "selection_digest"].allSatisfy {
        payload[$0] as? String == held[$0] as? String
    }
    let stopped = exact && operation != "cancel_update"
    return [
        "schema": "branespace.web_shell_update_result.v1", "version": 1,
        "request_id": requestID, "operation": operation,
        "generation_id": held["generation_id"]!,
        "update_id": unbound ? held["update_id"]! : payload["update_id"]!,
        "selection_digest": unbound ? held["selection_digest"]! : payload["selection_digest"]!,
        "state": stopped ? "stopped" : "unavailable",
    ]
}

func nativeCustodyRequest(_ payload: [String: Any], _ held: [String: Any]) -> String? {
    guard let operation = payload["operation"] as? String,
          ["receive_custody", "recover_custody", "inspect_custody", "take_over_custody", "resume_service"].contains(operation) else { return nil }
    var fields = Set(["schema", "version", "request_id", "operation",
                      "generation_id", "update_id", "selection_digest"])
    if operation == "take_over_custody" { fields.insert("receiver_token") }
    if operation == "resume_service" { fields.formUnion(["receiver_token", "application_intent"]) }
    guard Set(payload.keys) == fields,
          payload["schema"] as? String == "branespace.native_custody_request.v1",
          nativeInteger(payload["version"]) == 1, nativeUUID(payload["request_id"]) != nil,
          ["generation_id", "update_id", "selection_digest"].allSatisfy({
              payload[$0] as? String == held[$0] as? String
          }) else { return nil }
    return operation
}

func nativeFrame(_ value: [String: Any]) -> Data? {
    guard let body = nativeJSON(value), body.count <= 4092 else { return nil }
    let size = UInt32(body.count)
    return Data([UInt8((size >> 24) & 255), UInt8((size >> 16) & 255),
                 UInt8((size >> 8) & 255), UInt8(size & 255)]) + body
}

func nativeUpdateHold() -> Never {
    guard CommandLine.arguments.count == 4,
          let bootstrap = Int32(CommandLine.arguments[2]), bootstrap >= 3,
          let length = Int(CommandLine.arguments[3]),
          let raw = nativeRead(bootstrap, length), let held = nativeObject(raw),
          Set(held.keys) == Set(["schema", "directory_fd", "runtime_fd", "storage_fd", "control_fd",
                               "core_fd", "shell_fd", "generation_id", "update_id", "selection_digest"]),
          held["schema"] as? String == "branespace.native_update_hold.v1",
          nativeUUID(held["generation_id"]) != nil, nativeUUID(held["update_id"]) != nil,
          nativeDigest(held["selection_digest"]) != nil else {
        fail("Native update custody could not be admitted.")
    }
    let names = ["directory_fd", "runtime_fd", "storage_fd", "control_fd", "core_fd", "shell_fd"]
    let descriptors = names.compactMap { nativeInteger(held[$0]) }
    guard descriptors.count == names.count, !descriptors.contains(bootstrap) else {
        fail("Native update descriptors are invalid.")
    }
    guard branespace_validate_update_image() == 1 else {
        fail("Native update image custody is invalid.")
    }
    let custody = branespace_validate_update_custody(descriptors[0], descriptors[1], descriptors[2],
                                                    descriptors[3], descriptors[4], descriptors[5])
    guard custody == 1 else {
        fail("Native update custody could not be retained (check \(custody)).")
    }
    guard descriptors.withUnsafeBufferPointer({
        branespace_close_other_descriptors($0.baseAddress, Int32($0.count))
    }) == 1 else { fail("Native update descriptor custody is unavailable.") }
    guard chdir("/") == 0 else { fail("Native update workspace is unavailable.") }
    let control = descriptors[3]
    var transferState = "retained"
    var receiverToken = ""
    var receiverIdentity = [UInt64](repeating: 0, count: 3)
    var completion = [Int32](repeating: -1, count: 2)
    while true {
        var observation = pollfd(fd: control, events: Int16(POLLIN), revents: 0)
        if poll(&observation, 1, 1000) < 0 {
            if errno == EINTR { continue }
            fail("Native update inspection is unavailable.")
        }
        if observation.revents == 0 { continue }
        let client = accept(control, nil, nil)
        if client < 0 { continue }
        defer { close(client) }
        guard branespace_update_control_client(client) == 1,
              let header = nativeRead(client, 4) else { continue }
        let count = header.reduce(0) { ($0 << 8) | Int($1) }
        guard let bytes = nativeRead(client, count), let payload = nativeObject(bytes) else { continue }
        if let operation = nativeCustodyRequest(payload, held) {
            let recoverable = transferState == "dispatched" && receiverIdentity.withUnsafeBufferPointer {
                branespace_update_receiver_departed($0.baseAddress, completion[1]) == 1
            }
            let dispatch = (operation == "receive_custody" && transferState == "retained") ||
                (operation == "recover_custody" && recoverable)
            if dispatch {
                var peer = [UInt64](repeating: 0, count: 3)
                guard peer.withUnsafeMutableBufferPointer({
                    branespace_update_receiver_identity(client, $0.baseAddress) == 1
                }) else { continue }
                // Explicit exact-intent repair after OS proof of departure is a
                // new grant. Retire its old correlation before dispatching once.
                if operation == "recover_custody" {
                    if completion[1] >= 0 { close(completion[1]) }
                    completion = [-1, -1]
                    receiverToken = ""
                }
                receiverIdentity = peer
                transferState = branespace_validate_update_custody(descriptors[0], descriptors[1],
                    descriptors[2], descriptors[3], descriptors[4], descriptors[5]) == 1 ? "dispatched" : "unavailable"
                if transferState == "dispatched" {
                    if pipe(&completion) != 0 || completion.contains(where: { $0 < 3 }) ||
                       completion.contains(where: { fcntl($0, F_SETFD, FD_CLOEXEC) != 0 }) ||
                       fcntl(completion[1], F_SETNOSIGPIPE, 1) != 0 {
                        transferState = "unavailable"
                        for descriptor in completion where descriptor >= 0 { close(descriptor) }
                        completion = [-1, -1]
                    } else {
                        receiverToken = UUID().uuidString.lowercased()
                    }
                }
            }
            let sendRights = dispatch && transferState == "dispatched"
            if operation == "resume_service" {
                guard transferState == "dispatched", !receiverToken.isEmpty,
                      nativeUUID(payload["receiver_token"]) == receiverToken else { continue }
                // Exec preserves launchd's process ownership. It never spawns
                // a service under the installer, or signals takeover byte 1.
                transferState = "resume_failed"
                nativeResumeService(payload["application_intent"], held, descriptors, completion[1])
                var failed: UInt8 = 3
                _ = Darwin.write(completion[1], &failed, 1)
            }
            let takeOver = operation == "take_over_custody" && transferState == "dispatched" &&
                nativeUUID(payload["receiver_token"]) == receiverToken && !receiverToken.isEmpty
            var state = operation == "inspect_custody" && recoverable ? "recoverable" : transferState
            if operation == "take_over_custody" {
                guard takeOver else { continue }
                guard branespace_validate_update_custody(descriptors[0], descriptors[1], descriptors[2],
                                                        descriptors[3], descriptors[4], descriptors[5]) == 1 else { continue }
                // The receiver owns duplicates before authorizing this transition.
                // Stop accepting and close our originals before the independent
                // completion byte. A lost socket reply can then be read back
                // without repeating takeover or running two control servers.
                for descriptor in descriptors { close(descriptor) }
                var complete: UInt8 = 1
                guard Darwin.write(completion[1], &complete, 1) == 1 else { exit(75) }
                close(completion[1])
                state = "taken_over"
            }
            let response: [String: Any] = [
                "schema": "branespace.native_custody_result.v1", "version": 1,
                "request_id": payload["request_id"]!, "operation": operation,
                "generation_id": held["generation_id"]!, "update_id": held["update_id"]!,
                "selection_digest": held["selection_digest"]!, "state": state,
                "descriptor_count": sendRights ? descriptors.count + 1 : 0,
                "receiver_token": sendRights ? receiverToken : "",
            ]
            guard let frame = nativeFrame(response) else { continue }
            if sendRights {
                let transferred = descriptors + [completion[0]]
                _ = frame.withUnsafeBytes { bytes in transferred.withUnsafeBufferPointer {
                    branespace_send_update_custody(client, bytes.baseAddress, bytes.count,
                                                   $0.baseAddress, Int32($0.count))
                }}
                close(completion[0])
            } else { nativeWrite(client, frame) }
            if takeOver { exit(0) }
            continue
        }
        guard let response = nativeUpdateResponse(payload, held), let frame = nativeFrame(response) else { continue }
        nativeWrite(client, frame)
    }
}

func nativeResumeIntent(_ value: Any?, _ held: [String: Any]) -> (String, String, Data)? {
    guard let intent = value as? [String: Any],
          Set(intent.keys) == Set(["schema", "application", "owner", "update_id", "previous_sha256",
                                   "candidate_sha256", "registrations_sha256"]),
          intent["schema"] as? String == "branespace.application_update_intent.v1",
          let application = intent["application"] as? String, application.hasSuffix(".app"),
          application.utf8.count < 4096, !application.unicodeScalars.contains(where: { $0.value < 32 }),
          let owner = intent["owner"] as? String, ["direct", "homebrew"].contains(owner),
          intent["update_id"] as? String == held["update_id"] as? String,
          let previous = nativeDigest(intent["previous_sha256"]),
          let candidate = nativeDigest(intent["candidate_sha256"]),
          (owner == "homebrew" || previous != candidate),
          nativeDigest(intent["registrations_sha256"]) != nil,
          let raw = nativeJSON(intent), raw.count <= 4096,
          bundleHex(SHA256.hash(data: raw)) == held["selection_digest"] as? String else { return nil }
    return (application, candidate, raw)
}

func nativeResumeCompleted(_ application: String, _ held: [String: Any], _ intent: Data) -> Bool {
    guard let update = nativeUUID(held["update_id"]) else { return false }
    return application.withCString { path in update.withCString { identifier in intent.withUnsafeBytes {
        branespace_application_update_completed(path, identifier, $0.baseAddress, $0.count) == 1
    }}}
}

// Return only on failure. No arbitrary executable, command or environment is
// accepted from the controller; the target and Python module are fixed here.
func nativeResumeService(_ value: Any?, _ held: [String: Any], _ descriptors: [Int32], _ completion: Int32) {
    guard getuid() != 0, getuid() == geteuid(), getgid() == getegid(),
          let (application, candidate, intent) = nativeResumeIntent(value, held),
          nativeResumeCompleted(application, held, intent),
          branespace_validate_update_custody(descriptors[0], descriptors[1], descriptors[2],
                                            descriptors[3], descriptors[4], descriptors[5]) == 1,
          branespace_update_completion_writer(completion) == 1 else { return }
    let target = application + "/Contents/MacOS/BranespaceCLI"
    let lease = branespace_candidate_application_lease(target, application)
    guard lease >= 3 else { return }
    defer { close(lease) }
    guard (try? nativeBundleFingerprint(application)) == candidate,
          nativeResumeCompleted(application, held, intent) else { return }
    var home = [CChar](repeating: 0, count: 4096)
    guard branespace_update_home(descriptors[0], &home, home.count) == 1 else { return }
    var bootstrap = held
    bootstrap["schema"] = "branespace.native_service_resume.v1"
    bootstrap["application_intent"] = value
    bootstrap["completion_fd"] = completion
    bootstrap["home"] = String(cString: home)
    guard let raw = nativeJSON(bootstrap), raw.count <= 4096 else { return }
    nativeResumeExec(target, ["--branespace-service-resume"], raw,
                     descriptors + [completion, lease])
}

func nativeResumeExec(_ executable: String, _ prefix: [String], _ raw: Data, _ retained: [Int32]) {
    var channel = [Int32](repeating: -1, count: 2)
    guard pipe(&channel) == 0 else { return }
    defer { for descriptor in channel where descriptor >= 0 { close(descriptor) } }
    guard channel.allSatisfy({ $0 >= 3 }),
          raw.withUnsafeBytes({ Darwin.write(channel[1], $0.baseAddress, $0.count) }) == raw.count else { return }
    close(channel[1]); channel[1] = -1
    let keep = retained + [channel[0]]
    guard keep.withUnsafeBufferPointer({ branespace_close_other_descriptors($0.baseAddress, Int32($0.count)) }) == 1,
          keep.allSatisfy({ fcntl($0, F_SETFD, 0) == 0 }) else { return }
    let arguments = [executable] + prefix + [String(channel[0]), String(raw.count)]
    var pointers = arguments.map { strdup($0) }
    defer { pointers.forEach { free($0) } }
    guard pointers.allSatisfy({ $0 != nil }) else { return }
    pointers.append(nil)
    _ = execv(executable, &pointers)
}

func nativeServiceResume(_ application: String, _ python: String, _ lease: Int32) -> Never {
    guard getuid() != 0, getuid() == geteuid(), getgid() == getegid(),
          CommandLine.arguments.count == 4,
          let input = Int32(CommandLine.arguments[2]), input >= 3,
          let length = Int(CommandLine.arguments[3]), let raw = nativeRead(input, length),
          let held = nativeObject(raw),
          Set(held.keys) == Set(["schema", "directory_fd", "runtime_fd", "storage_fd", "control_fd",
                                "core_fd", "shell_fd", "completion_fd", "home", "generation_id",
                                "update_id", "selection_digest", "application_intent"]),
          held["schema"] as? String == "branespace.native_service_resume.v1",
          nativeUUID(held["generation_id"]) != nil, nativeUUID(held["update_id"]) != nil,
          let (selected, candidate, intent) = nativeResumeIntent(held["application_intent"], held),
          selected == application, nativeResumeCompleted(application, held, intent),
          (try? nativeBundleFingerprint(application)) == candidate else {
        fail("The exact application update could not resume its service.")
    }
    let names = ["directory_fd", "runtime_fd", "storage_fd", "control_fd", "core_fd", "shell_fd", "completion_fd"]
    let descriptors = names.compactMap { nativeInteger(held[$0]) }
    var home = [CChar](repeating: 0, count: 4096)
    guard descriptors.count == names.count, Set(descriptors).count == names.count,
          !descriptors.contains(input), !descriptors.contains(lease),
          branespace_validate_update_custody(descriptors[0], descriptors[1], descriptors[2],
                                            descriptors[3], descriptors[4], descriptors[5]) == 1,
          branespace_update_completion_writer(descriptors[6]) == 1,
          branespace_update_home(descriptors[0], &home, home.count) == 1,
          String(cString: home) == held["home"] as? String,
          nativeResumeCompleted(application, held, intent) else {
        fail("Native service resume custody is unavailable.")
    }
    nativeResumeExec(python, ["-I", "-B", "-m", "branespace.app.runtime.custody.native_resume"],
                     raw, descriptors + [lease])
    fail("The updated service runtime could not start. Inspect the unfinished update.")
}

// Same canonical tree fingerprint as desktop.bundles: bytes, modes and
// contained relative links. It detects replacement; it is not publisher trust.
enum NativeBundleFailure: Error { case changed }

func bundleHex<D: Sequence>(_ digest: D) -> String where D.Element == UInt8 {
    let alphabet = Array("0123456789abcdef".utf8)
    return String(decoding: digest.flatMap { [alphabet[Int($0 >> 4)], alphabet[Int($0 & 15)]] }, as: UTF8.self)
}

func bundleQuoted(_ text: String) -> String {
    let hex = Array("0123456789abcdef".utf8)
    var bytes: [UInt8] = [34]
    for unit in text.utf16 {
        switch unit {
        case 34: bytes += [92, 34]
        case 92: bytes += [92, 92]
        case 8: bytes += [92, 98]
        case 9: bytes += [92, 116]
        case 10: bytes += [92, 110]
        case 12: bytes += [92, 102]
        case 13: bytes += [92, 114]
        case 32...126: bytes.append(UInt8(unit))
        default:
            bytes += [92, 117, hex[Int((unit >> 12) & 15)], hex[Int((unit >> 8) & 15)],
                      hex[Int((unit >> 4) & 15)], hex[Int(unit & 15)]]
        }
    }
    bytes.append(34)
    return String(decoding: bytes, as: UTF8.self)
}

func bundleSame(_ first: stat, _ second: stat) -> Bool {
    first.st_dev == second.st_dev && first.st_ino == second.st_ino && first.st_mode == second.st_mode &&
    first.st_uid == second.st_uid && first.st_nlink == second.st_nlink && first.st_size == second.st_size &&
    first.st_mtimespec.tv_sec == second.st_mtimespec.tv_sec && first.st_mtimespec.tv_nsec == second.st_mtimespec.tv_nsec &&
    first.st_ctimespec.tv_sec == second.st_ctimespec.tv_sec && first.st_ctimespec.tv_nsec == second.st_ctimespec.tv_nsec
}

func bundleInfo(_ path: String) throws -> stat {
    var info = stat()
    guard lstat(path, &info) == 0 else { throw NativeBundleFailure.changed }
    return info
}

func bundleChildren(_ path: String, _ before: stat, _ limit: Int) throws -> [String] {
    let descriptor = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    guard descriptor >= 0 else { throw NativeBundleFailure.changed }
    var opened = stat()
    guard fstat(descriptor, &opened) == 0, bundleSame(before, opened) else {
        close(descriptor); throw NativeBundleFailure.changed
    }
    guard let directory = fdopendir(descriptor) else {
        close(descriptor); throw NativeBundleFailure.changed
    }
    defer { closedir(directory) }
    var names = [String]()
    while true {
        errno = 0
        guard let entry = readdir(directory) else {
            guard errno == 0 else { throw NativeBundleFailure.changed }
            break
        }
        let length = Int(entry.pointee.d_namlen)
        let name = withUnsafeBytes(of: entry.pointee.d_name) { bytes -> String? in
            guard length > 0 && length < bytes.count else { return nil }
            return String(bytes: bytes.prefix(length), encoding: .utf8)
        }
        guard let name = name else { throw NativeBundleFailure.changed }
        if name == "." || name == ".." { continue }
        guard names.count < limit else { throw NativeBundleFailure.changed }
        names.append(name)
    }
    return names.sorted { $0.utf8.lexicographicallyPrecedes($1.utf8) }
}

func bundleFileDigest(_ path: String, _ before: stat) throws -> String {
    let descriptor = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard descriptor >= 0 else { throw NativeBundleFailure.changed }
    defer { close(descriptor) }
    var opened = stat()
    guard fstat(descriptor, &opened) == 0, bundleSame(before, opened) else { throw NativeBundleFailure.changed }
    var digest = SHA256()
    var remaining = before.st_size
    var buffer = [UInt8](repeating: 0, count: 65536)
    while remaining > 0 {
        let count = buffer.withUnsafeMutableBytes { read(descriptor, $0.baseAddress, min($0.count, Int(remaining))) }
        if count < 0 && errno == EINTR { continue }
        guard count > 0 else { throw NativeBundleFailure.changed }
        digest.update(data: Data(buffer.prefix(count)))
        remaining -= off_t(count)
    }
    var extra: UInt8 = 0
    guard read(descriptor, &extra, 1) == 0,
          fstat(descriptor, &opened) == 0, bundleSame(before, opened) else { throw NativeBundleFailure.changed }
    return bundleHex(digest.finalize())
}

func nativeBundleFingerprint(_ root: String) throws -> String {
    guard let resolvedRoot = realpath(root, nil) else { throw NativeBundleFailure.changed }
    let canonical = String(cString: resolvedRoot)
    free(resolvedRoot)
    guard canonical == root, (try bundleInfo(root)).st_mode & mode_t(S_IFMT) == mode_t(S_IFDIR) else {
        throw NativeBundleFailure.changed
    }
    var digest = SHA256(), pending = [root]
    var count = 0
    var total: off_t = 0
    while let path = pending.popLast() {
        count += 1
        guard count <= 100000 else { throw NativeBundleFailure.changed }
        let before = try bundleInfo(path)
        let type = before.st_mode & mode_t(S_IFMT)
        guard before.st_uid == getuid() || before.st_uid == 0 else { throw NativeBundleFailure.changed }
        guard type == mode_t(S_IFLNK) || (before.st_mode & 0o022) == 0 else { throw NativeBundleFailure.changed }
        let relative = path == root ? "." : String(decoding: path.utf8.dropFirst(root.utf8.count + 1), as: UTF8.self)
        let mode = before.st_mode & 0o7777
        var record: String
        if type == mode_t(S_IFDIR) {
            let children = try bundleChildren(path, before, 100000 - count - pending.count)
            pending += children.reversed().map { path + "/" + $0 }
            record = "{\"kind\":\"directory\",\"mode\":\(mode),\"path\":\(bundleQuoted(relative))}\n"
        } else if type == mode_t(S_IFLNK) {
            var bytes = [UInt8](repeating: 0, count: 4096)
            let length = bytes.withUnsafeMutableBytes { readlink(path, $0.baseAddress, $0.count) }
            guard length > 0 && length < bytes.count,
                  let target = String(bytes: bytes.prefix(length), encoding: .utf8), !target.hasPrefix("/"),
                  let resolved = realpath(path, nil) else { throw NativeBundleFailure.changed }
            let destination = String(cString: resolved)
            free(resolved)
            guard destination == root || destination.utf8.starts(with: (root + "/").utf8) else {
                throw NativeBundleFailure.changed
            }
            record = "{\"kind\":\"link\",\"mode\":\(mode),\"path\":\(bundleQuoted(relative)),\"target\":\(bundleQuoted(target))}\n"
        } else if type == mode_t(S_IFREG), before.st_nlink == 1, before.st_size >= 0,
                  before.st_size <= 8 * 1024 * 1024 * 1024 - total {
            total += before.st_size
            let content = try bundleFileDigest(path, before)
            record = "{\"kind\":\"file\",\"mode\":\(mode),\"path\":\(bundleQuoted(relative)),\"sha256\":\"\(content)\"}\n"
        } else { throw NativeBundleFailure.changed }
        guard bundleSame(before, try bundleInfo(path)) else { throw NativeBundleFailure.changed }
        digest.update(data: Data(record.utf8))
    }
    return bundleHex(digest.finalize())
}

// Installer-only custody primitive. Candidate authentication and complete
// consumer settlement belong to the owning update operation before this call.
// Closing this helper does not complete an update or remove the persisted hold.
func nativeApplicationGuard() -> Never {
    guard CommandLine.arguments.count == 3,
          let count = Int(CommandLine.arguments[2]), let raw = nativeRead(STDIN_FILENO, count),
          let request = nativeObject(raw),
          Set(request.keys) == Set(["schema", "mode", "application", "owner", "update_id",
                                    "previous_sha256", "candidate_sha256", "registrations_sha256"]),
          request["schema"] as? String == "branespace.application_guard_request.v1",
          let mode = request["mode"] as? String, ["begin", "resume"].contains(mode),
          let application = request["application"] as? String,
          application.utf8.count < 4096, !application.unicodeScalars.contains(where: { $0.value < 32 }),
          let owner = request["owner"] as? String, ["direct", "homebrew"].contains(owner),
          let update = nativeUUID(request["update_id"]),
          let previous = nativeDigest(request["previous_sha256"]),
          let candidate = nativeDigest(request["candidate_sha256"]),
          (owner == "homebrew" || previous != candidate),
          nativeDigest(request["registrations_sha256"]) != nil,
          branespace_validate_package_guard_image() == 1 else {
        fail("Application update guard request could not be admitted.")
    }
    var intent = request
    intent.removeValue(forKey: "mode")
    intent["schema"] = "branespace.application_update_intent.v1"
    guard let payload = nativeJSON(intent), payload.count <= 4096 else {
        fail("Application update intent is invalid.")
    }
    let package = owner == "homebrew"
    var parentInfo = stat(), installedInfo = stat()
    let parent = (application as NSString).deletingLastPathComponent
    guard !(getuid() == 0 && !package),
          !package || (lstat(parent, &parentInfo) == 0 &&
                       parentInfo.st_mode & S_IFMT == S_IFDIR && parentInfo.st_uid == 0) else {
        fail("Application update guard requires its installation owner.")
    }
    let ownerMatches = !package || (lstat(application, &installedInfo) == 0 &&
        installedInfo.st_mode & S_IFMT == S_IFDIR && installedInfo.st_uid == 0 &&
        installedInfo.st_mode & 0o022 == 0)
    let respond = { (state: String) in
        let response: [String: Any] = ["schema": "branespace.application_guard_result.v1",
                                      "update_id": update, "state": state, "resumed": mode == "resume"]
        guard let body = nativeJSON(response) else { exit(75) }
        nativeWrite(STDOUT_FILENO, body + Data([10]))
    }
    let completed = { () -> Bool in
        application.withCString { path in
            update.withCString { identifier in
                payload.withUnsafeBytes { bytes in
                    branespace_application_update_completed(path, identifier, bytes.baseAddress, bytes.count) == 1
                }
            }
        }
    }
    // Read back a lost completion acknowledgement. This neither repeats a
    // replacement nor clears a pending update, including a later update.
    if mode == "resume", ownerMatches, completed(),
       let observed = try? nativeBundleFingerprint(application), observed == candidate, completed() {
        respond("completed")
        exit(0)
    }
    // An ordinary account can read exact package completion, but cannot acquire
    // the installer's file hold, clear a pending hold or publish its receipt.
    guard !package || getuid() == 0 else {
        fail("Application update guard requires its installation owner.")
    }
    var retained = [Int32](repeating: -1, count: 4)
    let result = application.withCString { path in
        payload.withUnsafeBytes { bytes in
            retained.withUnsafeMutableBufferPointer {
                branespace_application_update_guard(path, bytes.baseAddress, bytes.count,
                                                     mode == "resume" ? 1 : 0, $0.baseAddress)
            }
        }
    }
    guard result == 1 else { fail("Application update guard is unavailable (check \(result)).") }
    let descriptors = retained.filter { $0 >= 0 }
    guard descriptors.withUnsafeBufferPointer({
        branespace_close_other_descriptors($0.baseAddress, Int32($0.count))
    }) == 1, chdir("/") == 0 else { fail("Application update custody is unavailable.") }
    let guardCurrent = { () -> Bool in
        application.withCString { path in
            payload.withUnsafeBytes { bytes in
                retained.withUnsafeBufferPointer {
                    branespace_application_update_guard_current(path, bytes.baseAddress, bytes.count, $0.baseAddress) == 1
                }
            }
        }
    }
    if mode == "begin" {
        guard guardCurrent(), let observed = try? nativeBundleFingerprint(application),
              observed == previous, guardCurrent() else {
            fail("The installed application or its update guard changed. Reconcile this update before starting it.")
        }
    }
    respond("held")
    // EOF, malformed commands or a lost controller close process custody while
    // preserving the intent. Byte verification alone never clears the hold.
    while true {
        var observation = pollfd(fd: STDIN_FILENO, events: Int16(POLLIN), revents: 0)
        if poll(&observation, 1, 1000) < 0 {
            if errno == EINTR { continue }
            exit(75)
        }
        if observation.revents == 0 { continue }
        guard let header = nativeRead(STDIN_FILENO, 4) else { exit(75) }
        let length = header.reduce(0) { ($0 << 8) | Int($1) }
        guard let bytes = nativeRead(STDIN_FILENO, length), let command = nativeObject(bytes),
              Set(command.keys) == Set(["schema", "operation", "update_id"]),
              command["schema"] as? String == "branespace.application_guard_command.v1",
              let operation = command["operation"] as? String,
              ["verify_candidate", "complete_update"].contains(operation),
              command["update_id"] as? String == update else { exit(75) }
        var state = "guard_changed"
        if guardCurrent() {
            let observed = try? nativeBundleFingerprint(application)
            if guardCurrent() { state = observed == candidate ? "candidate_bytes_verified" : "candidate_mismatch" }
        }
        if operation == "complete_update", state == "candidate_bytes_verified" {
            // The trusted installer has settled its private consumers and
            // storage before sending this command. Only application custody is
            // released here, after another complete candidate-byte inspection.
            let result = application.withCString { path in
                update.withCString { identifier in
                    payload.withUnsafeBytes { bytes in
                        retained.withUnsafeBufferPointer {
                            branespace_application_update_complete(path, identifier, bytes.baseAddress,
                                                                  bytes.count, $0.baseAddress)
                        }
                    }
                }
            }
            respond(result == 1 ? "completed" : "completion_unverified")
            exit(result == 1 ? 0 : 75)
        }
        respond(state)
    }
}

if let option = CommandLine.arguments.dropFirst().first,
   ["--branespace-macos-package-image", "--branespace-macos-package-prepare-image",
    "--branespace-macos-package-stage",
    "--branespace-macos-package-apply", "--branespace-macos-package-install",
    "--branespace-macos-package-update",
    "--branespace-macos-package-repair", "--branespace-homebrew-detach",
    "--branespace-homebrew-attach", "--branespace-homebrew-repair"].contains(option) {
    exit(branespace_macos_package_update_command(CommandLine.argc, CommandLine.unsafeArgv))
}

if let option = CommandLine.arguments.dropFirst().first,
   ["--branespace-package-transaction", "--branespace-package-repair",
    "--branespace-package-restore"].contains(option) {
    branespace_package_transaction_command(CommandLine.argc, CommandLine.unsafeArgv)
}

if CommandLine.arguments.dropFirst().first == "--branespace-package-retire" {
    exit(branespace_package_retirement_command(CommandLine.argc, CommandLine.unsafeArgv))
}

if let option = CommandLine.arguments.dropFirst().first,
   ["--branespace-package-remove", "--branespace-finish-package-removal"].contains(option) {
    exit(branespace_macos_package_removal_command(CommandLine.argc, CommandLine.unsafeArgv))
}

if CommandLine.arguments.dropFirst().first == "--branespace-application-guard" {
    nativeApplicationGuard()
}

if CommandLine.arguments.dropFirst().first == "--branespace-update-hold" {
    nativeUpdateHold()
}

var capacity: UInt32 = 0
_ = _NSGetExecutablePath(nil, &capacity)
guard capacity > 0 && capacity <= 1_048_576 else {
    fail("Branespace could not locate its command launcher.")
}
var executable = [CChar](repeating: 0, count: Int(capacity))
guard _NSGetExecutablePath(&executable, &capacity) == 0,
      let canonical = realpath(executable, nil) else {
    fail("Branespace could not locate its command launcher.")
}
let location = String(cString: canonical)
free(canonical)
// URL.path normalizes non-ASCII filenames on macOS. Keep realpath's exact
// filesystem spelling for native byte/path checks and inherited lease identity.
let components = location.split(separator: "/", omittingEmptySubsequences: false)
guard components.count > 3, components[components.count - 2] == "MacOS",
      components[components.count - 3] == "Contents" else {
    fail("Keep the branespace command inside its complete Branespace app; link to it instead of copying it.")
}
let application = components.dropLast(3).joined(separator: "/")
if CommandLine.arguments.dropFirst().first == "--branespace-package-consumers" {
    guard components.last == "BranespaceCLI" else {
        fail("Package registration requires the Branespace command launcher.")
    }
    application.withCString { app in
        location.withCString { command in
            branespace_consumer_command(CommandLine.argc, CommandLine.unsafeArgv, app, command)
        }
    }
}
let applicationLease = branespace_application_lease(location, application, 1)
guard applicationLease >= 0 else {
    fail(String(cString: branespace_application_lease_error(applicationLease)))
}
let python = application + "/Contents/Resources/runtime/bin/python3.14"
if CommandLine.arguments.dropFirst().first == "--branespace-service-resume" {
    nativeServiceResume(application, python, applicationLease)
}
let preflightingOwner = CommandLine.arguments.dropFirst().first == "--branespace-package-owner-preflight"
let inspectingOwner = preflightingOwner || CommandLine.arguments.dropFirst().first == "--branespace-package-owner-inspect"
let repairingOwner = CommandLine.arguments.dropFirst().first == "--branespace-package-owner-repair"
let updatingOwner = repairingOwner || CommandLine.arguments.dropFirst().first == "--branespace-package-owner-update"
let retiringOwner = CommandLine.arguments.dropFirst().first == "--branespace-package-owner-retirement"
let homebrewOwner = CommandLine.arguments.dropFirst().first == "--branespace-homebrew-owner"
if updatingOwner || retiringOwner || homebrewOwner {
    guard components.last == "BranespaceCLI", CommandLine.argc == 2,
          branespace_owner_update_peer() == 1 else {
        fail("Package lifecycle changes require their native installation owner.")
    }
}
if inspectingOwner {
    guard components.last == "BranespaceCLI", CommandLine.argc == 2,
          getuid() != 0, getuid() == geteuid(), getgid() == getegid() else {
        fail("Package owner inspection requires an ordinary account.")
    }
}
let arguments = homebrewOwner
    ? [python, "-I", "-B", "-m", "branespace.app.runtime.custody.homebrew.worker", application]
    : retiringOwner
    ? [python, "-I", "-B", "-m", "branespace.app.runtime.custody.updates",
       "--package-owner-retirement", application]
    : updatingOwner
    ? [python, "-I", "-B", "-m", "branespace.app.runtime.custody.direct_update",
       repairingOwner ? "--package-owner-repair" : "--package-owner-update", application]
    : inspectingOwner
    ? [python, "-I", "-B", "-m", "branespace.app.runtime.custody.registrations",
       preflightingOwner ? "--package-owner-preflight" : "--package-owner-inspect", application]
    : [python, "-I", "-B", "-m", "branespace"] + CommandLine.arguments.dropFirst()
var pointers = arguments.map { strdup($0) }
guard pointers.allSatisfy({ $0 != nil }) else {
    fail("Branespace could not prepare its command arguments.")
}
pointers.append(nil)
_ = execv(python, &pointers)
pointers.forEach { free($0) }
fail("Branespace's bundled Python runtime could not start. Restore or reinstall the complete app.")
