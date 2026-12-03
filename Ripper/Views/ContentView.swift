import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var state: AppState

    var body: some View {
        VStack(spacing: 0) {
            toolbar
            Divider()
            HSplitView {
                searchPane
                    .frame(minWidth: 520)
                queuePane
                    .frame(minWidth: 280, idealWidth: 320, maxWidth: 420)
            }
            Divider()
            LogView()
                .frame(minHeight: 160, idealHeight: 200)
        }
        .background(Color(nsColor: .windowBackgroundColor))
    }

    private var toolbar: some View {
        HStack(spacing: 12) {
            Text("Ripper")
                .font(.system(size: 20, weight: .semibold, design: .rounded))
                .foregroundStyle(.primary)

            if state.usingDumbphone {
                Label("DUMBPHONE mounted", systemImage: "sdcard.fill")
                    .font(.caption)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(Color.green.opacity(0.18))
                    .clipShape(Capsule())
            }

            Spacer()

            Picker("Engine", selection: $state.engine) {
                ForEach(DownloadEngine.allCases) { engine in
                    Text(engine.rawValue).tag(engine)
                }
            }
            .pickerStyle(.segmented)
            .frame(maxWidth: 320)

            Toggle("Dry run", isOn: $state.dryRun)
                .toggleStyle(.checkbox)

            Button {
                state.updateYtDlp()
            } label: {
                if state.isUpdatingYtDlp {
                    ProgressView().controlSize(.small)
                    Text("Updating…")
                } else {
                    Label("Update yt-dlp", systemImage: "arrow.triangle.2.circlepath")
                }
            }
            .disabled(state.isUpdatingYtDlp || state.isRunning)
            .help(state.ytDlpVersion.map { "Current yt-dlp \($0). Downloads latest into Application Support." }
                  ?? "Download latest yt-dlp_macos into Application Support.")

            Button("Check volume") {
                state.refreshVolumeStatus()
            }
            .help("Updates the DUMBPHONE badge only — does not change the download destination")

            Button {
                state.chooseDestination()
            } label: {
                Label(shortDest, systemImage: "folder")
            }
            .help("Choose destination (only way to change it). Current: \(state.destinationPath)")
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
    }

    private var shortDest: String {
        let path = state.destinationPath
        if path.hasPrefix(NSHomeDirectory()) {
            return "~" + path.dropFirst(NSHomeDirectory().count)
        }
        return path
    }

    private var searchPane: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Image(systemName: "magnifyingglass")
                    .foregroundStyle(.secondary)
                TextField("Search Apple Music albums…", text: $state.searchText)
                    .textFieldStyle(.plain)
                    .onSubmit {
                        Task { await state.performSearch() }
                    }
                    .onChange(of: state.searchText) { _, _ in
                        state.scheduleSearch()
                    }
                if state.isSearching {
                    ProgressView()
                        .controlSize(.small)
                }
            }
            .padding(10)
            .background(Color(nsColor: .controlBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .padding(.horizontal, 16)
            .padding(.top, 12)

            if let err = state.searchError {
                Text(err)
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 16)
            }

            AlbumGridView(albums: state.results) { album in
                state.addToQueue(album)
            }
        }
    }

    private var queuePane: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text("Queue")
                    .font(.headline)
                Spacer()
                Text("\(state.queue.count)")
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
            }
            .padding(12)

            Divider()

            if state.queue.isEmpty {
                VStack(spacing: 8) {
                    Image(systemName: "music.note.list")
                        .font(.largeTitle)
                        .foregroundStyle(.tertiary)
                    Text("Click an album cover to add it.")
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .padding()
            } else {
                List {
                    ForEach(state.queue) { item in
                        QueueRow(item: item) {
                            state.removeFromQueue(item)
                        }
                    }
                }
                .listStyle(.inset)
            }

            Divider()

            HStack {
                Button("Clear") { state.clearQueue() }
                    .disabled(state.queue.isEmpty || state.isRunning)
                Spacer()
                Button {
                    state.startDownload()
                } label: {
                    if state.isRunning {
                        ProgressView()
                            .controlSize(.small)
                            .padding(.trailing, 4)
                        Text("Running…")
                    } else {
                        Label("Download", systemImage: "arrow.down.circle.fill")
                    }
                }
                .keyboardShortcut(.return, modifiers: [.command])
                .disabled(state.queue.isEmpty || state.isRunning)
                .buttonStyle(.borderedProminent)
            }
            .padding(12)
        }
        .background(Color(nsColor: .controlBackgroundColor))
    }
}

private struct QueueRow: View {
    let item: QueueItem
    let onRemove: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            AsyncImage(url: item.album.artworkURL) { phase in
                switch phase {
                case .success(let image):
                    image.resizable().scaledToFill()
                default:
                    Color.gray.opacity(0.2)
                }
            }
            .frame(width: 44, height: 44)
            .clipShape(RoundedRectangle(cornerRadius: 4))

            VStack(alignment: .leading, spacing: 2) {
                Text(item.album.collectionName)
                    .lineLimit(1)
                Text("\(item.album.artistName) · \(item.album.year)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer()
            Button(role: .destructive, action: onRemove) {
                Image(systemName: "xmark.circle.fill")
                    .foregroundStyle(.secondary)
            }
            .buttonStyle(.plain)
        }
        .padding(.vertical, 2)
    }
}
