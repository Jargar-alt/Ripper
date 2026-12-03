import Foundation

enum ScriptKind: String {
    case albumdl = "albumdl.py"
    case albumq = "albumq.py"
}

struct ScriptRunner {
    enum RunnerError: LocalizedError {
        case scriptMissing(String)
        case pythonMissing
        case nonZeroExit(Int32, String)

        var errorDescription: String? {
            switch self {
            case .scriptMissing(let name):
                return "Bundled script not found: \(name). Copy Scripts/\(name) next to the app or rebuild with Scripts in Copy Bundle Resources."
            case .pythonMissing:
                return "python3 not found on PATH. Install Python 3.9+ (python.org or Homebrew)."
            case .nonZeroExit(let code, let tail):
                return "Process exited \(code). \(tail)"
            }
        }
    }

    /// Resolve python3 the same way a Terminal user would.
    static func pythonPath() -> String? {
        if let fromEnv = ProcessInfo.processInfo.environment["RIPPER_PYTHON"],
           FileManager.default.isExecutableFile(atPath: fromEnv) {
            return fromEnv
        }
        let candidates = [
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3",
            "\(NSHomeDirectory())/bin/python3",
        ]
        for path in candidates where FileManager.default.isExecutableFile(atPath: path) {
            return path
        }
        return which("python3")
    }

    static func which(_ name: String) -> String? {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/which")
        proc.arguments = [name]
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = Pipe()
        do {
            try proc.run()
            proc.waitUntilExit()
            guard proc.terminationStatus == 0 else { return nil }
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            let path = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
            return (path?.isEmpty == false) ? path : nil
        } catch {
            return nil
        }
    }

    static func scriptURL(_ kind: ScriptKind) -> URL? {
        let stem = kind.rawValue.replacingOccurrences(of: ".py", with: "")
        // 1) App bundle Resources/Scripts (Embed Scripts build phase)
        if let root = Bundle.main.resourceURL {
            let nested = root.appendingPathComponent("Scripts/\(kind.rawValue)")
            if FileManager.default.isReadableFile(atPath: nested.path) { return nested }
        }
        if let bundled = Bundle.main.url(forResource: stem, withExtension: "py", subdirectory: "Scripts") {
            return bundled
        }
        if let bundled = Bundle.main.url(forResource: stem, withExtension: "py") {
            return bundled
        }
        // 2) Dev: Scripts next to the .app or in the source tree while running from Xcode
        let fm = FileManager.default
        let extras: [URL] = [
            Bundle.main.bundleURL.deletingLastPathComponent().appendingPathComponent("Scripts/\(kind.rawValue)"),
            Bundle.main.bundleURL
                .deletingLastPathComponent() // .../Products/Debug
                .deletingLastPathComponent() // .../Products
                .deletingLastPathComponent() // .../Build
                .deletingLastPathComponent() // .../DerivedData/...
                .appendingPathComponent("Scripts/\(kind.rawValue)"),
            URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
                .appendingPathComponent("Scripts/\(kind.rawValue)"),
            URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("bin/\(kind.rawValue)"),
        ]
        for url in extras where fm.isReadableFile(atPath: url.path) {
            return url
        }
        // 3) Walk up from bundle looking for Scripts/
        var dir = Bundle.main.bundleURL
        for _ in 0..<8 {
            dir = dir.deletingLastPathComponent()
            let candidate = dir.appendingPathComponent("Scripts/\(kind.rawValue)")
            if fm.isReadableFile(atPath: candidate.path) {
                return candidate
            }
        }
        return nil
    }

    /// Run a script, streaming stdout/stderr line-by-line on a background queue.
    @discardableResult
    static func run(
        kind: ScriptKind,
        arguments: [String],
        environment: [String: String] = [:],
        onLine: @escaping @Sendable (String) -> Void
    ) throws -> Int32 {
        guard let python = pythonPath() else { throw RunnerError.pythonMissing }
        guard let script = scriptURL(kind) else { throw RunnerError.scriptMissing(kind.rawValue) }

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: python)
        proc.arguments = [script.path] + arguments
        proc.currentDirectoryURL = script.deletingLastPathComponent().deletingLastPathComponent()

        var env = ProcessInfo.processInfo.environment
        // Prefer Homebrew tools (yt-dlp, ffmpeg) when launched from Finder.
        let pathExtras = ["/opt/homebrew/bin", "/usr/local/bin", "\(NSHomeDirectory())/bin", "\(NSHomeDirectory())/.local/bin"]
        let existing = env["PATH"] ?? "/usr/bin:/bin"
        env["PATH"] = (pathExtras + [existing]).joined(separator: ":")
        env["PYTHONUNBUFFERED"] = "1"
        for (k, v) in environment { env[k] = v }
        proc.environment = env

        let out = Pipe()
        let err = Pipe()
        proc.standardOutput = out
        proc.standardError = err

        let group = DispatchGroup()

        func pump(_ handle: FileHandle) {
            group.enter()
            DispatchQueue.global(qos: .utility).async {
                defer { group.leave() }
                var leftover = Data()
                while true {
                    let chunk = handle.availableData
                    if chunk.isEmpty { break }
                    leftover.append(chunk)
                    while let range = leftover.range(of: Data([0x0A])) {
                        let lineData = leftover.subdata(in: leftover.startIndex..<range.lowerBound)
                        leftover.removeSubrange(leftover.startIndex..<range.upperBound)
                        if let line = String(data: lineData, encoding: .utf8) {
                            onLine(line)
                        }
                    }
                }
                if !leftover.isEmpty, let line = String(data: leftover, encoding: .utf8), !line.isEmpty {
                    onLine(line)
                }
            }
        }

        pump(out.fileHandleForReading)
        pump(err.fileHandleForReading)

        try proc.run()
        proc.waitUntilExit()
        group.wait()

        return proc.terminationStatus
    }

    static func runAsync(
        kind: ScriptKind,
        arguments: [String],
        onLine: @escaping @Sendable (String) -> Void,
        completion: @escaping @Sendable (Result<Int32, Error>) -> Void
    ) {
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                let code = try run(kind: kind, arguments: arguments, onLine: onLine)
                completion(.success(code))
            } catch {
                completion(.failure(error))
            }
        }
    }
}
