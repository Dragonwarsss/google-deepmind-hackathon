import AppKit
import LocalKnowledgeCore
import SwiftUI

struct MenuBarView: View {
    @ObservedObject var model: AppModel
    @ObservedObject private var shortcutCoordinator: ShortcutCoordinator
    @State private var rootPendingRemoval: RootResponse?

    init(model: AppModel) {
        self.model = model
        shortcutCoordinator = model.shortcutCoordinator
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                header
                if let errorMessage = model.errorMessage {
                    Label(errorMessage, systemImage: "exclamationmark.triangle.fill")
                        .font(.caption)
                        .foregroundStyle(.orange)
                        .fixedSize(horizontal: false, vertical: true)
                }
                healthSection
                metricsSection
                indexingControls
                rootsSection
                settingsSection
                footer
            }
            .padding(16)
        }
        .frame(width: 390, height: 680)
        .confirmationDialog(
            "Remove this indexed folder?",
            isPresented: Binding(
                get: { rootPendingRemoval != nil },
                set: { if !$0 { rootPendingRemoval = nil } }
            ),
            titleVisibility: .visible
        ) {
            Button("Remove Derived Index Data", role: .destructive) {
                guard let root = rootPendingRemoval else {
                    return
                }
                rootPendingRemoval = nil
                Task { await model.removeRoot(root) }
            }
            Button("Cancel", role: .cancel) {
                rootPendingRemoval = nil
            }
        } message: {
            Text("Original files are never deleted.")
        }
    }

    private var header: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text("Local Knowledge Search")
                    .font(.headline)
                Text(model.settings?.indexingPaused == true ? "Indexing paused" : "Local and private")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            Button {
                Task { await model.refreshAll() }
            } label: {
                if model.isRefreshing {
                    ProgressView()
                        .controlSize(.small)
                } else {
                    Image(systemName: "arrow.clockwise")
                }
            }
            .buttonStyle(.borderless)
            .disabled(model.isRefreshing)
            .help("Refresh status")
        }
    }

    @ViewBuilder
    private var healthSection: some View {
        if let status = model.statusPresentation {
            GroupBox("Health") {
                VStack(spacing: 7) {
                    ForEach(status.healthRows) { row in
                        HStack {
                            Circle()
                                .fill(color(for: row.state))
                                .frame(width: 8, height: 8)
                            Text(row.name)
                            Spacer()
                            Text(row.state.rawValue.capitalized)
                                .foregroundStyle(.secondary)
                        }
                        .font(.caption)
                    }
                }
                .padding(.top, 3)
            }
        } else {
            GroupBox("Health") {
                Label("Service unavailable", systemImage: "xmark.circle")
                    .font(.caption)
                    .foregroundStyle(.red)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, 3)
            }
        }
    }

    @ViewBuilder
    private var metricsSection: some View {
        if let status = model.statusPresentation {
            GroupBox("Index") {
                Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 6) {
                    GridRow {
                        metric("Sources", value: status.sourceCount.formatted())
                        metric("Chunks", value: status.chunkCount.formatted())
                    }
                    GridRow {
                        metric(
                            "Disk",
                            value: ByteCountFormatter.string(
                                fromByteCount: Int64(status.indexSizeBytes),
                                countStyle: .file
                            )
                        )
                        metric(
                            "Jobs",
                            value: "\(status.activeJobs) active, \(status.queuedJobs) queued"
                        )
                    }
                }
                .padding(.top, 3)

                Divider()
                HStack {
                    Text("Last successful scan")
                    Spacer()
                    Text(
                        status.lastScanAt?.formatted(
                            date: .abbreviated,
                            time: .shortened
                        ) ?? "Never"
                    )
                    .foregroundStyle(.secondary)
                }
                .font(.caption)

                if !status.failures.isEmpty {
                    Divider()
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Failures")
                            .font(.caption.weight(.semibold))
                        ForEach(status.failures) { failure in
                            HStack {
                                Text(failure.errorCode)
                                Spacer()
                                Text(failure.count.formatted())
                            }
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        }
                    }
                }
            }
        }
    }

    private var indexingControls: some View {
        HStack {
            Button {
                model.toggleSearchPanel()
            } label: {
                Label("Search", systemImage: "magnifyingglass")
            }
            Button {
                Task { await model.toggleIndexing() }
            } label: {
                Label(
                    model.settings?.indexingPaused == true ? "Resume" : "Pause",
                    systemImage: model.settings?.indexingPaused == true
                        ? "play.fill"
                        : "pause.fill"
                )
            }
            Button {
                Task { await model.rescan() }
            } label: {
                Label("Rescan", systemImage: "arrow.triangle.2.circlepath")
            }
        }
        .buttonStyle(.bordered)
        .controlSize(.small)
    }

    private var rootsSection: some View {
        GroupBox("Indexed Folders") {
            VStack(alignment: .leading, spacing: 8) {
                if model.roots.isEmpty {
                    Text("No folders approved.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(model.roots) { root in
                        HStack {
                            Circle()
                                .fill(color(for: root.watcherHealth))
                                .frame(width: 7, height: 7)
                            Text(root.displayPath)
                                .font(.caption)
                                .lineLimit(1)
                            Spacer()
                            Button(role: .destructive) {
                                rootPendingRemoval = root
                            } label: {
                                Image(systemName: "trash")
                            }
                            .buttonStyle(.borderless)
                            .help("Remove indexed folder")
                        }
                    }
                }

                if !model.suggestions.isEmpty {
                    Divider()
                    Text("Suggestions")
                        .font(.caption.weight(.semibold))
                    ForEach(model.suggestions) { suggestion in
                        HStack {
                            Text(suggestion.displayPath)
                            Spacer()
                            Text(suggestion.alreadyApproved ? "Approved" : "Not added")
                                .foregroundStyle(.secondary)
                        }
                        .font(.caption)
                    }
                }

                Button {
                    Task { await model.addFolder() }
                } label: {
                    Label("Choose Folder…", systemImage: "folder.badge.plus")
                }
                .controlSize(.small)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.top, 3)
        }
    }

    private var settingsSection: some View {
        GroupBox("Settings") {
            VStack(alignment: .leading, spacing: 8) {
                LabeledContent("Extensions") {
                    TextField(".pdf, .txt, .md, .pptx", text: $model.extensionDraft)
                        .multilineTextAlignment(.trailing)
                        .frame(width: 205)
                }
                LabeledContent("Maximum size") {
                    HStack(spacing: 4) {
                        TextField("100", text: $model.maximumSizeDraft)
                            .multilineTextAlignment(.trailing)
                            .frame(width: 55)
                        Text("MB")
                            .foregroundStyle(.secondary)
                    }
                }
                LabeledContent("Shortcut") {
                    TextField(Shortcut.defaultValue, text: $model.shortcutDraft)
                        .multilineTextAlignment(.trailing)
                        .frame(width: 150)
                }
                Text("Use command, control, option, or shift plus a letter, number, or space.")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)

                switch shortcutCoordinator.status {
                case let .registered(display):
                    Label("\(display) registered globally", systemImage: "checkmark.circle")
                        .font(.caption)
                        .foregroundStyle(.green)
                case let .failed(message):
                    Label(message, systemImage: "exclamationmark.circle")
                        .font(.caption)
                        .foregroundStyle(.orange)
                        .fixedSize(horizontal: false, vertical: true)
                case .unconfigured:
                    EmptyView()
                }

                Button("Save Settings") {
                    Task { await model.saveSettings() }
                }
                .controlSize(.small)
            }
            .font(.caption)
            .padding(.top, 3)
        }
    }

    private var footer: some View {
        HStack {
            Text("All requests stay on 127.0.0.1")
                .font(.caption2)
                .foregroundStyle(.tertiary)
            Spacer()
            Button("Quit") {
                model.quit()
            }
            .buttonStyle(.borderless)
            .font(.caption)
        }
    }

    private func metric(_ title: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title)
                .font(.caption2)
                .foregroundStyle(.secondary)
            Text(value)
                .font(.caption.weight(.medium))
        }
    }

    private func color(for state: HealthState) -> Color {
        switch state {
        case .healthy: .green
        case .degraded: .orange
        case .unavailable: .red
        }
    }
}
