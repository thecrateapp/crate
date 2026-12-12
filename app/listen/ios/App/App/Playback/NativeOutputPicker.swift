import AVKit
import UIKit

/// Opens the system AirPlay and audio output picker from the plugin's `showOutputPicker`. The
/// picker is the system's own UI; the only text this adds is the accessibility label JS sends,
/// already translated.
@MainActor
enum NativeOutputPicker {
    static func show(in hostView: UIView, accessibilityLabel: String?) -> Bool {
        let picker = AVRoutePickerView(frame: CGRect(x: 0, y: 0, width: 1, height: 1))
        picker.prioritizesVideoDevices = false
        picker.alpha = 0.01
        picker.accessibilityLabel = accessibilityLabel
        hostView.addSubview(picker)
        defer { picker.removeFromSuperview() }
        guard let button = button(in: picker) else { return false }
        button.sendActions(for: .touchUpInside)
        return true
    }

    private static func button(in view: UIView) -> UIButton? {
        if let button = view as? UIButton { return button }
        for subview in view.subviews {
            if let button = button(in: subview) { return button }
        }
        return nil
    }
}
