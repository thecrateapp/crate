import Foundation

enum NativePayloadError: Error, Equatable {
    case missingObject(String)
    case invalidArray(String)
    case invalidNumber(String)
}

enum NativePayload {
    static func string(_ value: Any?, default fallback: String = "") -> String {
        switch value {
        case let string as String:
            return string
        case let number as NSNumber where !isBoolean(number):
            return number.stringValue
        default:
            return fallback
        }
    }

    static func number(_ value: Any?) -> Double? {
        guard let number = value as? NSNumber, !isBoolean(number) else { return nil }
        return number.doubleValue
    }

    static func int64(_ value: Any?, default fallback: Int64 = 0) -> Int64 {
        guard let parsed = number(value), parsed.isFinite, abs(parsed) < 9.0e18 else { return fallback }
        return Int64(parsed)
    }

    static func int(_ value: Any?, default fallback: Int = 0) -> Int {
        Int(truncatingIfNeeded: int64(value, default: Int64(fallback)))
    }

    static func roundedMs(_ value: Any?) -> Int64 {
        guard let parsed = number(value), parsed.isFinite, abs(parsed) < 9.0e18 else { return 0 }
        return Int64(parsed.rounded())
    }

    static func bool(_ value: Any?, default fallback: Bool) -> Bool {
        guard let number = value as? NSNumber, isBoolean(number) else { return fallback }
        return number.boolValue
    }

    private static func isBoolean(_ number: NSNumber) -> Bool {
        CFGetTypeID(number) == CFBooleanGetTypeID()
    }
}
