import Darwin
import Foundation

let bundleURL = Bundle.main.bundleURL
let projectDir = bundleURL.deletingLastPathComponent()
let venvPython = projectDir.appendingPathComponent(".venv/bin/python3")

func showAlert(_ message: String) {
    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
    let escaped = message.replacingOccurrences(of: "\"", with: "\\\"")
    proc.arguments = [
        "-e",
        "display dialog \"\(escaped)\" buttons {\"OK\"} default button \"OK\" with icon stop with title \"DropSort\""
    ]
    try? proc.run()
    proc.waitUntilExit()
}

let fm = FileManager.default
if !fm.isExecutableFile(atPath: venvPython.path) {
    let setup = Process()
    setup.executableURL = URL(fileURLWithPath: "/bin/bash")
    setup.currentDirectoryURL = projectDir
    setup.arguments = [
        "-lc",
        "python3 -m venv .venv && .venv/bin/pip install -r requirements.txt > /tmp/dropsort_setup.log 2>&1"
    ]
    do {
        try setup.run()
        setup.waitUntilExit()
        if setup.terminationStatus != 0 {
            showAlert("First-time setup failed. See /tmp/dropsort_setup.log for details.")
            exit(1)
        }
    } catch {
        showAlert("Failed to initialize DropSort environment: \(error.localizedDescription)")
        exit(1)
    }
}

fm.changeCurrentDirectoryPath(projectDir.path)
setenv("PYTHONPATH", projectDir.path, 1)
setenv("PYTHONUNBUFFERED", "1", 1)

// Replace this process in-place with Python so LaunchServices tracks QApplication directly.
var args = [venvPython.path, "-m", "dropsort"]
for arg in CommandLine.arguments.dropFirst() {
    // macOS LaunchServices passes -psn_... when launched from Finder; strip it for argparse
    if !arg.hasPrefix("-psn_") {
        args.append(arg)
    }
}

let cArgs = args.map { strdup($0) } + [nil]
execv(venvPython.path, cArgs)

// Only reached if execv fails
let errMsg = String(cString: strerror(errno))
showAlert("Failed to launch DropSort: \(errMsg)")
exit(1)
