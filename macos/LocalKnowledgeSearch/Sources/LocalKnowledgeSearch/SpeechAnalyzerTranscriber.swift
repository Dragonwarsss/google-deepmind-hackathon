@preconcurrency import AVFoundation
import Foundation
import LocalKnowledgeCore
@preconcurrency import Speech

@available(macOS 26.0, *)
@MainActor
final class SpeechAnalyzerTranscriber: SpeechTranscribing {
    private var analyzer: SpeechAnalyzer?
    private var transcriber: SpeechTranscriber?
    private var audioEngine: AVAudioEngine?
    private var inputNode: AVAudioInputNode?
    private var inputContinuation: AsyncStream<AnalyzerInput>.Continuation?
    private var resultsTask: Task<Void, Never>?
    private var finalizationTask: Task<Void, Never>?
    private var partialHandler: (@MainActor @Sendable (String) -> Void)?
    private var completionHandler: (
        @MainActor @Sendable (
            Result<String, SpeechTranscriptionFailure>
        ) -> Void
    )?
    private var finalizedTranscript = ""
    private var volatileTranscript = ""
    private var tapIsInstalled = false
    private var isFinishing = false
    private var generation = 0

    func start(
        onAudioLevel: @escaping @MainActor @Sendable (Double) -> Void,
        onPartialResult: @escaping @MainActor @Sendable (String) -> Void,
        onCompletion: @escaping @MainActor @Sendable (
            Result<String, SpeechTranscriptionFailure>
        ) -> Void
    ) async throws {
        cancel()
        try await requestPermissions()

        let requestedLocale = Locale(
            identifier:
                Locale.preferredLanguages.first
                ?? Locale.current.identifier
        )
        guard SpeechTranscriber.isAvailable else {
            throw SpeechTranscriptionFailure(
                "On-device Speech Transcriber is unavailable on this Mac."
            )
        }
        guard
            let locale = await SpeechTranscriber.supportedLocale(
                equivalentTo: requestedLocale
            )
        else {
            throw SpeechTranscriptionFailure(
                "On-device transcription does not support the current language."
            )
        }
        let installedLocales = await SpeechTranscriber.installedLocales
        guard installedLocales.contains(where: { $0.identifier == locale.identifier }) else {
            throw SpeechTranscriptionFailure(
                "The local speech model for \(locale.identifier) is not installed."
            )
        }

        let transcriber = SpeechTranscriber(
            locale: locale,
            preset: .progressiveTranscription
        )
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        guard
            let analyzerFormat = await SpeechAnalyzer.bestAvailableAudioFormat(
                compatibleWith: [transcriber]
            )
        else {
            throw SpeechTranscriptionFailure(
                "No compatible local speech audio format is available."
            )
        }

        do {
            try await analyzer.prepareToAnalyze(in: analyzerFormat)
        } catch {
            throw speechFailure(
                "The local speech model could not be prepared",
                error: error
            )
        }

        let engine = AVAudioEngine()
        let node = engine.inputNode
        let inputFormat = node.outputFormat(forBus: 0)
        guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
            throw SpeechTranscriptionFailure(
                "No usable microphone input is available."
            )
        }

        let converter: SpeechAudioBufferConverter
        do {
            converter = try SpeechAudioBufferConverter(
                inputFormat: inputFormat,
                outputFormat: analyzerFormat
            )
        } catch {
            throw SpeechTranscriptionFailure(
                "The microphone format is incompatible with local transcription."
            )
        }

        let streamPair = AsyncStream<AnalyzerInput>.makeStream(
            bufferingPolicy: .bufferingNewest(128)
        )
        generation += 1
        let sessionGeneration = generation
        self.analyzer = analyzer
        self.transcriber = transcriber
        audioEngine = engine
        inputNode = node
        inputContinuation = streamPair.continuation
        partialHandler = onPartialResult
        completionHandler = onCompletion
        finalizedTranscript = ""
        volatileTranscript = ""
        isFinishing = false

        resultsTask = Task { [weak self, transcriber] in
            do {
                for try await result in transcriber.results {
                    guard !Task.isCancelled else {
                        return
                    }
                    self?.receive(
                        transcript: String(result.text.characters),
                        isFinal: result.isFinal,
                        generation: sessionGeneration
                    )
                }
                self?.finishFromResults(generation: sessionGeneration)
            } catch {
                guard let self else {
                    return
                }
                self.fail(
                    self.speechFailure(
                        "On-device transcription stopped",
                        error: error
                    ),
                    generation: sessionGeneration
                )
            }
        }

