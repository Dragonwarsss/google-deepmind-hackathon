import Combine
import Foundation

public enum VoiceInputState: Equatable, Sendable {
    case idle
    case requestingPermission
    case listening
    case processing
    case failed(String)
}

public struct SpeechTranscriptionFailure: Error, Equatable, Sendable {
    public let message: String

    public init(_ message: String) {
        self.message = message
    }
}

@MainActor
public protocol SpeechTranscribing: AnyObject {
    func start(
        onAudioLevel: @escaping @MainActor @Sendable (Double) -> Void,
        onPartialResult: @escaping @MainActor @Sendable (String) -> Void,
        onCompletion: @escaping @MainActor @Sendable (
            Result<String, SpeechTranscriptionFailure>
        ) -> Void
    ) async throws

    func finish()
    func cancel()
}

@MainActor
public final class VoiceInputCoordinator: ObservableObject {
    @Published public private(set) var state: VoiceInputState = .idle
    @Published public private(set) var transcript = ""
    @Published public private(set) var audioLevel = 0.0

    private let transcriber: any SpeechTranscribing
    private let silenceNanoseconds: UInt64
    private let completionTimeoutNanoseconds: UInt64
    private var onFinalTranscript: @MainActor @Sendable (String) -> Void = { _ in }
    private var silenceTask: Task<Void, Never>?
    private var completionTimeoutTask: Task<Void, Never>?
    private var generation = 0

    public init(
        transcriber: any SpeechTranscribing,
        silenceNanoseconds: UInt64 = 1_250_000_000,
        completionTimeoutNanoseconds: UInt64 = 2_000_000_000
    ) {
        self.transcriber = transcriber
        self.silenceNanoseconds = silenceNanoseconds
        self.completionTimeoutNanoseconds = completionTimeoutNanoseconds
    }

    public var isListening: Bool {
        state == .listening
    }

    public var isActive: Bool {
        switch state {
        case .requestingPermission, .listening, .processing:
            true
        case .idle, .failed:
            false
        }
    }

    public func setFinalTranscriptAction(
        _ action: @escaping @MainActor @Sendable (String) -> Void
    ) {
        onFinalTranscript = action
    }

    public func toggle() async {
        switch state {
        case .idle, .failed:
            await start()
        case .listening:
            finish()
        case .requestingPermission, .processing:
            cancel()
        }
    }

    public func start() async {
        resetSession(clearTranscript: true)
        state = .requestingPermission
        let sessionGeneration = generation

        do {
            try await transcriber.start(
                onAudioLevel: { [weak self] level in
                    self?.receiveAudioLevel(
                        level,
                        generation: sessionGeneration
                    )
                },
                onPartialResult: { [weak self] text in
                    self?.receivePartialResult(
                        text,
                        generation: sessionGeneration
                    )
                },
                onCompletion: { [weak self] result in
                    self?.receiveCompletion(
                        result,
                        generation: sessionGeneration
                    )
                }
            )
            guard generation == sessionGeneration else {
                transcriber.cancel()
                return
            }
            if state == .requestingPermission {
                state = .listening
            }
        } catch let failure as SpeechTranscriptionFailure {
            guard generation == sessionGeneration else {
                return
            }
            state = .failed(failure.message)
        } catch {
            guard generation == sessionGeneration else {
                return
            }
            state = .failed("Local speech recognition could not start.")
        }
    }

    public func finish() {
        guard state == .listening else {
            return
        }
        silenceTask?.cancel()
        silenceTask = nil
        state = .processing
        transcriber.finish()
        scheduleCompletionTimeout(generation: generation)
    }

    public func cancel() {
        resetSession(clearTranscript: true)
    }

    private func resetSession(clearTranscript: Bool) {
        generation += 1
        silenceTask?.cancel()
        silenceTask = nil
        completionTimeoutTask?.cancel()
        completionTimeoutTask = nil
        transcriber.cancel()
        state = .idle
        audioLevel = 0
        if clearTranscript {
            transcript = ""
        }
    }

    private func receiveAudioLevel(_ level: Double, generation: Int) {
        guard
            generation == self.generation,
            state == .requestingPermission || state == .listening
        else {
            return
        }
        audioLevel = min(max(level, 0), 1)
    }

    private func receivePartialResult(_ text: String, generation: Int) {
        guard generation == self.generation else {
            return
        }
        let normalized = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !normalized.isEmpty else {
            return
        }
        transcript = normalized
        state = .listening
        scheduleSilenceStop(generation: generation)
    }

    private func receiveCompletion(
        _ result: Result<String, SpeechTranscriptionFailure>,
        generation: Int
    ) {
        guard generation == self.generation else {
            return
        }
        silenceTask?.cancel()
        silenceTask = nil
        completionTimeoutTask?.cancel()
        completionTimeoutTask = nil

        switch result {
        case let .success(text):
            finishWithTranscript(text)
        case let .failure(failure):
            transcriber.cancel()
            audioLevel = 0
            state = .failed(failure.message)
        }
    }

    private func scheduleSilenceStop(generation: Int) {
        silenceTask?.cancel()
        let delay = silenceNanoseconds
        silenceTask = Task { [weak self] in
            do {
                try await Task.sleep(nanoseconds: delay)
            } catch {
                return
            }
            guard
                let self,
                self.generation == generation,
                self.state == .listening,
                !self.transcript.isEmpty
            else {
                return
            }
            self.finish()
        }
    }

    private func scheduleCompletionTimeout(generation: Int) {
        completionTimeoutTask?.cancel()
        let delay = completionTimeoutNanoseconds
        completionTimeoutTask = Task { [weak self] in
            do {
                try await Task.sleep(nanoseconds: delay)
            } catch {
                return
            }
            guard
                let self,
                self.generation == generation,
                self.state == .processing
            else {
                return
            }
            self.transcriber.cancel()
            if self.transcript.isEmpty {
                self.state = .failed("No speech was detected.")
            } else {
                self.finishWithTranscript(self.transcript)
            }
        }
    }

    private func finishWithTranscript(_ text: String) {
        let normalized = text.trimmingCharacters(in: .whitespacesAndNewlines)
        transcriber.cancel()
        audioLevel = 0
        guard !normalized.isEmpty else {
            transcript = ""
            state = .idle
            return
        }
        transcript = normalized
        state = .idle
        onFinalTranscript(normalized)
    }
}
