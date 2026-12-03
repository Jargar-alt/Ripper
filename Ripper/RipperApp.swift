import SwiftUI

@main
struct RipperApp: App {
    @StateObject private var appState = AppState()

    var body: some Scene {
        WindowGroup("Ripper") {
            ContentView()
                .environmentObject(appState)
                .frame(minWidth: 980, minHeight: 640)
        }
        .defaultSize(width: 1180, height: 760)
        .commands {
            CommandGroup(replacing: .newItem) {}
        }
    }
}