        do {
            try await analyzer.start(inputSequence: streamPair.stream)
            try Self.installAudioTap(
                on: node,
                inputFormat: inputFormat,
                converter: converter,
                continuation: streamPair.continuation,
                onAudioLevel: onAudioLevel,
                onFailure: { [weak self] message in
                    self?.fail(
                        SpeechTranscriptionFailure(message),
                        generation: sessionGeneration
                    )
                }
            )
            tapIsInstalled = true
            engine.prepare()
            try engine.start()
        } catch {
            cancel()
            throw speechFailure(
                "The microphone could not start local transcription",
                error: error
            )
        }
    }

    func finish() {
        guard let analyzer, !isFinishing else {
            return
        }
        isFinishing = true
        stopAudioCapture()
        inputContinuation?.finish()
        inputContinuation = nil
        let sessionGeneration = generation
        finalizationTask = Task { [weak self] in
            do {
                try await analyzer.finalizeAndFinishThroughEndOfInput()
            } catch {
                guard let self else {
                    return
                }
                self.fail(
                    self.speechFailure(
                        "Local transcription could not be finalized",
                        error: error
                    ),
                    generation: sessionGeneration
                )
            }
        }
    }

    func cancel() {
        generation += 1
        partialHandler = nil
        completionHandler = nil
        resultsTask?.cancel()
        resultsTask = nil
        finalizationTask?.cancel()
        finalizationTask = nil
        inputContinuation?.finish()
        inputContinuation = nil
        finalizedTranscript = ""
        volatileTranscript = ""
        isFinishing = false
        stopAudioCapture()

        if let analyzer {
            Task {
                await analyzer.cancelAndFinishNow()
            }
        }
        self.analyzer = nil
        transcriber = nil
    }

    private func requestPermissions() async throws {
        let speechStatus: SFSpeechRecognizerAuthorizationStatus
        switch SFSpeechRecognizer.authorizationStatus() {
        case .notDetermined:
            speechStatus = await Self.requestSpeechAuthorization()
        case let status:
            speechStatus = status
        }
        guard speechStatus == .authorized else {
            throw SpeechTranscriptionFailure(
                "Allow Speech Recognition in System Settings → Privacy & Security."
            )
        }

        guard await AVCaptureDevice.requestAccess(for: .audio) else {
            throw SpeechTranscriptionFailure(
                "Allow microphone access in System Settings → Privacy & Security."
            )
        }
    }

    private func receive(
        transcript: String,
        isFinal: Bool,
        generation: Int
    ) {
        guard generation == self.generation else {
            return
        }
        let normalized = transcript.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !normalized.isEmpty else {
            return
        }

        if isFinal {
            finalizedTranscript = appending(
                normalized,
                to: finalizedTranscript
            )
            volatileTranscript = ""
        } else {
            volatileTranscript = normalized
        }
        partialHandler?(
            appending(volatileTranscript, to: finalizedTranscript)
        )
    }

    private func finishFromResults(generation: Int) {
        guard generation == self.generation, isFinishing else {
            return
        }
        let transcript = appending(
            volatileTranscript,
            to: finalizedTranscript
        )
        if transcript.isEmpty {
            complete(.failure(SpeechTranscriptionFailure("No speech was detected.")))
        } else {
            complete(.success(transcript))
        }
    }

    private func fail(
        _ failure: SpeechTranscriptionFailure,
        generation: Int
    ) {
        guard generation == self.generation else {
            return
        }
        complete(.failure(failure))
    }

    private func complete(
        _ result: Result<String, SpeechTranscriptionFailure>
    ) {
        let completion = completionHandler
        partialHandler = nil
        completionHandler = nil
        resultsTask = nil
        finalizationTask?.cancel()
        finalizationTask = nil
        inputContinuation?.finish()
        inputContinuation = nil
        isFinishing = false
        stopAudioCapture()
        analyzer = nil
        transcriber = nil
        completion?(result)
    }

    private func stopAudioCapture() {
        if tapIsInstalled {
            inputNode?.removeTap(onBus: 0)
            tapIsInstalled = false
        }
        if audioEngine?.isRunning == true {
            audioEngine?.stop()
        }
        audioEngine?.reset()
        inputNode = nil
        audioEngine = nil
    }

    private func appending(_ suffix: String, to prefix: String) -> String {
        guard !suffix.isEmpty else {
            return prefix
        }
        guard !prefix.isEmpty else {
            return suffix
        }
        guard
            prefix.last?.isWhitespace != true,
            suffix.first?.isWhitespace != true,
            suffix.first.map({ !".,!?;:".contains($0) }) == true
        else {
            return prefix + suffix
        }
        return prefix + " " + suffix
    }

    private func speechFailure(
        _ message: String,
        error: Error
    ) -> SpeechTranscriptionFailure {
        let failure = error as NSError
        return SpeechTranscriptionFailure(
            "\(message) (\(failure.domain) \(failure.code))."
        )
    }

    nonisolated private static func requestSpeechAuthorization() async
        -> SFSpeechRecognizerAuthorizationStatus
    {
        await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { status in
                continuation.resume(returning: status)
            }
        }
    }

    nonisolated private static func installAudioTap(
        on node: AVAudioInputNode,
        inputFormat: AVAudioFormat,
        converter: SpeechAudioBufferConverter,
        continuation: AsyncStream<AnalyzerInput>.Continuation,
        onAudioLevel: @escaping @MainActor @Sendable (Double) -> Void,
        onFailure: @escaping @MainActor @Sendable (String) -> Void
    ) throws {
        node.installTap(
            onBus: 0,
            bufferSize: 1_024,
            format: inputFormat
        ) { buffer, _ in
            let level = normalizedAudioLevel(for: buffer)
            do {
                let converted = try converter.convert(buffer)
                let yieldResult = continuation.yield(
                    AnalyzerInput(buffer: converted)
                )
                if case .dropped = yieldResult {
                    continuation.finish()
                    Task { @MainActor in
                        onFailure(
                            "Live audio could not keep up with local transcription."
                        )
                    }
                }
            } catch {
                continuation.finish()
                Task { @MainActor in
                    onFailure(
                        "Live microphone audio could not be converted locally."
                    )
                }
            }
            Task { @MainActor in
                onAudioLevel(level)
            }
        }
    }

    nonisolated private static func normalizedAudioLevel(
        for buffer: AVAudioPCMBuffer
    ) -> Double {
        guard
            let samples = buffer.floatChannelData?[0],
            buffer.frameLength > 0
        else {
            return 0
        }

        let sampleCount = Int(buffer.frameLength)
        var sumOfSquares = 0.0
        for index in 0..<sampleCount {
            let sample = Double(samples[index])
            sumOfSquares += sample * sample
        }
        let rootMeanSquare = sqrt(sumOfSquares / Double(sampleCount))
        let decibels = 20 * log10(max(rootMeanSquare, 0.000_01))
        return min(max((decibels + 55) / 55, 0), 1)
    }
}

