import AppKit
import LocalKnowledgeCore
import SwiftUI

@MainActor
final class AppModel: ObservableObject {
    @Published private(set) var statusPresentation: StatusPresentation?
    @Published private(set) var roots: [RootResponse] = []
    @Published private(set) var suggestions: [SuggestedRoot] = []
    @Published private(set) var settings: SettingsResponse?
    @Published var extensionDraft = ""
    @Published var maximumSizeDraft = ""
    @Published var shortcutDraft = ""
    @Published private(set) var errorMessage: String?
    @Published private(set) var isRefreshing = false

    let searchCoordinator: SearchCoordinator
    let shortcutCoordinator: ShortcutCoordinator
    let voiceInputCoordinator: VoiceInputCoordinator

    private let api: any KnowledgeAPI
    private let consentCoordinator: RootConsentCoordinator
    private var hasStarted = false
    private var monitoringTask: Task<Void, Never>?
    private lazy var panelController = SpotlightPanelController(
        coordinator: searchCoordinator,
        voiceInputCoordinator: voiceInputCoordinator
    )

    init() {
        guard
            let client = try? LocalKnowledgeAPIClient(
                tokenProvider: KeychainTokenProvider()
            )
        else {
            preconditionFailure("The fixed loopback API URL must be valid")
        }
        api = client
        searchCoordinator = SearchCoordinator(
            searchProvider: client,
            sourceOpener: client
        )
        shortcutCoordinator = ShortcutCoordinator(
            registrar: CarbonShortcutRegistrar()
        )
        if #available(macOS 26.0, *) {
            voiceInputCoordinator = VoiceInputCoordinator(
                transcriber: SpeechAnalyzerTranscriber()
            )
        } else {
            voiceInputCoordinator = VoiceInputCoordinator(
                transcriber: OnDeviceSpeechTranscriber()
            )
        }
        consentCoordinator = RootConsentCoordinator(
            picker: OpenPanelFolderPicker(),
            rootAdder: client
        )

        shortcutCoordinator.setAction { [weak self] in
            self?.toggleSearchPanel()
        }
        voiceInputCoordinator.setFinalTranscriptAction { [weak self] text in
            self?.searchCoordinator.updateQuery(text)
        }
        // Register synchronously so the global shortcut works even before the
        // menu-bar scene's asynchronous startup task or the local API responds.
        shortcutCoordinator.apply(Shortcut.defaultValue)
    }

    func start() async {
        guard !hasStarted else {
            return
        }
        hasStarted = true
        errorMessage = nil
        await refreshSettings(registerShortcut: true)
        if shortcutCoordinator.currentValue == nil, let settings {
            try? await Task.sleep(nanoseconds: 500_000_000)
            shortcutCoordinator.apply(settings.shortcut)
            if case let .failed(message) = shortcutCoordinator.status {
                errorMessage = message
            }
        }
        await refreshStatus()
        await refreshSources()
        monitoringTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    try await Task.sleep(nanoseconds: 5_000_000_000)
                } catch {
                    return
                }
                await self?.refreshStatus()
            }
        }
    }

    func refreshAll() async {
        isRefreshing = true
        defer { isRefreshing = false }
        errorMessage = nil
        await refreshStatus()
        await refreshSources()
        await refreshSettings(registerShortcut: shortcutCoordinator.currentValue == nil)
    }

    func refreshStatus() async {
        do {
            statusPresentation = StatusPresentation(status: try await api.status())
        } catch {
            errorMessage = userMessage(for: error)
        }
    }

    func addFolder() async {
        if await consentCoordinator.chooseAndAdd() != nil {
            await refreshSources()
            await refreshStatus()
        } else if let message = consentCoordinator.errorMessage {
            errorMessage = message
        }
    }

    func removeRoot(_ root: RootResponse) async {
        do {
            try await api.removeRoot(rootID: root.rootID)
            await refreshSources()
            await refreshStatus()
        } catch {
            errorMessage = userMessage(for: error)
        }
    }

    func rescan() async {
        do {
            _ = try await api.rescan(rootID: nil)
            await refreshStatus()
        } catch {
            errorMessage = userMessage(for: error)
        }
    }

    func toggleIndexing() async {
        do {
            if settings?.indexingPaused == true {
                settings = try await api.resumeIndexing()
            } else {
                settings = try await api.pauseIndexing()
            }
            await refreshStatus()
        } catch {
            errorMessage = userMessage(for: error)
        }
    }

    func saveSettings() async {
        guard let current = settings else {
            return
        }
        let extensions = normalizedExtensions(from: extensionDraft)
        guard !extensions.isEmpty else {
            errorMessage = "Add at least one file extension."
            return
        }
        guard
            let maximumSizeMB = Int(maximumSizeDraft),
            maximumSizeMB > 0
        else {
            errorMessage = "Maximum file size must be a positive number of MB."
            return
        }
        let multiplication = maximumSizeMB.multipliedReportingOverflow(by: 1_048_576)
        guard !multiplication.overflow else {
            errorMessage = "Maximum file size is too large."
            return
        }

        let draft = SettingsResponse(
            extensions: extensions,
            maxFileBytes: multiplication.partialValue,
            indexingPaused: current.indexingPaused,
            shortcut: shortcutDraft
        )
        if let saved = await shortcutCoordinator.save(
            shortcutDraft,
            settings: draft,
            updater: api
        ) {
            settings = saved
            applyDrafts(from: saved)
            errorMessage = nil
            await refreshStatus()
        } else if case let .failed(message) = shortcutCoordinator.status {
            errorMessage = message
        }
    }

    func toggleSearchPanel() {
        panelController.toggle()
    }

    func quit() {
        NSApplication.shared.terminate(nil)
    }

    private func refreshSources() async {
        do {
            let response = try await api.sources()
            roots = response.roots
            suggestions = response.suggestions
        } catch {
            errorMessage = userMessage(for: error)
        }
    }

    private func refreshSettings(registerShortcut: Bool) async {
        do {
            let response = try await api.settings()
            settings = response
            applyDrafts(from: response)
            if registerShortcut {
                shortcutCoordinator.apply(response.shortcut)
                if case let .failed(message) = shortcutCoordinator.status {
                    errorMessage = message
                }
            }
        } catch {
            errorMessage = userMessage(for: error)
        }
    }

    private func applyDrafts(from settings: SettingsResponse) {
        extensionDraft = settings.extensions.joined(separator: ", ")
        maximumSizeDraft = String(settings.maxFileBytes / 1_048_576)
        shortcutDraft = settings.shortcut
    }

    private func normalizedExtensions(from value: String) -> [String] {
        let separators = CharacterSet.whitespacesAndNewlines
            .union(CharacterSet(charactersIn: ","))
        let components = value
            .components(separatedBy: separators)
            .filter { !$0.isEmpty }
            .map { item in
                let lowered = item.lowercased()
                return lowered.hasPrefix(".") ? lowered : ".\(lowered)"
            }
        return Array(Set(components)).sorted()
    }

    private func userMessage(for error: Error) -> String {
        if let apiError = error as? APIError {
            return apiError.userMessage
        }
        return "The local service could not complete the request."
    }
}
