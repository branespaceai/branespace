import ApplicationServices
import Foundation
import Metal

let display = CGMainDisplayID()
let modes = CGDisplayCopyAllDisplayModes(display, nil) as? [CGDisplayMode] ?? []
let before = CGDisplayCopyDisplayMode(display)
let eligible = modes.filter { $0.width >= 1280 && $0.width <= 1920 && $0.height >= 768 && $0.height <= 1200 && $0.isUsableForDesktopGUI() }
let best = eligible.sorted { left, right in
    abs(left.width - 1440) + abs(left.height - 900) < abs(right.width - 1440) + abs(right.height - 900)
}.first
var resolutionResult: Int32 = -1
if (before?.width ?? 0) < 1040, let best = best {
    resolutionResult = CGDisplaySetDisplayMode(display, best, nil).rawValue
}
let after = CGDisplayCopyDisplayMode(display)
let metal = MTLCreateSystemDefaultDevice()
let info: [String: Any] = [
    "physicalRamBytes": ProcessInfo.processInfo.physicalMemory,
    "logicalCpus": ProcessInfo.processInfo.activeProcessorCount,
    "metalDeviceAvailable": metal != nil,
    "metalRecommendedWorkingSet": metal?.recommendedMaxWorkingSetSize ?? 0,
    "existingAppKitPressAccess": AXIsProcessTrusted(),
    "reportedDisplayModes": modes.count,
    "availableWideModes": Set(eligible.map { "\($0.width)x\($0.height)" }).sorted(),
    "originalWidth": before?.width ?? 0, "originalHeight": before?.height ?? 0,
    "selectedWidth": after?.width ?? 0, "selectedHeight": after?.height ?? 0,
    "changeResult": resolutionResult
]
let data = try JSONSerialization.data(withJSONObject: info, options: [.sortedKeys])
print(String(data: data, encoding: .utf8)!)
