// portrait-crop — writes portrait crops from stored face boxes.
// Plain crop (no resize, no filters, aspect ratio untouched).
//
// stdin: one JSON object per line
//   {"src":"/abs/frame.jpg","dst":"/abs/crop.jpg","box":{"x":..,"y":..,"w":..,"h":..},
//    "padding":2.1,"quality":0.95}
// `box` uses Vision normalised coordinates (origin bottom-left).

import Foundation
import ImageIO
import CoreGraphics
import UniformTypeIdentifiers

struct Box: Decodable { var x: Double; var y: Double; var w: Double; var h: Double }
struct Job: Decodable {
    var src: String
    var dst: String
    var box: Box
    var padding: Double?
    var quality: Double?
    var thumb: String?
    var thumb_size: Int?
}

func clamp(_ v: Double, _ lo: Double, _ hi: Double) -> Double { min(max(v, lo), hi) }

func loadCGImage(_ path: String) -> CGImage? {
    guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil) else { return nil }
    return CGImageSourceCreateImageAtIndex(src, 0, nil)
}

func writeJPEG(_ image: CGImage, to path: String, quality: Double) -> Bool {
    let url = URL(fileURLWithPath: path) as CFURL
    guard let dest = CGImageDestinationCreateWithURL(url, UTType.jpeg.identifier as CFString, 1, nil) else {
        return false
    }
    let props: [CFString: Any] = [kCGImageDestinationLossyCompressionQuality: quality]
    CGImageDestinationAddImage(dest, image, props as CFDictionary)
    return CGImageDestinationFinalize(dest)
}

let decoder = JSONDecoder()
while let line = readLine(strippingNewline: true) {
    let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.isEmpty { continue }
    guard let data = trimmed.data(using: .utf8), let job = try? decoder.decode(Job.self, from: data) else {
        print("{\"ok\":false,\"error\":\"bad input\"}")
        continue
    }
    guard let img = loadCGImage(job.src) else {
        print("{\"ok\":false,\"error\":\"cannot load\",\"dst\":\"\(job.dst)\"}")
        continue
    }
    let pad = job.padding ?? 2.1
    let cx = job.box.x + job.box.w / 2
    let cy = job.box.y + job.box.h / 2
    var cw = min(1.0, job.box.w * pad)
    var ch = min(1.0, job.box.h * pad)
    // Grow symmetrically until one side hits the frame edge.
    cw = min(cw, 1.0)
    ch = min(ch, 1.0)
    var x = clamp(cx - cw / 2, 0, 1 - cw)
    var y = clamp(cy - ch / 2, 0, 1 - ch)

    let rect = CGRect(x: x * Double(img.width), y: (1 - y - ch) * Double(img.height),
                      width: cw * Double(img.width), height: ch * Double(img.height)).integral
    let bounds = CGRect(x: 0, y: 0, width: img.width, height: img.height)
    let clipped = rect.intersection(bounds)
    guard !clipped.isNull, clipped.width > 4, clipped.height > 4, let cropped = img.cropping(to: clipped) else {
        print("{\"ok\":false,\"error\":\"empty crop\",\"dst\":\"\(job.dst)\"}")
        continue
    }
    let outDir = URL(fileURLWithPath: job.dst).deletingLastPathComponent()
    try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
    let ok = writeJPEG(cropped, to: job.dst, quality: job.quality ?? 0.95)

    var thumbOk = true
    if let thumbPath = job.thumb {
        let maxEdge = job.thumb_size ?? 360
        let scale = Double(maxEdge) / Double(max(cropped.width, cropped.height))
        let tw = max(1, Int(Double(cropped.width) * min(1.0, scale)))
        let th = max(1, Int(Double(cropped.height) * min(1.0, scale)))
        let cs = CGColorSpaceCreateDeviceRGB()
        if let ctx = CGContext(data: nil, width: tw, height: th, bitsPerComponent: 8,
                               bytesPerRow: 0, space: cs,
                               bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) {
            ctx.interpolationQuality = .high
            ctx.draw(cropped, in: CGRect(x: 0, y: 0, width: tw, height: th))
            if let small = ctx.makeImage() {
                let dir = URL(fileURLWithPath: thumbPath).deletingLastPathComponent()
                try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                thumbOk = writeJPEG(small, to: thumbPath, quality: 0.82)
            } else { thumbOk = false }
        } else { thumbOk = false }
    }
    print("{\"ok\":\(ok),\"thumb_ok\":\(thumbOk),\"dst\":\"\(job.dst)\",\"width\":\(cropped.width),\"height\":\(cropped.height)}")
}
