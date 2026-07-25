import LocalKnowledgeCore
import SwiftUI

struct SearchOverlayView: View {
    @ObservedObject var coordinator: SearchCoordinator
    @ObservedObject var voiceInputCoordinator: VoiceInputCoordinator
    let onDismiss: @MainActor () -> Void
    let onPreferredHeightChange: @MainActor (CGFloat) -> Void

    @FocusState private var searchFocused: Bool
    @State private var presentedResults: [SearchResult] = []
    @State private var resultsRevision = 0

    var body: some View {
        VStack(spacing: 0) {
            searchField
            if !presentedResults.isEmpty {
                Divider()
                resultsPane
                    .frame(
                        height: SearchPanelLayout.resultsHeight(
                            for: presentedResults.count
                        )
                    )
                    .transition(
                        .asymmetric(
                            insertion: .opacity.combined(
                                with: .offset(x: 0, y: -8)
                            ),
                            removal: .opacity
                        )
                    )
            }
        }
        .frame(
            width: SearchPanelLayout.width,
            height: preferredHeight,
            alignment: .top
        )
        .background(.regularMaterial)
        .clipShape(
            RoundedRectangle(
                cornerRadius: SearchPanelLayout.cornerRadius,
                style: .continuous
            )
        )
        .overlay {
            RoundedRectangle(
                cornerRadius: SearchPanelLayout.cornerRadius,
                style: .continuous
            )
                .stroke(.white.opacity(0.14), lineWidth: 1)
        }
        .onAppear {
            searchFocused = true
            updatePresentedResults(animated: false)
            onPreferredHeightChange(preferredHeight)
        }
        .onChange(of: coordinator.state) {
            updatePresentedResults(animated: true)
        }
        .onChange(of: presentedResults.count) {
            onPreferredHeightChange(preferredHeight)
        }
        .onExitCommand {
            onDismiss()
        }
        .onKeyPress(.downArrow) {
            coordinator.moveSelection(by: 1)
            return .handled
        }
        .onKeyPress(.upArrow) {
            coordinator.moveSelection(by: -1)
            return .handled
        }
    }

