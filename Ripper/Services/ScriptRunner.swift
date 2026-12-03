import Foundation

enum ScriptKind: String {
    case albumdl = "albumdl.py"
    case albumq = "albumq.py"
}

struct ScriptRunner {
    enum RunnerError: LocalizedError {
        case scriptMissing(String)
        case pythonMissing
        case toolchainMissing
        case nonZeroExit(Int32, String)

        var errorDescription: String? {
            switch self {
            case .scriptMissing(let name):
                return "Bundled script not found: \(name)."
            case .pythonMissing:
                return "Bundled Python runtime missing. Rebuild Ripper with Vendor/runtime (see scripts/fetch-runtime.sh)."
            case .toolchainMissing:
                return "Bundled tools missing (yt-dlp/ffmpeg). Rebuild with scripts/fetch-runtime.sh."
            case .nonZeroExit(let code, let tail):
                return "Process exited \(code). \(tail)"
            }
        }
    }

    static func scriptURL(_ kind: ScriptKind) -> URL? {
        let stem = kind.rawValue.replacingOccurrences(of: ".py", with: "")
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
        // Dev fallback: Scripts/ at repo root
        var dir = Bundle.main.bundleURL
        for _ in 0..<10 {
            dir = dir.deletingLastPathComponent()
            let candidate = dir.appendingPathComponent("Scripts/\(kind.rawValue)")
            if FileManager.default.isReadableFile(atPath: candidate.path) {
                return candidate
            }
        }
        return nil
    }

    /// Run a script with the locked Ripper toolchain environment only.
    @discardableResult
    static func run(
        kind: ScriptKind,
        arguments: [String],
        environment: [String: String] = [:],
        onLine: @escaping @Sendable (String) -> Void
    ) throws -> Int32 {
        guard let python = RipperToolchain.pythonPath() else { throw RunnerError.pythonMissing }
        guard RipperToolchain.ripperBinPath() != nil else { throw RunnerError.toolchainMissing }
        guard let script = scriptURL(kind) else { throw RunnerError.scriptMissing(kind.rawValue) }

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: python)
        proc.arguments = [script.path] + arguments
        proc.currentDirectoryURL = script.deletingLastPathComponent().deletingLastPathComponent()
        proc.environment = RipperToolchain.processEnvironment(extra: environment)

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
