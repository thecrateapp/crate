import Foundation

/// A lock-free value shared between the main actor and an audio render thread, backed by the
/// C11 atomics in `CrateAtomics.c`. Loads and stores never lock or allocate.
final class NativeAtomicWord: @unchecked Sendable {
    /// The C word itself, for render code that must not touch the Swift object. Valid while this
    /// object lives.
    let word: OpaquePointer

    init(_ initial: UInt64 = 0) {
        word = crate_atomic_word_create(initial)
    }

    deinit {
        crate_atomic_word_destroy(word)
    }

    var isLockFree: Bool { crate_atomic_word_is_lock_free(word) != 0 }

    @inline(__always)
    func load() -> UInt64 {
        crate_atomic_word_load(word)
    }

    @inline(__always)
    func store(_ value: UInt64) {
        crate_atomic_word_store(word, value)
    }

    @inline(__always)
    @discardableResult
    func increment() -> UInt64 {
        crate_atomic_word_increment(word)
    }
}

final class NativeAtomicFloat: @unchecked Sendable {
    let word: NativeAtomicWord

    init(_ initial: Float) {
        word = NativeAtomicWord(UInt64(initial.bitPattern))
    }

    @inline(__always)
    func load() -> Float {
        Float(bitPattern: UInt32(truncatingIfNeeded: word.load()))
    }

    @inline(__always)
    func store(_ value: Float) {
        word.store(UInt64(value.bitPattern))
    }
}

final class NativeAtomicDouble: @unchecked Sendable {
    let word: NativeAtomicWord

    init(_ initial: Double) {
        word = NativeAtomicWord(initial.bitPattern)
    }

    @inline(__always)
    func load() -> Double {
        Double(bitPattern: word.load())
    }

    @inline(__always)
    func store(_ value: Double) {
        word.store(value.bitPattern)
    }
}
