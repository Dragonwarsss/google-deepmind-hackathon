import CoreGraphics
import Foundation

public enum SearchPanelLayout {
    public static let width: CGFloat = 640
    public static let collapsedHeight: CGFloat = 60
    public static let cornerRadius: CGFloat = collapsedHeight / 2
    public static let dividerHeight: CGFloat = 1
    public static let maximumResultsHeight: CGFloat = 390
    public static let resultRowHeight: CGFloat = 76
    public static let resultSpacing: CGFloat = 4
    public static let resultsVerticalPadding: CGFloat = 16
    public static let expansionAnimationDuration: TimeInterval = 0.18
    public static let collapseAnimationDuration: TimeInterval = 0.14
    public static let resultsTransitionDuration: TimeInterval = 0.16

    public static func resultsHeight(for resultCount: Int) -> CGFloat {
        let count = max(0, resultCount)
        guard count > 0 else {
            return 0
        }
        let rows = CGFloat(count) * resultRowHeight
        let spacing = CGFloat(max(0, count - 1)) * resultSpacing
        return min(rows + spacing + resultsVerticalPadding, maximumResultsHeight)
    }

    public static func panelHeight(for resultCount: Int) -> CGFloat {
        guard resultCount > 0 else {
            return collapsedHeight
        }
        return collapsedHeight + dividerHeight + resultsHeight(for: resultCount)
    }

    public static func centeredBarOrigin(in visibleFrame: CGRect) -> CGPoint {
        CGPoint(
            x: visibleFrame.midX - width / 2,
            y: visibleFrame.midY - collapsedHeight / 2
        )
    }
}
