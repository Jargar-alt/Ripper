import Foundation

struct QueueItem: Identifiable, Hashable, Codable {
    let id: UUID
    var album: AlbumResult
    var addedAt: Date

    init(album: AlbumResult) {
        self.id = UUID()
        self.album = album
        self.addedAt = Date()
    }
}
