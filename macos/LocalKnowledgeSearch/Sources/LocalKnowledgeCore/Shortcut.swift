import Combine
import Foundation

public enum ShortcutModifier: String, CaseIterable, Hashable, Sendable {
    case command
    case control
    case option
    case shift

    fileprivate var displaySymbol: String {
        switch self {
        case .command: "⌘"
        case .control: "⌃"
        case .option: "⌥"
        case .shift: "⇧"
        }
    }
}

public struct Shortcut: Equatable, Sendable {
    public static let defaultValue = "control+option+k"

    public let modifiers: Set<ShortcutModifier>
    public let key: String

    public init(value: String) throws {
        let parts = value
            .lowercased()
            .split(separator: "+")
            .map(String.init)
        guard parts.count >= 2, let key = parts.last else {
            throw ShortcutConfigurationError.invalidShortcut
        }
        let modifierValues = parts.dropLast()
        let modifiers = Set(modifierValues.compactMap(ShortcutModifier.init(rawValue:)))
        guard
            modifiers.count == modifierValues.count,
            !modifiers.isEmpty,
            Self.validKeys.contains(key)
        else {
            throw ShortcutConfigurationError.invalidShortcut
        }
        self.modifiers = modifiers
        self.key = key
    }

    public var normalizedValue: String {
        let ordered = ShortcutModifier.allCases
            .filter(modifiers.contains)
            .map(\.rawValue)
        return (ordered + [key]).joined(separator: "+")
    }

    public var displayValue: String {
        let symbols = ShortcutModifier.allCases
            .filter(modifiers.contains)
            .map(\.displaySymbol)
            .joined()
        return symbols + (key == "space" ? "Space" : key.uppercased())
    }

    private static let validKeys: Set<String> =
        Set("abcdefghijklmnopqrstuvwxyz".map(String.init))
        .union("0123456789".map(String.init))
        .union(["space"])
}

public enum ShortcutConfigurationError: Error, Equatable, Sendable {
    case invalidShortcut
    case registrationFailed(String)
}

@MainActor
public protocol ShortcutRegistration: AnyObject {
    func cancel()
}

@MainActor
public protocol ShortcutRegistering: AnyObject {
    func register(
        _ shortcut: Shortcut,
        action: @escaping @MainActor () -> Void
    ) throws -> any ShortcutRegistration
}

public enum ShortcutStatus: Equatable, Sendable {
    case unconfigured
    case registered(String)
    case failed(String)
}

@MainActor
public final class ShortcutCoordinator: ObservableObject {
    @Published public private(set) var status: ShortcutStatus = .unconfigured
    @Published public private(set) var currentValue: String?

    private let registrar: any ShortcutRegistering
    private var registration: (any ShortcutRegistration)?
    private var action: @MainActor () -> Void = {}

    public init(registrar: any ShortcutRegistering) {
        self.registrar = registrar
    }

    public func setAction(_ action: @escaping @MainActor () -> Void) {
        self.action = action
    }

    public func apply(_ value: String) {
        do {
            let shortcut = try Shortcut(value: value)
            if shortcut.normalizedValue == currentValue, registration != nil {
                return
            }
            let replacement = try registrar.register(shortcut, action: action)
            registration?.cancel()
            registration = replacement
            currentValue = shortcut.normalizedValue
            status = .registered(shortcut.displayValue)
        } catch ShortcutConfigurationError.invalidShortcut {
            status = .failed(
                "The shortcut is invalid. Choose a modifier and one letter, number, or Space."
            )
        } catch {
            status = .failed(
                "The shortcut is already in use or could not be registered. Choose another."
            )
        }
    }

    @discardableResult
    public func save(
        _ value: String,
        settings: SettingsResponse,
        updater: any SettingsUpdating
    ) async -> SettingsResponse? {
        let shortcut: Shortcut
        do {
            shortcut = try Shortcut(value: value)
        } catch {
            status = .failed(
                "The shortcut is invalid. Choose a modifier and one letter, number, or Space."
            )
            return nil
        }

        let normalized = shortcut.normalizedValue
        let replacement: (any ShortcutRegistration)?
        if normalized == currentValue, registration != nil {
            replacement = nil
        } else {
            do {
                replacement = try registrar.register(shortcut, action: action)
            } catch {
                status = .failed(
                    "The shortcut is already in use or could not be registered. Choose another."
                )
                return nil
            }
        }

        let proposed = SettingsResponse(
            extensions: settings.extensions,
            maxFileBytes: settings.maxFileBytes,
            indexingPaused: settings.indexingPaused,
            shortcut: normalized
        )
        do {
            let saved = try await updater.updateSettings(proposed)
            if let replacement {
                registration?.cancel()
                registration = replacement
            }
            currentValue = normalized
            status = .registered(shortcut.displayValue)
            return saved
        } catch let error as APIError {
            replacement?.cancel()
            status = .failed(error.userMessage)
            return nil
        } catch {
            replacement?.cancel()
            status = .failed("The shortcut preference could not be saved.")
            return nil
        }
    }
}