    private var searchField: some View {
        HStack(spacing: 10) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 18, weight: .medium))
                .foregroundStyle(.secondary)
            TextField(
                voiceInputCoordinator.isListening
                    ? "Listening…"
                    : "Search your local knowledge",
                text: searchText
            )
            .textFieldStyle(.plain)
            .font(.system(size: 21, weight: .medium))
            .focused($searchFocused)
            .onSubmit {
                Task {
                    if await coordinator.openSelected() {
                        onDismiss()
                    }
                }
            }
            searchStatus
            if !coordinator.query.isEmpty {
                Button {
                    voiceInputCoordinator.cancel()
                    coordinator.updateQuery("")
                    searchFocused = true
                } label: {
                    Image(systemName: "xmark.circle.fill")
                }
                .buttonStyle(.plain)
                .foregroundStyle(.secondary)
                .accessibilityLabel("Clear search")
            }
            microphoneButton
        }
        .padding(.horizontal, 18)
        .frame(height: SearchPanelLayout.collapsedHeight)
    }

    private var searchText: Binding<String> {
        Binding(
            get: {
                if voiceInputCoordinator.isActive {
                    return voiceInputCoordinator.transcript
                }
                return coordinator.query
            },
            set: { value in
                voiceInputCoordinator.cancel()
                coordinator.updateQuery(value)
            }
        )
    }

    private var microphoneButton: some View {
        Button {
            searchFocused = true
            if !voiceInputCoordinator.isActive {
                coordinator.updateQuery("")
            }
            Task {
                await voiceInputCoordinator.toggle()
            }
        } label: {
            microphoneButtonLabel
        }
        .buttonStyle(.plain)
        .help(microphoneHelp)
        .accessibilityLabel(microphoneHelp)
        .animation(
            .spring(response: 0.28, dampingFraction: 0.76),
            value: voiceInputCoordinator.isListening
        )
    }

    @ViewBuilder
    private var microphoneButtonLabel: some View {
        if voiceInputCoordinator.isListening {
            ListeningBubble(level: voiceInputCoordinator.audioLevel)
                .transition(.scale(scale: 0.72).combined(with: .opacity))
        } else {
            Group {
                switch voiceInputCoordinator.state {
                case .requestingPermission, .processing:
                    ProgressView()
                        .controlSize(.small)
                case .idle:
                    Image(systemName: "mic.fill")
                        .font(.system(size: 14, weight: .semibold))
                case .failed:
                    Image(systemName: "mic.slash.fill")
                        .font(.system(size: 14, weight: .semibold))
                case .listening:
                    EmptyView()
                }
            }
            .frame(width: 30, height: 30)
            .foregroundStyle(.secondary)
            .background(
                microphoneButtonBackground,
                in: Circle()
            )
            .transition(.scale(scale: 0.72).combined(with: .opacity))
        }
    }

    private var microphoneButtonBackground: Color {
        switch voiceInputCoordinator.state {
        case .listening:
            .red
        case .failed:
            .orange.opacity(0.2)
        case .idle, .requestingPermission, .processing:
            .secondary.opacity(0.12)
        }
    }

    private var microphoneHelp: String {
        switch voiceInputCoordinator.state {
        case .idle:
            "Search by voice using on-device recognition"
        case .requestingPermission:
            "Requesting microphone permission"
        case .listening:
            "Stop recording"
        case .processing:
            "Finishing local transcription"
        case let .failed(message):
            message
        }
    }

    @ViewBuilder
    private var searchStatus: some View {
        if case let .failed(message) = voiceInputCoordinator.state {
            Label(message, systemImage: "exclamationmark.triangle.fill")
                .font(.caption)
                .foregroundStyle(.orange)
                .lineLimit(1)
                .frame(maxWidth: 210)
                .help(message)
                .accessibilityLabel(message)
        } else {
            switch coordinator.state {
            case .loading:
                ProgressView()
                    .controlSize(.small)
                    .accessibilityLabel("Searching")
            case .empty:
                Text("No results")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            case let .failed(message):
                Image(systemName: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange)
                    .help(message)
                    .accessibilityLabel(message)
            case .idle, .results:
                EmptyView()
            }
        }
    }

    private var resultsPane: some View {
        ZStack {
            resultsList(presentedResults)
                .id(resultsRevision)
                .transition(
                    .asymmetric(
                        insertion: .opacity.combined(
                            with: .offset(x: 0, y: -6)
                        ),
                        removal: .opacity
                    )
                )
        }
        .clipped()
    }

    private var preferredHeight: CGFloat {
        SearchPanelLayout.panelHeight(for: presentedResults.count)
    }

    private func updatePresentedResults(animated: Bool) {
        let nextResults = SearchOverlayPresentation.results(
            for: coordinator.state,
            keeping: presentedResults
        )
        guard nextResults != presentedResults else {
            return
        }
        let update = {
            presentedResults = nextResults
            resultsRevision += 1
        }
        if animated {
            withAnimation(
                .easeOut(duration: SearchPanelLayout.resultsTransitionDuration),
                update
            )
        } else {
            update()
        }
    }

    private func resultsList(_ results: [SearchResult]) -> some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(spacing: 4) {
                    ForEach(Array(results.enumerated()), id: \.element.id) { index, result in
                        resultRow(result, selected: index == coordinator.selectedIndex)
                            .id(result.id)
                            .onTapGesture {
                                coordinator.select(index)
                                Task {
                                    if await coordinator.open(result) {
                                        onDismiss()
                                    }
                                }
                            }
                    }
                }
                .padding(8)
            }
            .onChange(of: coordinator.selectedIndex) {
                guard results.indices.contains(coordinator.selectedIndex) else {
                    return
                }
                withAnimation(.easeOut(duration: 0.12)) {
                    proxy.scrollTo(results[coordinator.selectedIndex].id, anchor: .center)
                }
            }
            .overlay(alignment: .bottom) {
                if let message = coordinator.openError {
                    Text(message)
                        .font(.caption)
                        .padding(8)
                        .background(.regularMaterial, in: Capsule())
                        .padding(10)
                }
            }
        }
    }

    private func resultRow(_ result: SearchResult, selected: Bool) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: iconName(for: result.extension))
                .font(.system(size: 20))
                .frame(width: 28)
                .foregroundStyle(selected ? Color.accentColor : .secondary)
            VStack(alignment: .leading, spacing: 5) {
                HStack {
                    Text(result.displayName)
                        .font(.headline)
                        .lineLimit(1)
                    Spacer()
                    if let location = result.locationDescription {
                        Text(location)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                Text(result.snippet)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(
            selected ? Color.accentColor.opacity(0.14) : Color.clear,
            in: RoundedRectangle(cornerRadius: 10, style: .continuous)
        )
        .contentShape(Rectangle())
    }

    private func iconName(for fileExtension: String) -> String {
        switch fileExtension {
        case ".pdf": "doc.richtext"
        case ".pptx": "rectangle.on.rectangle.angled"
        case ".md": "text.document"
        default: "doc.text"
        }
    }
}

private struct ListeningBubble: View {
    let level: Double

    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 24)) { context in
            let phase =
                context.date.timeIntervalSinceReferenceDate
                .truncatingRemainder(dividingBy: 10) * 7
            ZStack {
                Capsule(style: .continuous)
                    .fill(.red.opacity(0.2))
                    .scaleEffect(pulseScale(phase: phase))
                    .opacity(pulseOpacity(phase: phase))

                Capsule(style: .continuous)
                    .fill(
                        LinearGradient(
                            colors: [.red, .pink],
                            startPoint: .leading,
                            endPoint: .trailing
                        )
                    )

                HStack(spacing: 3) {
                    ForEach(0..<5, id: \.self) { index in
                        Capsule(style: .continuous)
                            .fill(.white)
                            .frame(
                                width: 3,
                                height: barHeight(index: index, phase: phase)
                            )
                    }
                }
            }
        }
        .frame(width: 58, height: 32)
        .overlay {
            Capsule(style: .continuous)
                .stroke(.white.opacity(0.24), lineWidth: 1)
        }
        .shadow(color: .red.opacity(0.28), radius: 8, y: 2)
        .accessibilityHidden(true)
    }

    private func barHeight(index: Int, phase: Double) -> CGFloat {
        let normalizedLevel = min(max(level, 0), 1)
        let energy = 0.22 + (normalizedLevel * 0.78)
        let oscillation = (sin(phase + Double(index) * 1.12) + 1) / 2
        let shapedWave = 0.3 + oscillation * 0.7
        return 5 + CGFloat(energy * shapedWave * 15)
    }

    private func pulseScale(phase: Double) -> CGFloat {
        1.02 + CGFloat((sin(phase * 0.45) + 1) * 0.018)
    }

    private func pulseOpacity(phase: Double) -> Double {
        0.32 + ((sin(phase * 0.45) + 1) * 0.12)
    }
}
