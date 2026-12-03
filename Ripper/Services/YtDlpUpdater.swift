import Foundation

enum YtDlpUpdater {
    static let downloadURL = URL(string: "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_macos")!

    enum UpdateError: LocalizedError {
        case downloadFailed(Int)
        case writeFailed(String)
        case notExecutable

        var errorDescription: String? {
            switch self {
            case .downloadFailed(let code): return "yt-dlp download failed (HTTP \(code))."
            case .writeFailed(let msg): return "Could not save yt-dlp: \(msg)"
            case .notExecutable: return "Downloaded yt-dlp is not executable."
            }
        }
    }

    /// Download the official macOS yt-dlp binary into Application Support.
    static func update(onStatus: @escaping @Sendable (String) -> Void) async throws -> URL {
        let dest = RipperToolchain.supportBin.appendingPathComponent("yt-dlp")
        let tmp = dest.appendingPathExtension("download")
        onStatus("Downloading yt-dlp_macos…")

        var request = URLRequest(url: downloadURL)
        request.setValue("Ripper/1.0", forHTTPHeaderField: "User-Agent")
        request.timeoutInterval = 120

        let (data, response) = try await URLSession.shared.data(for: request)
        let code = (response as? HTTPURLResponse)?.statusCode ?? -1
        guard (200...299).contains(code) else { throw UpdateError.downloadFailed(code) }
        guard !data.isEmpty else { throw UpdateError.downloadFailed(code) }

        do {
            if FileManager.default.fileExists(atPath: tmp.path) {
                try FileManager.default.removeItem(at: tmp)
            }
            try data.write(to: tmp, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: tmp.path)
            if FileManager.default.fileExists(atPath: dest.path) {
                try FileManager.default.removeItem(at: dest)
            }
            try FileManager.default.moveItem(at: tmp, to: dest)
        } catch {
            throw UpdateError.writeFailed(error.localizedDescription)
        }

        guard FileManager.default.isExecutableFile(atPath: dest.path) else {
            throw UpdateError.notExecutable
        }

        // Ad-hoc sign so Gatekeeper is less unhappy about a freshly downloaded binary.
        let sign = Process()
        sign.executableURL = URL(fileURLWithPath: "/usr/bin/codesign")
        sign.arguments = ["--force", "--sign", "-", dest.path]
        sign.standardOutput = Pipe()
        sign.standardError = Pipe()
        try? sign.run()
        sign.waitUntilExit()

        onStatus("Updated yt-dlp → \(dest.path)")
        return dest
    }

    static func currentVersion() -> String? {
        guard let url = RipperToolchain.ytDlpURL() else { return nil }
        let proc = Process()
        proc.executableURL = url
        proc.arguments = ["--version"]
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = Pipe()
        proc.environment = RipperToolchain.processEnvironment()
        do {
            try proc.run()
            proc.waitUntilExit()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            return String(data: data, encoding: .utf8)?
                .trimmingCharacters(in: .whitespacesAndNewlines)
        } catch {
            return nil
        }
    }
}
