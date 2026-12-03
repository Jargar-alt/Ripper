import Foundation

actor AppleMusicSearch {
    private let session: URLSession

    init(session: URLSession = .shared) {
        self.session = session
    }

    func searchAlbums(term: String, limit: Int = 40) async throws -> [AlbumResult] {
        let trimmed = term.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return [] }

        var components = URLComponents(string: "https://itunes.apple.com/search")!
        components.queryItems = [
            URLQueryItem(name: "term", value: trimmed),
            URLQueryItem(name: "entity", value: "album"),
            URLQueryItem(name: "limit", value: String(limit)),
            URLQueryItem(name: "country", value: "US"),
        ]
        guard let url = components.url else {
            throw URLError(.badURL)
        }

        var request = URLRequest(url: url)
        request.setValue("Ripper/1.0", forHTTPHeaderField: "User-Agent")
        request.timeoutInterval = 25

        let (data, response) = try await session.data(for: request)
        if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
            throw URLError(.badServerResponse)
        }

        let decoded = try JSONDecoder().decode(ITunesSearchResponse.self, from: data)
        // Deduplicate by collectionId while preserving order.
        var seen = Set<Int>()
        return decoded.results.filter { seen.insert($0.collectionId).inserted }
    }
}
