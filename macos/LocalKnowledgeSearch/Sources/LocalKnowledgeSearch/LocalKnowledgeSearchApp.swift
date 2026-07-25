import SwiftUI

@main
@MainActor
struct LocalKnowledgeSearchApp: App {
    @StateObject private var model: AppModel

    init() {
        _model = StateObject(wrappedValue: AppModel())
    }

    var body: some Scene {
        MenuBarExtra {
            MenuBarView(model: model)
        } label: {
            Image(systemName: menuBarIcon)
                .task {
                    await model.start()
                }
        }
        .menuBarExtraStyle(.window)
    }

    private var menuBarIcon: String {
        switch model.statusPresentation?.overallHealth {
        case .healthy:
            "doc.text.magnifyingglass"
        case .degraded:
            "exclamationmark.magnifyingglass"
        case .unavailable, nil:
            "magnifyingglass.circle"
        }
    }
}
