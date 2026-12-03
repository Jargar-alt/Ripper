import Foundation

struct AlbumResult: Identifiable, Hashable, Codable {
    let collectionId: Int
    let artistName: String
    let collectionName: String
    let releaseDate: String?
    let trackCount: Int?
    let artworkUrl100: String?
    let primaryGenreName: String?

    var id: Int { collectionId }

    var year: String {
        guard let releaseDate, releaseDate.count >= 4 else { return "" }
        return String(releaseDate.prefix(4))
    }

    var artworkURL: URL? {
        guard let artworkUrl100, !artworkUrl100.isEmpty else { return nil }
        let large = artworkUrl100
            .replacingOccurrences(of: "100x100bb", with: "600x600bb")
            .replacingOccurrences(of: "100x100", with: "600x600")
        return URL(string: large)
    }

    /// Line format albumdl understands when the album field is an Apple ID.
    var albumdlLine: String {
        "\(artistName) | \(collectionId) | \(year.isEmpty ? "0000" : year)"
    }

    /// Line format albumq expects: Artist | AppleId | Year
    var albumqLine: String {
        "\(artistName) | \(collectionId) | \(year.isEmpty ? "0000" : year)"
    }
}

struct ITunesSearchResponse: Codable {
    let results: [AlbumResult]
}
