import Foundation

enum DestinationResolver {
    static let dumbphoneMusic = URL(fileURLWithPath: "/Volumes/DUMBPHONE/Music")
    static let dumbphoneVolume = URL(fileURLWithPath: "/Volumes/DUMBPHONE")

    static var defaultDJMusic: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Music", isDirectory: true)
            .appendingPathComponent("DJ Music", isDirectory: true)
    }

    /// Prefer `/Volumes/DUMBPHONE/Music` when that volume is mounted;
    /// otherwise `~/Music/DJ Music`. Creates the folder if missing.
    static func preferredDestination(fileManager: FileManager = .default) -> URL {
        if isDumbphoneMounted(fileManager: fileManager) {
            ensureDirectory(dumbphoneMusic, fileManager: fileManager)
            return dumbphoneMusic
        }
        ensureDirectory(defaultDJMusic, fileManager: fileManager)
        return defaultDJMusic
    }

    static func isDumbphoneMounted(fileManager: FileManager = .default) -> Bool {
        var isDir: ObjCBool = false
        guard fileManager.fileExists(atPath: dumbphoneVolume.path, isDirectory: &isDir), isDir.boolValue else {
            return false
        }
        // Removable cards sometimes leave a stale folder; require Music or the volume root to be reachable.
        return fileManager.isWritableFile(atPath: dumbphoneVolume.path)
            || fileManager.fileExists(atPath: dumbphoneMusic.path)
    }

    static func ensureDirectory(_ url: URL, fileManager: FileManager = .default) {
        if !fileManager.fileExists(atPath: url.path) {
            try? fileManager.createDirectory(at: url, withIntermediateDirectories: true)
        }
    }

    static func displayLabel(for url: URL) -> String {
        if url.path == dumbphoneMusic.path {
            return "DUMBPHONE (/Volumes/DUMBPHONE/Music)"
        }
        if url.path == defaultDJMusic.path {
            return "DJ Music (~/Music/DJ Music)"
        }
        return url.path
    }
}
