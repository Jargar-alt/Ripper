import Foundation

/// Locates the Python runtime and CLI tools shipped inside Ripper.app.
/// Prefer Application Support overrides (updated yt-dlp) over the bundled copy.
enum RipperToolchain {
    static let appSupportName = "Ripper"

    static var applicationSupport: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support")
        let dir = base.appendingPathComponent(appSupportName, isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    static var supportBin: URL {
        let dir = applicationSupport.appendingPathComponent("bin", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    /// `Ripper.app/Contents/Resources/runtime`
    static var runtimeRoot: URL? {
        if let res = Bundle.main.resourceURL {
            let nested = res.appendingPathComponent("runtime", isDirectory: true)
            if FileManager.default.fileExists(atPath: nested.path) { return nested }
        }
        // Dev: Vendor/runtime next to the project while iterating in Xcode
        var dir = Bundle.main.bundleURL
        for _ in 0..<10 {
            dir = dir.deletingLastPathComponent()
            let candidate = dir.appendingPathComponent("Vendor/runtime", isDirectory: true)
            if FileManager.default.fileExists(atPath: candidate.path) { return candidate }
        }
        return nil
    }

    static var bundledBin: URL? {
        runtimeRoot?.appendingPathComponent("bin", isDirectory: true)
    }

    static var bundledPython: URL? {
        guard let root = runtimeRoot else { return nil }
        let candidates = [
            root.appendingPathComponent("python/bin/python3"),
            root.appendingPathComponent("python/bin/python"),
        ]
        return candidates.first { FileManager.default.isExecutableFile(atPath: $0.path) }
    }

    static func pythonPath() -> String? {
        if let bundled = bundledPython { return bundled.path }
        return nil
    }

    /// Directory that holds ffmpeg/ffprobe (and fallback yt-dlp).
    static func ripperBinPath() -> String? {
        bundledBin?.path
    }

    static func ytDlpURL() -> URL? {
        let updated = supportBin.appendingPathComponent("yt-dlp")
        if FileManager.default.isExecutableFile(atPath: updated.path) {
            return updated
        }
        if let bundled = bundledBin?.appendingPathComponent("yt-dlp"),
           FileManager.default.isExecutableFile(atPath: bundled.path) {
            return bundled
        }
        return nil
    }

    /// Locked environment so child processes never see Homebrew/user PATH tools.
    static func processEnvironment(extra: [String: String] = [:]) -> [String: String] {
        var env: [String: String] = [:]
        // Keep a few safe Apple/system vars.
        let keep = ["HOME", "USER", "LOGNAME", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "LC_CTYPE",
                    "SSH_AUTH_SOCK", "__CF_USER_TEXT_ENCODING", "XPC_FLAGS", "XPC_SERVICE_NAME"]
        let current = ProcessInfo.processInfo.environment
        for key in keep {
            if let value = current[key] { env[key] = value }
        }

        var pathParts: [String] = []
        pathParts.append(supportBin.path)
        if let bin = bundledBin?.path { pathParts.append(bin) }
        if let py = bundledPython?.deletingLastPathComponent().path { pathParts.append(py) }
        pathParts.append(contentsOf: ["/usr/bin", "/bin", "/usr/sbin", "/sbin"])
        env["PATH"] = pathParts.joined(separator: ":")

        if let ripperBin = ripperBinPath() {
            env["RIPPER_BIN"] = ripperBin
        }
        if let python = pythonPath() {
            env["RIPPER_PYTHON"] = python
            // Keep pip from touching the user machine.
            env["PYTHONNOUSERSITE"] = "1"
            env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        }
        env["PYTHONUNBUFFERED"] = "1"
        env["YTDLP_NO_UPDATE_HINT"] = "1"

        // ffmpeg dylibs live next to the relocatable binaries we package.
        if let lib = runtimeRoot?.appendingPathComponent("lib", isDirectory: true).path,
           FileManager.default.fileExists(atPath: lib) {
            env["DYLD_FALLBACK_LIBRARY_PATH"] = lib
        }

        for (k, v) in extra { env[k] = v }
        return env
    }

    static func describe() -> String {
        let py = pythonPath() ?? "MISSING"
        let bin = ripperBinPath() ?? "MISSING"
        let ytdlp = ytDlpURL()?.path ?? "MISSING"
        return "python=\(py) ripper_bin=\(bin) yt-dlp=\(ytdlp)"
    }
}
