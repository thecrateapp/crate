import AVFoundation
import AVKit
import UIKit

/// Opens the system AirPlay and audio output picker from the plugin's `showOutputPicker` and
/// describes the current output for `getCurrentRoute`. The picker is the system's own UI; the
/// only text this adds is the accessibility label JS sends, already translated. The route name
/// is the system's port name.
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

    /// The first output of the audio session's current route, in the shape the output menu reads.
    static func currentRoute(_ route: AVAudioSessionRouteDescription = AVAudioSession.sharedInstance().currentRoute) -> [String: Any] {
        let output = route.outputs.first
        return [
            "id": output?.uid ?? "ios-system-output",
            "name": output?.portName ?? "",
            "type": routeType(output?.portType),
            "platform": "ios",
        ]
    }

    static func routeType(_ portType: AVAudioSession.Port?) -> String {
        switch portType {
        case .airPlay?:
            return "airplay"
        case .bluetoothA2DP?, .bluetoothLE?, .bluetoothHFP?:
            return "bluetooth"
        case .builtInReceiver?, .builtInSpeaker?:
            return "speaker"
        case .headphones?, .lineOut?:
            return "wired"
        case .carAudio?:
            return "car"
        case .HDMI?:
            return "hdmi"
        case .usbAudio?:
            return "usb"
        default:
            return "system"
        }
    }

    private static func button(in view: UIView) -> UIButton? {
        if let button = view as? UIButton { return button }
        for subview in view.subviews {
            if let button = button(in: subview) { return button }
        }
        return nil
    }
}
