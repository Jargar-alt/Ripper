import Foundation
import AppKit
import Combine

enum DownloadEngine: String, CaseIterable, Identifiable {
    case albumdl = "albumdl (direct)"
    case albumq = "albumq (queue)"

    var id: String { rawValue }
}

@MainActor
final class AppState: ObservableObject {
    @Published var searchText = ""
    @Published var results: [AlbumResult] = []
    @Published var isSearching = false
    @Published var searchError: String?
    @Published var queue: [QueueItem] = []
    @Published var logLines: [String] = []
    @Published var isRunning = false
    @Published var destinationPath: String
    @Published var usingDumbphone = false
    @Published var engine: DownloadEngine = .albumdl
    @Published var dryRun = false
    @Published var isUpdatingYtDlp = false
    @Published var ytDlpVersion: String?

    private let searcher = AppleMusicSearch()
    private var searchTask: Task<Void, Never>?

    init() {
        // First launch only: pick preferred dest once. Never auto-switch afterward.
        let dest = DestinationResolver.preferredDestination()
        DestinationResolver.ensureDirectory(dest)
        self.destinationPath = dest.path
        self.usingDumbphone = DestinationResolver.isDumbphoneMounted()
        appendLog("Ripper ready. Destination: \(DestinationResolver.displayLabel(for: dest))")
        appendLog("Toolchain: \(RipperToolchain.describe())")
        if let err = RipperToolchain.missingToolsError() {
            appendLog("ERROR: \(err)")
        }
        ytDlpVersion = YtDlpUpdater.currentVersion()
    }

    func updateYtDlp() {
        guard !isUpdatingYtDlp, !isRunning else { return }
        isUpdatingYtDlp = true
        appendLog("Updating yt-dlp into Application Support…")
        Task {
            do {
                let url = try await YtDlpUpdater.update { [weak self] status in
                    Task { @MainActor in self?.appendLog(status) }
                }
                await MainActor.run {
                    self.ytDlpVersion = YtDlpUpdater.currentVersion()
                    self.appendLog("yt-dlp ready at \(url.path)" + (self.ytDlpVersion.map { " (\($0))" } ?? ""))
                    self.isUpdatingYtDlp = false
                }
            } catch {
                await MainActor.run {
                    self.appendLog("yt-dlp update failed: \(error.localizedDescription)")
                    self.isUpdatingYtDlp = false
                }
            }
        }
    }

    /// Update DUMBPHONE mount badge only — never changes the active destination.
    func refreshVolumeStatus() {
        usingDumbphone = DestinationResolver.isDumbphoneMounted()
        if usingDumbphone {
            appendLog("DUMBPHONE is mounted at /Volumes/DUMBPHONE (destination unchanged: \(destinationPath))")
        } else {
            appendLog("DUMBPHONE not mounted (destination unchanged: \(destinationPath))")
        }
    }

