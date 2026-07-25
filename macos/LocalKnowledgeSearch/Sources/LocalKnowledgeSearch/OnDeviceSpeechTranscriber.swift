@preconcurrency import AVFoundation
import Foundation
import LocalKnowledgeCore
@preconcurrency import Speech

@MainActor
final class OnDeviceSpeechTranscriber: SpeechTranscribing {
    private var speechRecognizer: SFSpeechRecognizer?
    private var audioEngine: AVAudioEngine?
    private var inputNode: AVAudioInputNode?
    private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    private var recognitionTask: SFSpeechRecognitionTask?
    private var partialHandler: (@MainActor @Sendable (String) -> Void)?
    private var completionHandler: (
        @MainActor @Sendable (
            Result<String, SpeechTranscriptionFailure>
        ) -> Void
    )?
    private var latestTranscript = ""
    private var tapIsInstalled = false
    private var isFinishing = false

    func start(
        onAudioLevel: @escaping @MainActor @Sendable (Double) -> Void,
        onPartialResult: @escaping @MainActor @Sendable (String) -> Void,
        onCompletion: @escaping @MainActor @Sendable (
            Result<String, SpeechTranscriptionFailure>
        ) -> Void
    ) async throws {
        cancel()
        try await requestPermissions()

        let localeIdentifier =
            Locale.preferredLanguages.first
            ?? Locale.current.identifier
        let locale = Locale(identifier: localeIdentifier)
        guard let recognizer = SFSpeechRecognizer(locale: locale) else {
            throw SpeechTranscriptionFailure(
                "Speech recognition is unavailable for the current language."
            )
        }
        guard recognizer.supportsOnDeviceRecognition else {
            throw SpeechTranscriptionFailure(
                "On-device speech recognition is unavailable for the current language."
            )
        }
        guard recognizer.isAvailable else {
            throw SpeechTranscriptionFailure(
                "On-device speech recognition is temporarily unavailable."
            )
        }

        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        request.requiresOnDeviceRecognition = true
        request.addsPunctuation = true
        request.taskHint = .search

        let engine = AVAudioEngine()
        let node = engine.inputNode
        let format = node.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else {
            throw SpeechTranscriptionFailure(
                "No usable microphone input is available."
            )
        }

        partialHandler = onPartialResult
        completionHandler = onCompletion
        speechRecognizer = recognizer
        recognitionRequest = request
        audioEngine = engine
        inputNode = node
        latestTranscript = ""
        isFinishing = false

        Self.installAudioTap(
            on: node,
            format: format,
            request: request,
            onAudioLevel: onAudioLevel
        )
        tapIsInstalled = true

        recognitionTask = Self.makeRecognitionTask(
            recognizer: recognizer,
            request: request,
            onResult: { [weak self] transcript, isFinal, hasError in
                self?.receiveRecognitionResult(
                    transcript: transcript,
                    isFinal: isFinal,
                    hasError: hasError
                )
            }
        )

        do {
            engine.prepare()
            try engine.start()
        } catch {
            cancel()
            throw SpeechTranscriptionFailure(
                "The microphone could not start recording."
            )
        }
    }

    func finish() {
        guard recognitionRequest != nil else {
            return
        }
        isFinishing = true
        stopAudioCapture()
        recognitionRequest?.endAudio()
    }

    func cancel() {
        partialHandler = nil
        completionHandler = nil
        recognitionTask?.cancel()
        recognitionTask = nil
        speechRecognizer = nil
        recognitionRequest = nil
        latestTranscript = ""
        isFinishing = false
        stopAudioCapture()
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

        let microphoneGranted = await AVCaptureDevice.requestAccess(
            for: .audio
        )
        guard microphoneGranted else {
            throw SpeechTranscriptionFailure(
                "Allow microphone access in System Settings → Privacy & Security."
            )
        }
    }

    private func receiveRecognitionResult(
        transcript: String?,
        isFinal: Bool,
        hasError: Bool
    ) {
        if let transcript {
            latestTranscript = transcript
            partialHandler?(latestTranscript)
            if isFinal {
                complete(.success(latestTranscript))
                return
            }
        }
        guard hasError else {
            return
        }
        if isFinishing, !latestTranscript.isEmpty {
            complete(.success(latestTranscript))
        } else {
            complete(
                .failure(
                    SpeechTranscriptionFailure(
                        "Local speech recognition stopped unexpectedly."
                    )
                )
            )
        }
    }

    private func complete(
        _ result: Result<String, SpeechTranscriptionFailure>
    ) {
        let completion = completionHandler
        partialHandler = nil
        completionHandler = nil
        recognitionTask?.cancel()
        recognitionTask = nil
        speechRecognizer = nil
        recognitionRequest = nil
        isFinishing = false
        stopAudioCapture()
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
        format: AVAudioFormat,
        request: SFSpeechAudioBufferRecognitionRequest,
        onAudioLevel: @escaping @MainActor @Sendable (Double) -> Void
    ) {
        node.installTap(
            onBus: 0,
            bufferSize: 1_024,
            format: format
        ) { buffer, _ in
            request.append(buffer)
            let level = normalizedAudioLevel(for: buffer)
            Task { @MainActor in
                onAudioLevel(level)
            }
        }
    }

    nonisolated private static func makeRecognitionTask(
        recognizer: SFSpeechRecognizer,
        request: SFSpeechAudioBufferRecognitionRequest,
        onResult: @escaping @MainActor @Sendable (
            String?,
            Bool,
            Bool
        ) -> Void
    ) -> SFSpeechRecognitionTask {
        recognizer.recognitionTask(with: request) { result, error in
            let transcript = result?.bestTranscription.formattedString
            let isFinal = result?.isFinal ?? false
            let hasError = error != nil
            Task { @MainActor in
                onResult(transcript, isFinal, hasError)
            }
        }
    }
}
