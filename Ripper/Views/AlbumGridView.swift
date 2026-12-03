import SwiftUI

struct AlbumGridView: View {
    let albums: [AlbumResult]
    let onSelect: (AlbumResult) -> Void

    private let columns = [
        GridItem(.adaptive(minimum: 140, maximum: 180), spacing: 16)
    ]

    var body: some View {
        ScrollView {
            LazyVGrid(columns: columns, spacing: 16) {
                ForEach(albums) { album in
                    AlbumCard(album: album) {
                        onSelect(album)
                    }
                }
            }
            .padding(16)
        }
    }
}

private struct AlbumCard: View {
    let album: AlbumResult
    let onAdd: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: onAdd) {
            VStack(alignment: .leading, spacing: 8) {
                ZStack(alignment: .bottomTrailing) {
                    AsyncImage(url: album.artworkURL) { phase in
                        switch phase {
                        case .success(let image):
                            image
                                .resizable()
                                .scaledToFill()
                        case .failure:
                            placeholder
                        case .empty:
                            ProgressView()
                                .frame(maxWidth: .infinity, maxHeight: .infinity)
                        @unknown default:
                            placeholder
                        }
                    }
                    .frame(width: 140, height: 140)
                    .background(Color.gray.opacity(0.15))
                    .clipShape(RoundedRectangle(cornerRadius: 8))

                    if hovering {
                        Image(systemName: "plus.circle.fill")
                            .font(.title2)
                            .symbolRenderingMode(.palette)
                            .foregroundStyle(.white, .blue)
                            .padding(8)
                    }
                }

                Text(album.collectionName)
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
                    .foregroundStyle(.primary)
                Text(album.artistName)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                Text(meta)
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            }
            .frame(width: 140, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .help("Add to queue · Apple ID \(album.collectionId)")
    }

    private var meta: String {
        var parts: [String] = []
        if !album.year.isEmpty { parts.append(album.year) }
        if let n = album.trackCount { parts.append("\(n) tracks") }
        return parts.joined(separator: " · ")
    }

    private var placeholder: some View {
        ZStack {
            Color.gray.opacity(0.15)
            Image(systemName: "music.note")
                .font(.largeTitle)
                .foregroundStyle(.tertiary)
        }
    }
}
