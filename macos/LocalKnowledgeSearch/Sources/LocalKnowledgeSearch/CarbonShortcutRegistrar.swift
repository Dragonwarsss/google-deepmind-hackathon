@preconcurrency import Carbon
import Foundation
import LocalKnowledgeCore

private let localKnowledgeHotKeySignature: OSType = 0x4C4B5348

private func localKnowledgeHotKeyHandler(
    _: EventHandlerCallRef?,
    event: EventRef?,
    userData: UnsafeMutableRawPointer?
) -> OSStatus {
    guard let event, let userData else {
        return OSStatus(eventNotHandledErr)
    }
    var identifier = EventHotKeyID()
    let status = GetEventParameter(
        event,
        EventParamName(kEventParamDirectObject),
        EventParamType(typeEventHotKeyID),
        nil,
        MemoryLayout<EventHotKeyID>.size,
        nil,
        &identifier
    )
    guard status == noErr, identifier.signature == localKnowledgeHotKeySignature else {
        return OSStatus(eventNotHandledErr)
    }

    let registrar = Unmanaged<CarbonShortcutRegistrar>
        .fromOpaque(userData)
        .takeUnretainedValue()
    MainActor.assumeIsolated {
        registrar.invoke(identifier.id)
    }
    return noErr
}

@MainActor
final class CarbonShortcutRegistrar: ShortcutRegistering {
    private var nextID: UInt32 = 1
    private var eventHandler: EventHandlerRef?
    private var actions: [UInt32: @MainActor () -> Void] = [:]
    private var hotKeys: [UInt32: EventHotKeyRef] = [:]

    func register(
        _ shortcut: Shortcut,
        action: @escaping @MainActor () -> Void
    ) throws -> any ShortcutRegistration {
        try installHandlerIfNeeded()

        let identifier = nextID
        nextID &+= 1
        var hotKey: EventHotKeyRef?
        let status = RegisterEventHotKey(
            UInt32(try keyCode(for: shortcut.key)),
            carbonModifiers(for: shortcut.modifiers),
            EventHotKeyID(signature: localKnowledgeHotKeySignature, id: identifier),
            GetApplicationEventTarget(),
            0,
            &hotKey
        )
        guard status == noErr, let hotKey else {
            throw ShortcutConfigurationError.registrationFailed("OSStatus \(status)")
        }
        actions[identifier] = action
        hotKeys[identifier] = hotKey
        return CarbonShortcutRegistration(owner: self, identifier: identifier)
    }

    fileprivate func invoke(_ identifier: UInt32) {
        actions[identifier]?()
    }

    fileprivate func unregister(_ identifier: UInt32) {
        if let hotKey = hotKeys.removeValue(forKey: identifier) {
            UnregisterEventHotKey(hotKey)
        }
        actions.removeValue(forKey: identifier)
    }

    private func installHandlerIfNeeded() throws {
        guard eventHandler == nil else {
            return
        }
        var eventType = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        let status = InstallEventHandler(
            GetApplicationEventTarget(),
            localKnowledgeHotKeyHandler,
            1,
            &eventType,
            Unmanaged.passUnretained(self).toOpaque(),
            &eventHandler
        )
        guard status == noErr else {
            throw ShortcutConfigurationError.registrationFailed("OSStatus \(status)")
        }
    }

    private func carbonModifiers(
        for modifiers: Set<ShortcutModifier>
    ) -> UInt32 {
        modifiers.reduce(into: UInt32(0)) { value, modifier in
            switch modifier {
            case .command:
                value |= UInt32(cmdKey)
            case .control:
                value |= UInt32(controlKey)
            case .option:
                value |= UInt32(optionKey)
            case .shift:
                value |= UInt32(shiftKey)
            }
        }
    }

    private func keyCode(for key: String) throws -> Int {
        guard let code = Self.keyCodes[key] else {
            throw ShortcutConfigurationError.invalidShortcut
        }
        return code
    }

    private static let keyCodes: [String: Int] = [
        "a": kVK_ANSI_A,
        "b": kVK_ANSI_B,
        "c": kVK_ANSI_C,
        "d": kVK_ANSI_D,
        "e": kVK_ANSI_E,
        "f": kVK_ANSI_F,
        "g": kVK_ANSI_G,
        "h": kVK_ANSI_H,
        "i": kVK_ANSI_I,
        "j": kVK_ANSI_J,
        "k": kVK_ANSI_K,
        "l": kVK_ANSI_L,
        "m": kVK_ANSI_M,
        "n": kVK_ANSI_N,
        "o": kVK_ANSI_O,
        "p": kVK_ANSI_P,
        "q": kVK_ANSI_Q,
        "r": kVK_ANSI_R,
        "s": kVK_ANSI_S,
        "t": kVK_ANSI_T,
        "u": kVK_ANSI_U,
        "v": kVK_ANSI_V,
        "w": kVK_ANSI_W,
        "x": kVK_ANSI_X,
        "y": kVK_ANSI_Y,
        "z": kVK_ANSI_Z,
        "0": kVK_ANSI_0,
        "1": kVK_ANSI_1,
        "2": kVK_ANSI_2,
        "3": kVK_ANSI_3,
        "4": kVK_ANSI_4,
        "5": kVK_ANSI_5,
        "6": kVK_ANSI_6,
        "7": kVK_ANSI_7,
        "8": kVK_ANSI_8,
        "9": kVK_ANSI_9,
        "space": kVK_Space,
    ]
}

@MainActor
private final class CarbonShortcutRegistration: ShortcutRegistration {
    private weak var owner: CarbonShortcutRegistrar?
    private let identifier: UInt32
    private var isActive = true

    init(owner: CarbonShortcutRegistrar, identifier: UInt32) {
        self.owner = owner
        self.identifier = identifier
    }

    func cancel() {
        guard isActive else {
            return
        }
        isActive = false
        owner?.unregister(identifier)
    }
}