    func chooseDestination() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = true
        panel.directoryURL = URL(fileURLWithPath: destinationPath)
        panel.prompt = "Use Folder"
        panel.message = "Choose the Music folder Ripper should write albums into."
        if panel.runModal() == .OK, let url = panel.url {
            DestinationResolver.ensureDirectory(url)
            destinationPath = url.path
            usingDumbphone = DestinationResolver.isDumbphoneMounted()
            appendLog("Destination set to \(url.path)")
        }
    }

    func scheduleSearch() {
        searchTask?.cancel()
        let term = searchText
        searchTask = Task {
            try? await Task.sleep(nanoseconds: 280_000_000)
            guard !Task.isCancelled else { return }
            await performSearch(term)
        }
    }

    func performSearch(_ term: String? = nil) async {
        let q = (term ?? searchText).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else {
            results = []
            searchError = nil
            return
        }
        isSearching = true
        searchError = nil
        defer { isSearching = false }
        do {
            results = try await searcher.searchAlbums(term: q)
            if results.isEmpty {
                searchError = "No albums found for “\(q)”."
            }
        } catch is CancellationError {
            // ignore
        } catch {
            searchError = error.localizedDescription
            results = []
        }
    }

    func addToQueue(_ album: AlbumResult) {
        if queue.contains(where: { $0.album.collectionId == album.collectionId }) {
            appendLog("Already queued: \(album.artistName) — \(album.collectionName)")
            return
        }
        queue.append(QueueItem(album: album))
        appendLog("Queued: \(album.artistName) — \(album.collectionName) (\(album.year))")
    }

    func removeFromQueue(_ item: QueueItem) {
        queue.removeAll { $0.id == item.id }
    }

    func clearQueue() {
        queue.removeAll()
        appendLog("Queue cleared.")
    }

    func clearLog() {
        logLines.removeAll()
    }

    func appendLog(_ line: String) {
        let stamp = Self.timeFormatter.string(from: Date())
        logLines.append("\(stamp)  \(line)")
        if logLines.count > 4000 {
            logLines.removeFirst(logLines.count - 4000)
        }
    }

    private static let timeFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "HH:mm:ss"
        return f
    }()

    func startDownload() {
        guard !isRunning else { return }
        guard !queue.isEmpty else {
            appendLog("Queue is empty — search and add albums first.")
            return
        }
        if let err = RipperToolchain.missingToolsError() {
            appendLog("ERROR: \(err)")
            return
        }
        // Never auto-switch dest mid-run; only ensure the user-chosen folder exists.
        let dest = URL(fileURLWithPath: destinationPath)
        DestinationResolver.ensureDirectory(dest)
        usingDumbphone = DestinationResolver.isDumbphoneMounted()

        switch engine {
        case .albumdl:
            runAlbumdl(dest: dest)
        case .albumq:
            runAlbumq(dest: dest)
        }
    }

    private func runAlbumdl(dest: URL) {
        isRunning = true
        let lines = queue.map(\.album.albumdlLine).joined(separator: "\n") + "\n"
        let listURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("ripper-albums-\(UUID().uuidString).txt")
        do {
            try lines.write(to: listURL, atomically: true, encoding: .utf8)
        } catch {
            appendLog("Could not write album list: \(error.localizedDescription)")
            isRunning = false
            return
        }

        var args = ["-f", listURL.path, "--dest", dest.path]
        if dryRun { args.append("--dry-run") }

        appendLog("Starting albumdl → \(dest.path)")
        appendLog("$ albumdl.py \(args.joined(separator: " "))")

        ScriptRunner.runAsync(kind: .albumdl, arguments: args, onLine: { [weak self] line in
            Task { @MainActor in
                self?.appendLog(line)
            }
        }, completion: { [weak self] result in
            Task { @MainActor in
                defer {
                    self?.isRunning = false
                    try? FileManager.default.removeItem(at: listURL)
                }
                switch result {
                case .success(let code):
                    self?.appendLog(code == 0 ? "albumdl finished OK." : "albumdl exited with code \(code).")
                case .failure(let error):
                    self?.appendLog("albumdl error: \(error.localizedDescription)")
                }
            }
        })
    }

    private func runAlbumq(dest: URL) {
        isRunning = true
        let items = queue
        let wantDryRun = dryRun
        appendLog("Enqueuing \(items.count) job(s) into albumq, then starting the runner…")

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            for item in items {
                let line = item.album.albumqLine
                do {
                    let code = try ScriptRunner.run(
                        kind: .albumq,
                        arguments: ["add", line, "--dest", dest.path]
                    ) { line in
                        Task { @MainActor in self?.appendLog(line) }
                    }
                    if code != 0 {
                        Task { @MainActor in
                            self?.appendLog("albumq add failed (\(code)) for \(line)")
                            self?.isRunning = false
                        }
                        return
                    }
                } catch {
                    Task { @MainActor in
                        self?.appendLog("albumq add error: \(error.localizedDescription)")
                        self?.isRunning = false
                    }
                    return
                }
            }

            var startArgs = ["start", "--dest", dest.path, "--once"]
            if wantDryRun { startArgs.append("--dry-run") }
            Task { @MainActor in
                self?.appendLog("$ albumq.py \(startArgs.joined(separator: " "))")
            }
            do {
                let code = try ScriptRunner.run(kind: .albumq, arguments: startArgs) { line in
                    Task { @MainActor in self?.appendLog(line) }
                }
                Task { @MainActor in
                    self?.appendLog(code == 0 ? "albumq finished OK." : "albumq exited with code \(code).")
                    self?.isRunning = false
                }
            } catch {
                Task { @MainActor in
                    self?.appendLog("albumq start error: \(error.localizedDescription)")
                    self?.isRunning = false
                }
            }
        }
    }
}
