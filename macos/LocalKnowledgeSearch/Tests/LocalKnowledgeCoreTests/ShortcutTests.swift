import Foundation
@testable import LocalKnowledgeCore
import XCTest

@MainActor
private final class FakeShortcutRegistration: ShortcutRegistration {
    private(set) var cancelled = false

    func cancel() {
        cancelled = true
    }
}

@MainActor
private final class FakeShortcutRegistrar: ShortcutRegistering {
    var valuesThatFail: Set<String> = []
    private(set) var registeredValues: [String] = []
    private(set) var registrations: [FakeShortcutRegistration] = []

    func register(
        _ shortcut: Shortcut,
        action _: @escaping @MainActor () -> Void
    ) throws -> any ShortcutRegistration {
        let value = shortcut.normalizedValue
        registeredValues.append(value)
        if valuesThatFail.contains(value) {
            throw ShortcutConfigurationError.registrationFailed("collision")
        }
        let registration = FakeShortcutRegistration()
        registrations.append(registration)
        return registration
    }
}

private actor RecordingSettingsUpdater: SettingsUpdating {
    private var saved: [SettingsResponse] = []

    func updateSettings(
        _ settings: SettingsResponse
    ) async throws -> SettingsResponse {
        saved.append(settings)
        return settings
    }

    func savedSettings() -> [SettingsResponse] {
        saved
    }
}

@MainActor
final class ShortcutTests: XCTestCase {
    func testShortcutParsingNormalizesAndDisplaysThePreference() throws {
        let shortcut = try Shortcut(value: Shortcut.defaultValue)

        XCTAssertEqual(shortcut.normalizedValue, "control+option+k")
        XCTAssertEqual(shortcut.displayValue, "⌃⌥K")
    }

    func testRegistrationCollisionIsVisible() {
        let registrar = FakeShortcutRegistrar()
        registrar.valuesThatFail = ["command+d"]
        let coordinator = ShortcutCoordinator(registrar: registrar)

        coordinator.apply("command+d")

        guard case let .failed(message) = coordinator.status else {
            return XCTFail("Expected a visible registration failure")
        }
        XCTAssertTrue(message.contains("already in use"))
        XCTAssertNil(coordinator.currentValue)
    }

    func testChoosingAnotherShortcutRecoversAndPersistsServerSide() async {
        let registrar = FakeShortcutRegistrar()
        registrar.valuesThatFail = ["command+d"]
        let coordinator = ShortcutCoordinator(registrar: registrar)
        let updater = RecordingSettingsUpdater()
        coordinator.apply("command+d")
        let settings = SettingsResponse(
            extensions: [".md"],
            maxFileBytes: 1_048_576,
            indexingPaused: false,
            shortcut: "command+d"
        )

        let saved = await coordinator.save(
            "option+space",
            settings: settings,
            updater: updater
        )
        let savedShortcuts = await updater.savedSettings().map(\.shortcut)

        XCTAssertEqual(saved?.shortcut, "option+space")
        XCTAssertEqual(coordinator.currentValue, "option+space")
        XCTAssertEqual(coordinator.status, .registered("⌥Space"))
        XCTAssertEqual(
            savedShortcuts,
            ["option+space"]
        )
    }

    func testReplacingARegisteredShortcutCancelsTheOldRegistration() async {
        let registrar = FakeShortcutRegistrar()
        let coordinator = ShortcutCoordinator(registrar: registrar)
        let updater = RecordingSettingsUpdater()
        coordinator.apply("command+d")
        let first = registrar.registrations[0]
        let settings = SettingsResponse(
            extensions: [".md"],
            maxFileBytes: 1_048_576,
            indexingPaused: false,
            shortcut: "command+d"
        )

        _ = await coordinator.save(
            "control+space",
            settings: settings,
            updater: updater
        )

        XCTAssertTrue(first.cancelled)
        XCTAssertEqual(coordinator.currentValue, "control+space")
    }
}
