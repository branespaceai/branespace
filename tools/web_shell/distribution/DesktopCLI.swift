import Darwin
import Foundation
import CoreFoundation

// Resolve the executable itself, including a terminal's PATH symlink, so the
// command remains paired with its app's runtime after relocation or replacement.
// execv preserves terminal IO, signals and the CLI's actual exit status.
func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(126)
}

// The update holder is a private copy of this native image, outside the app.
// It retains only already-owned gates/listeners and answers bounded inspection;
// it cannot install files, admit storage, start Python or clear an update hold.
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
        guard let bytes = nativeRead(client, count), let payload = nativeObject(bytes),
              let response = nativeUpdateResponse(payload, held), let body = nativeJSON(response) else { continue }
        let size = UInt32(body.count)
        let frame = Data([UInt8((size >> 24) & 255), UInt8((size >> 16) & 255),
                          UInt8((size >> 8) & 255), UInt8(size & 255)]) + body
        nativeWrite(client, frame)
    }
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
          let candidate = nativeDigest(request["candidate_sha256"]), previous != candidate,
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
    let response: [String: Any] = ["schema": "branespace.application_guard_result.v1",
                                    "update_id": update, "state": "held", "resumed": mode == "resume"]
    guard let body = nativeJSON(response) else { fail("Application update status is unavailable.") }
    nativeWrite(STDOUT_FILENO, body + Data([10]))
    // EOF, additional input or a lost controlling process closes the exclusive
    // descriptors but deliberately leaves the protected intent untouched.
    while true {
        var observation = pollfd(fd: STDIN_FILENO, events: Int16(POLLIN), revents: 0)
        if poll(&observation, 1, 1000) < 0 {
            if errno == EINTR { continue }
            exit(75)
        }
        if observation.revents != 0 { exit(75) }
    }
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
let location = URL(fileURLWithPath: String(cString: canonical))
free(canonical)
let binaries = location.deletingLastPathComponent()
let contents = binaries.deletingLastPathComponent()
guard binaries.lastPathComponent == "MacOS", contents.lastPathComponent == "Contents" else {
    fail("Keep the branespace command inside its complete Branespace app; link to it instead of copying it.")
}
let application = contents.deletingLastPathComponent().path
let applicationLease = branespace_application_lease(location.path, application, 1)
guard applicationLease >= 0 else {
    fail(String(cString: branespace_application_lease_error(applicationLease)))
}
let python = contents.appendingPathComponent("Resources/runtime/bin/python3.14").path
let arguments = [python, "-I", "-B", "-m", "branespace"] + CommandLine.arguments.dropFirst()
var pointers = arguments.map { strdup($0) }
guard pointers.allSatisfy({ $0 != nil }) else {
    fail("Branespace could not prepare its command arguments.")
}
pointers.append(nil)
_ = execv(python, &pointers)
pointers.forEach { free($0) }
fail("Branespace's bundled Python runtime could not start. Restore or reinstall the complete app.")