@available(macOS 26.0, *)
private final class SpeechAudioBufferConverter: @unchecked Sendable {
    private let converter: AVAudioConverter
    private let outputFormat: AVAudioFormat
    private let frameRatio: Double

    init(inputFormat: AVAudioFormat, outputFormat: AVAudioFormat) throws {
        guard let converter = AVAudioConverter(from: inputFormat, to: outputFormat) else {
            throw SpeechTranscriptionFailure(
                "The microphone audio converter could not be created."
            )
        }
        self.converter = converter
        self.outputFormat = outputFormat
        frameRatio = outputFormat.sampleRate / inputFormat.sampleRate
    }

    func convert(_ input: AVAudioPCMBuffer) throws -> AVAudioPCMBuffer {
        let capacity = max(
            AVAudioFrameCount(ceil(Double(input.frameLength) * frameRatio)) + 8,
            1
        )
        guard
            let output = AVAudioPCMBuffer(
                pcmFormat: outputFormat,
                frameCapacity: capacity
            )
        else {
            throw SpeechTranscriptionFailure(
                "The converted microphone buffer could not be allocated."
            )
        }

        var conversionError: NSError?
        let inputSupplier = ConverterInputSupplier(input: input)
        let status = converter.convert(
            to: output,
            error: &conversionError
        ) { _, inputStatus in
            inputSupplier.next(status: inputStatus)
        }

        if status == .error || conversionError != nil || output.frameLength == 0 {
            throw conversionError
                ?? SpeechTranscriptionFailure(
                    "The microphone buffer conversion returned no audio."
                )
        }
        return output
    }
}

@available(macOS 26.0, *)
private final class ConverterInputSupplier: @unchecked Sendable {
    private let input: AVAudioPCMBuffer
    private let lock = NSLock()
    private var wasSupplied = false

    init(input: AVAudioPCMBuffer) {
        self.input = input
    }

    func next(
        status: UnsafeMutablePointer<AVAudioConverterInputStatus>
    ) -> AVAudioBuffer? {
        lock.lock()
        defer { lock.unlock() }
        guard !wasSupplied else {
            status.pointee = .noDataNow
            return nil
        }
        wasSupplied = true
        status.pointee = .haveData
        return input
    }
}
