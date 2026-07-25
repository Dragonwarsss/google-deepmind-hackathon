import AppKit
import LocalKnowledgeCore
import QuartzCore
import SwiftUI

private final class SpotlightPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

@MainActor
final class SpotlightPanelController: NSObject, NSWindowDelegate {
    private let panel: SpotlightPanel
    private let coordinator: SearchCoordinator
    private let voiceInputCoordinator: VoiceInputCoordinator
    private var isDismissing = false

    init(
        coordinator: SearchCoordinator,
        voiceInputCoordinator: VoiceInputCoordinator
    ) {
        self.coordinator = coordinator
        self.voiceInputCoordinator = voiceInputCoordinator
        panel = SpotlightPanel(
            contentRect: NSRect(
                x: 0,
                y: 0,
                width: SearchPanelLayout.width,
                height: SearchPanelLayout.collapsedHeight
            ),
            styleMask: [.borderless, .nonactivatingPanel, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        super.init()

        panel.delegate = self
        panel.isReleasedWhenClosed = false
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.hidesOnDeactivate = false
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.animationBehavior = .utilityWindow
        panel.contentViewController = NSHostingController(
            rootView: SearchOverlayView(
                coordinator: coordinator,
                voiceInputCoordinator: voiceInputCoordinator,
                onDismiss: { [weak self] in self?.dismiss() },
                onPreferredHeightChange: { [weak self] height in
                    self?.setPreferredHeight(height)
                }
            )
        )
    }

    func toggle() {
        panel.isVisible ? dismiss() : show()
    }

    func show() {
        guard !panel.isVisible else {
            return
        }
        isDismissing = false
        let mouseLocation = NSEvent.mouseLocation
        let screen =
            NSScreen.main
            ?? NSScreen.screens.first(where: { $0.frame.contains(mouseLocation) })
        if let visibleFrame = screen?.visibleFrame {
            panel.setFrameOrigin(
                SearchPanelLayout.centeredBarOrigin(in: visibleFrame)
            )
        }
        // The application deliberately stays inactive. Force the panel above
        // the currently active application, then give its search field focus.
        panel.orderFrontRegardless()
        panel.makeKey()
    }

    func dismiss() {
        guard panel.isVisible, !isDismissing else {
            return
        }
        isDismissing = true
        panel.orderOut(nil)
        voiceInputCoordinator.cancel()
        coordinator.reset()
        setPreferredHeight(SearchPanelLayout.collapsedHeight)
        isDismissing = false
    }

    func windowDidResignKey(_: Notification) {
        dismiss()
    }

    private func setPreferredHeight(_ preferredHeight: CGFloat) {
        let maximumHeight =
            SearchPanelLayout.collapsedHeight
            + SearchPanelLayout.dividerHeight
            + SearchPanelLayout.maximumResultsHeight
        let height = min(
            max(preferredHeight, SearchPanelLayout.collapsedHeight),
            maximumHeight
        )
        guard abs(panel.frame.height - height) > 0.5 else {
            return
        }
        var frame = panel.frame
        let topEdge = frame.maxY
        frame.origin.y = topEdge - height
        frame.size.height = height
        guard panel.isVisible else {
            panel.setFrame(frame, display: true)
            return
        }
        let duration =
            height > panel.frame.height
            ? SearchPanelLayout.expansionAnimationDuration
            : SearchPanelLayout.collapseAnimationDuration
        NSAnimationContext.runAnimationGroup { context in
            context.duration = duration
            context.timingFunction = CAMediaTimingFunction(name: .easeOut)
            panel.animator().setFrame(frame, display: true)
        }
    }
}
