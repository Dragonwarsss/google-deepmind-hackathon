@testable import LocalKnowledgeCore
import XCTest

@MainActor
private final class FakeSpeechTranscriber: SpeechTranscribing {
    var startFailure: SpeechTranscriptionFailure?
    private(set) var finishCount = 0
    private(set) var cancelCount = 0
    private var audioLevelHandler: (@MainActor @Sendable (Double) -> Void)?
    private var partialHandler: (@MainActor @Sendable (String) -> Void)?
    private var completionHandler: (
        @MainActor @Sendable (
            Result<String, SpeechTranscriptionFailure>
        ) -> Void
    )?

    func start(
        onAudioLevel: @escaping @MainActor @Sendable (Double) -> Void,
        onPartialResult: @escaping @MainActor @Sendable (String) -> Void,
        onCompletion: @escaping @MainActor @Sendable (
            Result<String, SpeechTranscriptionFailure>
        ) -> Void
    ) async throws {
        if let startFailure {
            throw startFailure
        }
        audioLevelHandler = onAudioLevel
        partialHandler = onPartialResult
        completionHandler = onCompletion
    }

    func finish() {
        finishCount += 1
    }

    func cancel() {
        cancelCount += 1
    }

    func emitPartial(_ text: String) {
        partialHandler?(text)
    }

    func emitAudioLevel(_ level: Double) {
        audioLevelHandler?(level)
    }

    func complete(_ result: Result<String, SpeechTranscriptionFailure>) {
        completionHandler?(result)
    }
}

@MainActor
final class VoiceInputCoordinatorTests: XCTestCase {
    func testManualStopSubmitsTheFinalLocalTranscript() async {
        let transcriber = FakeSpeechTranscriber()
        let coordinator = VoiceInputCoordinator(transcriber: transcriber)
        var submitted: [String] = []
        coordinator.setFinalTranscriptAction { submitted.append($0) }

        await coordinator.toggle()
        transcriber.emitPartial("lettres de motivation")
        await coordinator.toggle()
        transcriber.complete(.success("lettres de motivation"))

        XCTAssertEqual(transcriber.finishCount, 1)
        XCTAssertEqual(submitted, ["lettres de motivation"])
        XCTAssertEqual(coordinator.state, .idle)
    }

    func testSilenceAutomaticallyStopsRecording() async throws {
        let transcriber = FakeSpeechTranscriber()
        let coordinator = VoiceInputCoordinator(
            transcriber: transcriber,
            silenceNanoseconds: 5_000_000
        )

        await coordinator.start()
        transcriber.emitPartial("documents récents")
        try await Task.sleep(nanoseconds: 30_000_000)

        XCTAssertEqual(transcriber.finishCount, 1)
        XCTAssertEqual(coordinator.state, .processing)
    }

    func testAudioLevelTracksTheMicrophoneAndResetsOnCancel() async {
        let transcriber = FakeSpeechTranscriber()
        let coordinator = VoiceInputCoordinator(transcriber: transcriber)

        await coordinator.start()
        transcriber.emitAudioLevel(0.72)

        XCTAssertEqual(coordinator.audioLevel, 0.72, accuracy: 0.001)
        coordinator.cancel()
        XCTAssertEqual(coordinator.audioLevel, 0)
    }

    func testAStartFailureIsVisibleAndRecoverable() async {
        let transcriber = FakeSpeechTranscriber()
        transcriber.startFailure = SpeechTranscriptionFailure(
            "Microphone access is required."
        )
        let coordinator = VoiceInputCoordinator(transcriber: transcriber)

        await coordinator.start()

        XCTAssertEqual(
            coordinator.state,
            .failed("Microphone access is required.")
        )
        coordinator.cancel()
        XCTAssertEqual(coordinator.state, .idle)
    }
}
