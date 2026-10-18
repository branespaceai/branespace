import Darwin
import Foundation

// Resolve the executable itself, including a terminal's PATH symlink, so the
// command remains paired with its app's runtime after relocation or replacement.
// execv preserves terminal IO, signals and the CLI's actual exit status.
func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(126)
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
