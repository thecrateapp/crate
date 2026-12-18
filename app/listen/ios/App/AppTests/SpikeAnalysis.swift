import Foundation

/// Offline analysis of the tap captures. Host times come from the tap callbacks, so they measure
/// when the pipeline pulled each block, not when the speaker played it; the same offset applies to
/// every deck that shares the output.
enum SpikeAnalysis {
    struct Fit {
        let intercept: Double
        let slope: Double
        let residualStdMs: Double
        let residualMaxMs: Double
        let count: Int

        func host(_ x: Double) -> Double { intercept + slope * x }
        func x(host: Double) -> Double { (host - intercept) / slope }
    }

    static func fit(_ points: [(Double, Double)]) -> Fit? {
        guard points.count >= 8 else { return nil }
        let meanX = points.map(\.0).reduce(0, +) / Double(points.count)
        let meanY = points.map(\.1).reduce(0, +) / Double(points.count)
        var sxx = 0.0, sxy = 0.0
        for (x, y) in points {
            sxx += (x - meanX) * (x - meanX)
            sxy += (x - meanX) * (y - meanY)
        }
        let slope = sxy / sxx
        let intercept = meanY - slope * meanX
        let residuals = points.map { ($0.1 - (intercept + slope * $0.0)) * 1000 }
        let std = sqrt(residuals.map { $0 * $0 }.reduce(0, +) / Double(residuals.count))
        return Fit(
            intercept: intercept,
            slope: slope,
            residualStdMs: std,
            residualMaxMs: residuals.map(abs).max() ?? 0,
            count: points.count
        )
    }

    /// Host seconds of each callback against the output position (seconds of tap frames) of
    /// its first frame. The output clock paces the callbacks, so this maps any captured sample to
    /// wall time without relying on the input-side `timeRange`.
    static func outputFit(_ blocks: [SpikeBlock], sampleRate: Double, skip: Double = 0.4, tail: Double = 0.2) -> Fit? {
        guard let last = blocks.last else { return nil }
        let end = Double(Int(last.sampleIndex) + Int(last.frames)) / sampleRate
        return fit(blocks.compactMap { block in
            let x = Double(block.sampleIndex) / sampleRate
            guard x >= skip, x <= end - tail, block.frames > 0 else { return nil }
            return (x, SpikeDeck.seconds(ticks: block.hostTicks))
        })
    }

    static func block(containing sample: Int, in blocks: [SpikeBlock]) -> SpikeBlock? {
        var low = 0, high = blocks.count - 1, found: SpikeBlock?
        while low <= high {
            let mid = (low + high) / 2
            if Int(blocks[mid].sampleIndex) <= sample {
                found = blocks[mid]
                low = mid + 1
            } else {
                high = mid - 1
            }
        }
        return found
    }

    static func itemTime(ofSample sample: Int, blocks: [SpikeBlock], sampleRate: Double) -> Double? {
        block(containing: sample, in: blocks).map {
            let step = $0.frames > 0 && $0.itemDuration > 0 ? $0.itemDuration / Double($0.frames) : 1 / sampleRate
            return $0.itemTime + Double(sample - Int($0.sampleIndex)) * step
        }
    }

    /// Index of the loudest sample of every click burst.
    static func clickPeaks(_ samples: [Float], sampleRate: Double, threshold: Float = 0.4) -> [Int] {
        let refractory = Int(0.1 * sampleRate)
        let window = Int(0.006 * sampleRate)
        var peaks: [Int] = []
        var i = 0
        while i < samples.count {
            if abs(samples[i]) > threshold {
                var best = i
                for j in i..<min(samples.count, i + window) where abs(samples[j]) > abs(samples[best]) {
                    best = j
                }
                peaks.append(best)
                i = best + refractory
            } else {
                i += 1
            }
        }
        return peaks
    }

    static func rms(_ samples: [Float], start: Int, count: Int) -> Double {
        guard start >= 0, count > 0, start + count <= samples.count else { return 0 }
        var sum = 0.0
        for i in start..<(start + count) {
            sum += Double(samples[i]) * Double(samples[i])
        }
        return sqrt(sum / Double(count))
    }

    /// Amplitude of one frequency over a window (Goertzel).
    static func amplitude(_ samples: [Float], start: Int, count: Int, frequency: Double, sampleRate: Double) -> Double {
        guard start >= 0, count > 0, start + count <= samples.count else { return 0 }
        let coefficient = 2 * cos(2 * Double.pi * frequency / sampleRate)
        var s1 = 0.0, s2 = 0.0
        for i in start..<(start + count) {
            let s0 = Double(samples[i]) + coefficient * s1 - s2
            s2 = s1
            s1 = s0
        }
        let power = s1 * s1 + s2 * s2 - coefficient * s1 * s2
        return 2 * sqrt(max(0, power)) / Double(count)
    }

    static func longestRun(_ samples: [Float], range: Range<Int>, below limit: Float = 1e-4) -> Int {
        var longest = 0, current = 0
        for i in range.clamped(to: 0..<samples.count) {
            if abs(samples[i]) < limit {
                current += 1
                longest = max(longest, current)
            } else {
                current = 0
            }
        }
        return longest
    }

    static func median(_ values: [Double]) -> Double {
        guard !values.isEmpty else { return .nan }
        let sorted = values.sorted()
        return sorted.count % 2 == 1
            ? sorted[sorted.count / 2]
            : (sorted[sorted.count / 2 - 1] + sorted[sorted.count / 2]) / 2
    }

    static func decibels(_ ratio: Double) -> Double { 20 * log10(ratio) }
}
